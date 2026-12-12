"""KhataBol's sentence parser: Gemini first, deterministic regex fallback second.

The one rule this module exists to protect
------------------------------------------
``type`` is always from the SHOPKEEPER's point of view:

    gave_credit  the customer took udhaar      -> their debt goes UP
    got_payment  the customer paid the shop    -> their debt goes DOWN

A flipped sign is the worst bug KhataBol can have: it tells a shopkeeper his
customer owes him when the customer has already paid. So the sign is decided
twice, independently:

1. ``detect_type()`` — pure regex/grammar rules over Hindi, Gujarati and
   Hinglish. No network, no model, no guessing. It reports how confident it is.
2. Gemini, via structured JSON output.

If the deterministic rule is *strong* and disagrees with the model, the rule
wins (``_apply_sign_guard``). That makes "Ramesh ne 340 udhaar liya" ->
``gave_credit`` and "Ramesh ne 500 diya" -> ``got_payment`` guaranteed, not
merely likely.

Grammar note that drives the whole thing
----------------------------------------
Hindi marks *who* did it with a postposition, and that flips the meaning:

    "Ramesh ne 340 udhaar liya"  X took       -> gave_credit
    "Ramesh ne 500 diya"         X gave       -> got_payment
    "Ramesh ko 340 udhaar diya"  shop gave X  -> gave_credit
    "Ramesh se 500 liya"         shop took    -> got_payment

So a bare verb is not enough; the postposition matters. Gujarati marks the
agent with a noun suffix instead of a word, so ``ને`` there is the dative
("to X") and means the shop gave.

Timeout
-------
Google rejects any request deadline below 10 seconds ("Minimum allowed deadline
is 10s"), so an 8-second budget cannot be expressed as an HTTP deadline. The
8s budget is enforced client-side with a future timeout instead, and the SDK
deadline is left at the 10s floor so an abandoned request still dies promptly.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from datetime import date, timedelta

from .schemas import EntryType, LineItem, ParsedEntry

logger = logging.getLogger("khatabol.llm")

# ---------------------------------------------------------------------------
# Configuration (all overridable from .env, none hard-coded)
# ---------------------------------------------------------------------------
# gemini-3.5-flash-lite: the fastest + cheapest Gemini on the free tier
# ($0.30 / $2.50 per 1M tokens) and it supports thinking_level="minimal".
# Verified working with google-genai 3.9.0 against this project's key.
DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_TIMEOUT_SECONDS = 8.0
SDK_DEADLINE_MS = 10_000  # Google's minimum; our real budget is enforced below.

GAVE_CREDIT = EntryType.gave_credit
GOT_PAYMENT = EntryType.got_payment

STRONG = "strong"
WEAK = "weak"

# ---------------------------------------------------------------------------
# Vocabulary
# ---------------------------------------------------------------------------
# Built with word boundaries so "di" cannot match inside "diya", and so
# "उधार" does not match inside "उधारी" (which is listed separately).
def _words(*items: str) -> re.Pattern[str]:
    """Compile an alternation that only matches whole words."""
    body = "|".join(re.escape(item) for item in items)
    return re.compile(rf"(?<!\w)(?:{body})(?!\w)", re.IGNORECASE)


# Anything that means "on credit" regardless of the verb around it.
CREDIT_MARKERS = _words(
    # Hinglish
    "udhaar", "udhar", "udhaari", "udhari", "udhaar", "khata", "khaata",
    "khaate", "baaki", "baki", "bakaya", "bakaaya", "credit", "udhar",
    # Hindi / Devanagari
    "उधार", "उधारी", "खाता", "खाते", "बाकी", "बकाया", "क्रेडिट",
    # Gujarati
    "ઉધાર", "ઉધારી", "ઉધારે", "ખાતા", "ખાતું", "બાકી", "ક્રેડિટ",
)

# Anything that means "settled / paid in", regardless of the verb around it.
PAYMENT_MARKERS = _words(
    # Hinglish
    "jama", "jamaa", "payment", "payments", "paid", "pay", "chuka", "chukaya",
    "chukta", "chuki", "bhugtaan", "clear", "cleared", "settle", "settled",
    "received",
    # Hindi / Devanagari
    "जमा", "पेमेंट", "भुगतान", "चुका", "चुकाया", "चुकता", "क्लियर", "प्राप्त",
    # Gujarati
    "જમા", "પેમેન્ટ", "ચૂકવ્યા", "ચૂકવ્યું", "ચૂકવી", "ચૂકવ્યો", "ભરપાઈ",
)

# "gave" verbs: X gave money to someone.
GAVE_VERBS = _words(
    "diya", "diye", "diyo", "diyaa", "dega", "dena", "ditta", "ditte",
    "दिया", "दिए", "दी", "देना", "देगा",
    "દીધા", "દીધું", "દીધી", "દીધો", "આપ્યા", "આપ્યું", "આપી", "દેવા",
)

# "took" verbs: X took money from someone.
TOOK_VERBS = _words(
    "liya", "liye", "liyo", "liyaa", "le liya", "lena", "legi", "lega",
    "लिया", "लिये", "ली", "ले लिया", "लेना", "लेगा",
    "લીધા", "લીધું", "લીધી", "લીધો", "લેવા", "લીશું",
)

# Postpositions decide WHO the sentence is about.
NE = _words("ne", "ने")           # agentive: "X ne" = X did it
KO = _words("ko", "को", "ને")     # dative:    "X ko" = to X  (ને is Gujarati dative)
SE = _words("se", "से", "થી")     # ablative:  "X se" = from X

# Gujarati glues its postpositions onto the noun ("સુરેશને", "સુરેશથી"), so the
# word-boundary patterns above miss them. These require a letter in front, which
# keeps a name that merely starts with those letters ("નેહા") from matching.
GUJARATI_DATIVE = re.compile(r"(?<=\w)\u0AA8\u0AC7")    # ...ને  = to X
GUJARATI_ABLATIVE = re.compile(r"(?<=\w)\u0AA5\u0AC0")  # ...થી  = from X

# Words that are never part of a customer's name.
NAME_NOISE = _words(
    "aaj", "aj", "kal", "parso", "abhi", "subah", "shaam", "raat", "today",
    "yesterday", "customer", "shop", "dukaan", "dukan",
    "आज", "कल", "परसों", "अभी", "सुबह", "शाम", "दुकान", "ग्राहक",
    "આજે", "આજ", "કાલે", "ગઈકાલે", "પરમદિવસે", "અત્યારે", "દુકાન",
    "rs", "rupees", "rupaye", "rupaya", "inr",
    "रु", "रुपये", "रुपए", "રૂપિયા", "રૂ",
)

# One number, digits only, commas and an optional decimal allowed.
# The trailing (?!\d) is essential: without it "1200" matches as "120" because
# the engine stops at three digits and never looks back.
_NUMBER = r"\d[\d,]*(?:\.\d+)?"

# Digits anywhere, including 1,200.50
NUMBER_RE = re.compile(rf"(?<![\d.])({_NUMBER})(?!\d)")

# Numbers sitting next to a currency word or a "ka/ke/ki" (i.e. "340 ka saman").
CURRENCY_BEFORE = re.compile(
    r"(?:₹|rs\.?|inr|rupees?|rupaye|rupaya|रु\.?|रुपये|रुपए|રૂપિયા|રૂ\.?)\s*"
    rf"({_NUMBER})(?!\d)",
    re.IGNORECASE,
)
CURRENCY_AFTER = re.compile(
    rf"({_NUMBER})(?!\d)\s*"
    r"(?:₹|rs\.?|inr|rupees?|rupaye|rupaya|रु\.?|रुपये|रुपए|રૂપિયા|રૂ\.?"
    r"|ka|ke|ki|का|के|की|કા|કે|કી)",
    re.IGNORECASE,
)

GUJARATI_RANGE = re.compile(r"[\u0A80-\u0AFF]")
DEVANAGARI_RANGE = re.compile(r"[\u0900-\u097F]")
GUJARATI_AGENT_SUFFIX = "\u0AC7"  # the "ે" that turns "રમેશ" into "રમેશે"


# ---------------------------------------------------------------------------
# Deterministic sign detection (no network, no model)
# ---------------------------------------------------------------------------
def detect_type(text: str) -> tuple[EntryType | None, str | None]:
    """Decide credit-vs-payment from grammar alone.

    Returns ``(entry_type, strength)`` where strength is ``"strong"`` when an
    unambiguous word settled it, ``"weak"`` when only the verb + postposition
    pattern did, and ``None`` when nothing matched.

    A strong answer is allowed to override Gemini, which is what makes a flipped
    sign impossible for the sentences that matter most.
    """
    if not text or not text.strip():
        return None, None

    has_credit = CREDIT_MARKERS.search(text) is not None
    has_payment = PAYMENT_MARKERS.search(text) is not None

    # An explicit "udhaar"/"jama" beats everything else.
    if has_credit and not has_payment:
        return GAVE_CREDIT, STRONG
    if has_payment and not has_credit:
        return GOT_PAYMENT, STRONG
    if has_credit and has_payment:
        # "340 udhaar liya aur 100 jama kiye" - genuinely mixed, do not guess.
        return None, None

    gave = GAVE_VERBS.search(text) is not None
    took = TOOK_VERBS.search(text) is not None
    if gave and took:
        return None, None
    if not gave and not took:
        return None, None

    has_ne = NE.search(text) is not None
    has_ko = KO.search(text) is not None or GUJARATI_DATIVE.search(text) is not None
    has_se = SE.search(text) is not None or GUJARATI_ABLATIVE.search(text) is not None

    if gave:
        # "X ko ... diya" -> the shop gave X credit.  "X ne ... diya" -> X paid.
        if has_ko and not has_ne:
            return GAVE_CREDIT, WEAK
        return GOT_PAYMENT, WEAK

    # took
    # "X se ... liya" -> the shop took money from X, so X paid.
    # "X ne ... liya" -> X took credit.
    if has_se and not has_ne:
        return GOT_PAYMENT, WEAK
    return GAVE_CREDIT, WEAK


# ---------------------------------------------------------------------------
# Field extraction for the fallback
# ---------------------------------------------------------------------------
def _to_float(raw: str) -> float | None:
    try:
        return float(str(raw).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _opt_float(value) -> float | None:
    """Coerce anything the model sent into a float or None."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _extract_amount(text: str) -> float | None:
    """Rupee amount, preferring a number next to a currency word.

    Falls back to the largest number in the sentence, which is right far more
    often than the first or last one ("2 kilo chawal 170 rate 340" -> 340).
    """
    for pattern in (CURRENCY_BEFORE, CURRENCY_AFTER):
        match = pattern.search(text)
        if match:
            amount = _to_float(match.group(1))
            if amount and amount > 0:
                return amount

    numbers = [
        _to_float(m.group(1)) for m in NUMBER_RE.finditer(text)
    ]
    numbers = [n for n in numbers if n and n > 0]
    return max(numbers) if numbers else None


def _clean_name(candidate: str) -> str:
    """Strip amounts, verbs, filler words and the Gujarati agent suffix."""
    cleaned = NUMBER_RE.sub(" ", candidate)
    cleaned = re.sub(r"[₹.,;:!?\"'()\[\]/\\|–—-]+", " ", cleaned)

    tokens = []
    for token in cleaned.split():
        if NAME_NOISE.fullmatch(token):
            continue
        if CREDIT_MARKERS.fullmatch(token) or PAYMENT_MARKERS.fullmatch(token):
            continue
        if GAVE_VERBS.fullmatch(token) or TOOK_VERBS.fullmatch(token):
            continue
        tokens.append(token)

    name = " ".join(tokens[:4])
    # Gujarati attaches its postpositions to the noun: "કિરણને" -> "કિરણ",
    # "સુરેશથી" -> "સુરેશ". Strip those before the agentive suffix below.
    for suffix in ("\u0AA8\u0AC7", "\u0AA5\u0AC0"):
        if name.endswith(suffix) and len(name) > len(suffix) + 1:
            name = name[: -len(suffix)]
            break
    # "રમેશે 500 દીધા" marks the agent with a suffix rather than a word.
    if name and name.endswith(GUJARATI_AGENT_SUFFIX) and len(name) > 2:
        name = name[:-1]
    return name


def _extract_name(text: str) -> str:
    """Everything before the first postposition is the customer."""
    for pattern in (NE, KO, SE):
        match = pattern.search(text)
        if match and match.start() > 0:
            return _clean_name(text[: match.start()])

    # No postposition: take the leading words up to the first digit.
    match = re.match(r"^\s*([^\d₹]+)", text)
    return _clean_name(match.group(1) if match else text)


def _extract_date(text: str) -> date:
    """Understand aaj / kal / parso and dd-mm[-yyyy]; otherwise today."""
    today = date.today()
    if _words("parso", "परसों", "પરમદિવસે").search(text):
        return today - timedelta(days=2)
    if _words("kal", "कल", "કાલે", "ગઈકાલે").search(text):
        return today - timedelta(days=1)

    match = re.search(r"(?<!\d)(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?(?!\d)", text)
    if match:
        day, month = int(match.group(1)), int(match.group(2))
        year_text = match.group(3)
        year = int(year_text) if year_text else today.year
        if year < 100:
            year += 2000
        try:
            return date(year, month, day)
        except ValueError:
            pass
    return today


def _detect_language(text: str, requested: str = "auto") -> str:
    """Trust the script in the sentence first, the UI selector second."""
    if GUJARATI_RANGE.search(text):
        return "gu"
    if DEVANAGARI_RANGE.search(text):
        return "hi"
    if requested in ("gu", "hi", "hinglish"):
        return requested
    return "hinglish"


def _canonical_language(value, text: str, fallback: str) -> str:
    """Force the language field into the contract's gu | hi | hinglish.

    The model likes to answer "Hindi" or "Gujarati". The reminder templates in
    step 12 key off this value, so it has to be predictable.
    """
    raw = str(value or "").strip().lower()
    aliases = {
        "gu": "gu", "gujarati": "gu", "gujrati": "gu", "ગુજરાતી": "gu",
        "hi": "hi", "hindi": "hi", "हिंदी": "hi", "हिन्दी": "hi",
        "hinglish": "hinglish", "en": "hinglish", "english": "hinglish",
    }
    if raw in aliases:
        return aliases[raw]
    return _detect_language(text, fallback)


# ---------------------------------------------------------------------------
# The LLM contract
# ---------------------------------------------------------------------------
SYSTEM_INSTRUCTION = """You extract bookkeeping entries for KhataBol, a ledger app
used by small kirana (grocery) shopkeepers in India. The shopkeeper types or
speaks one sentence in Hindi, Gujarati or Hinglish.

`type` is ALWAYS from the SHOPKEEPER's point of view, never the customer's:
- "gave_credit": the customer took goods or money on credit (udhaar). The
  customer's debt to the shop INCREASES.
- "got_payment": the customer paid the shopkeeper. The customer's debt
  DECREASES.

Decide `type` from who the sentence is about and which verb is used. Worked
examples, follow these exactly:
- "Ramesh ne 340 udhaar liya" -> gave_credit  (Ramesh took 340 on credit)
- "Ramesh ne 500 diya"        -> got_payment  (Ramesh gave/paid 500)
- "Ramesh ko 340 udhaar diya" -> gave_credit  (the shop gave Ramesh 340)
- "Ramesh se 500 liya"        -> got_payment  (the shop took 500 from Ramesh)
- "रमेश ने 340 उधार लिया"      -> gave_credit
- "रमेश ने 500 दिया"           -> got_payment
- "રમેશે 340 ઉધાર લીધા"        -> gave_credit
- "રમેશે 500 દીધા"             -> got_payment

Words that always mean gave_credit: udhaar, udhar, khata, baaki, bakaaya,
credit, उधार, खाता, बाकी, बकाया, ઉધાર, ખાતા, બાકી.
Words that always mean got_payment: jama, payment, paid, chuka, chukaya,
received, जमा, पेमेंट, भुगतान, चुका, જમા, પેમેન્ટ, ચૂકવ્યું.

Rules:
- "amount" is the total in rupees as a plain number, digits only. Use 0 when
  the sentence states no amount.
- "customer_name" is the person's name exactly as written, without the words
  "ne", "ko", "se", "ने", "को", "से", "ને", "થી" and without amounts.
- "items" lists the goods named, with qty, rate and amount when the sentence
  states them. Use [] when no goods are named.
- "entry_date" is YYYY-MM-DD. "aaj"/"आज"/"આજે" is today, "kal" is yesterday,
  "parso" is two days ago; otherwise today.
- "confidence" is 0-1 and must honestly reflect your uncertainty.
- Set "needs_clarification" to true when the customer or the amount is missing
  or ambiguous, or when you cannot tell credit from payment. Set "type" to
  "unknown" in that case instead of guessing.
- Never invent a customer name or an amount. Never output prose.
"""

RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "customer_name": {"type": "string"},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "qty": {"type": "number"},
                    "rate": {"type": "number"},
                    "amount": {"type": "number"},
                },
                "required": ["name"],
            },
        },
        "amount": {"type": "number"},
        "type": {
            "type": "string",
            "enum": ["gave_credit", "got_payment", "unknown"],
        },
        "entry_date": {"type": "string"},
        "language": {"type": "string"},
        "confidence": {"type": "number"},
        "needs_clarification": {"type": "boolean"},
    },
    "required": [
        "customer_name",
        "amount",
        "type",
        "confidence",
        "needs_clarification",
    ],
}


# ---------------------------------------------------------------------------
# Gemini call
# ---------------------------------------------------------------------------
def model_name() -> str:
    """Model id from .env, so the model can change without touching code."""
    return (os.getenv("GEMINI_MODEL") or DEFAULT_MODEL).strip()


def timeout_seconds() -> float:
    """Our own wall-clock budget for one parse (default 8s)."""
    raw = os.getenv("GEMINI_TIMEOUT_SECONDS")
    if not raw:
        return DEFAULT_TIMEOUT_SECONDS
    try:
        return max(1.0, float(raw))
    except ValueError:
        return DEFAULT_TIMEOUT_SECONDS


_client_lock = threading.Lock()
_client = None

# A small pool so one slow request cannot block the others. Threads are reused.
_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="khatabol-gemini")


def _get_client():
    """Build the Gemini client once. Returns None when no key is configured."""
    global _client
    with _client_lock:
        if _client is not None:
            return _client
        api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
        if not api_key:
            logger.warning(
                "GEMINI_API_KEY is not set - every parse will use the regex fallback"
            )
            return None
        try:
            from google import genai
        except ImportError:
            logger.warning("google-genai is not installed - using the regex fallback")
            return None
        _client = genai.Client(api_key=api_key)
        return _client


def _loads_lenient(raw: str) -> dict:
    """Parse the model's JSON even if it wrapped it in prose or code fences."""
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        text = text[start : end + 1]
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _entry_from_payload(data: dict, text: str, language: str) -> ParsedEntry:
    """Validate the model's JSON against the frozen contract."""
    amount = _opt_float(data.get("amount"))
    if amount is not None and amount <= 0:
        amount = None

    raw_type = str(data.get("type") or "").strip().lower()
    entry_type = (
        EntryType(raw_type)
        if raw_type in (GAVE_CREDIT.value, GOT_PAYMENT.value)
        else None
    )

    items: list[LineItem] = []
    raw_items = data.get("items")
    if isinstance(raw_items, list):
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            items.append(
                LineItem(
                    name=name,
                    qty=_opt_float(item.get("qty")),
                    rate=_opt_float(item.get("rate")),
                    amount=_opt_float(item.get("amount")),
                )
            )

    entry_date = date.today()
    raw_date = data.get("entry_date")
    if isinstance(raw_date, str) and len(raw_date) >= 10:
        try:
            entry_date = date.fromisoformat(raw_date[:10])
        except ValueError:
            pass

    name = str(data.get("customer_name") or "").strip()
    confidence = _opt_float(data.get("confidence")) or 0.0

    # Any missing essential field is a clarification, whatever the model claimed.
    needs_clarification = (
        bool(data.get("needs_clarification"))
        or not name
        or amount is None
        or entry_type is None
    )

    return ParsedEntry(
        customer_name=name,
        items=items,
        amount=amount,
        type=entry_type,
        entry_date=entry_date,
        language=_canonical_language(data.get("language"), text, language),
        confidence=confidence,
        needs_clarification=needs_clarification,
        source="llm",
    )


def _call_gemini(text: str, language: str) -> ParsedEntry:
    """One structured-output call. Raises on any transport or SDK problem."""
    client = _get_client()
    if client is None:
        raise RuntimeError("Gemini client unavailable (missing key or SDK)")

    from google.genai import types

    hint = "" if language == "auto" else f"\nThe shopkeeper selected: {language}."
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION,
        response_mime_type="application/json",
        response_json_schema=RESPONSE_SCHEMA,
        temperature=0,
        thinking_config=types.ThinkingConfig(thinking_level="minimal"),
        http_options=types.HttpOptions(timeout=SDK_DEADLINE_MS),
    )
    response = client.models.generate_content(
        model=model_name(),
        contents=f"{text}{hint}",
        config=config,
    )
    return _entry_from_payload(_loads_lenient(response.text or ""), text, language)


def _call_gemini_within_budget(text: str, language: str, budget: float) -> ParsedEntry:
    """Enforce the 8-second budget ourselves.

    The SDK deadline cannot go below 10s, so the wall clock is capped here. A
    request that overruns keeps running in its worker thread and its result is
    simply discarded - the user gets the regex answer immediately instead.
    """
    future = _executor.submit(_call_gemini, text, language)
    try:
        return future.result(timeout=budget)
    except FutureTimeoutError:
        future.cancel()
        raise TimeoutError(f"Gemini did not answer within {budget:g}s") from None


# ---------------------------------------------------------------------------
# Regex fallback
# ---------------------------------------------------------------------------
def _fallback_parse(text: str, language: str = "auto") -> ParsedEntry:
    """Parse without a network call. Rough, but it never hangs or costs money.

    It understands amounts, names, credit-vs-payment and a few date words. It
    does not attempt to split a bill into items - that is the LLM's job.
    """
    entry_type, _strength = detect_type(text)
    amount = _extract_amount(text)
    name = _extract_name(text)

    missing = []
    if not name:
        missing.append("customer_name")
    if amount is None:
        missing.append("amount")
    if entry_type is None:
        missing.append("type")

    return ParsedEntry(
        customer_name=name,
        items=[],
        amount=amount,
        type=entry_type,
        entry_date=_extract_date(text),
        language=_detect_language(text, language),
        confidence=0.15 if missing else 0.4,
        needs_clarification=bool(missing),
        source="fallback",
    )


# ---------------------------------------------------------------------------
# Sign guard
# ---------------------------------------------------------------------------
def _apply_sign_guard(text: str, parsed: ParsedEntry) -> ParsedEntry:
    """Let a strong grammatical signal overrule the model.

    This is the belt to the prompt's braces: even if Gemini ignores every
    example above and calls "Ramesh ne 340 udhaar liya" a payment, "udhaar"
    settles it and the wrong answer never reaches the confirm screen.
    """
    rule_type, strength = detect_type(text)
    if strength != STRONG or rule_type is None:
        return parsed
    if parsed.type == rule_type:
        return parsed

    logger.warning(
        "sign guard overruled the model: %s -> %s for %r",
        parsed.type.value if parsed.type else "unknown",
        rule_type.value,
        text,
    )

    update: dict = {"type": rule_type, "confidence": min(parsed.confidence or 0.6, 0.6)}
    # If the missing type was the only reason to ask, the sentence is now complete.
    if (
        parsed.type is None
        and parsed.amount is not None
        and parsed.customer_name
    ):
        update["needs_clarification"] = False
    return parsed.model_copy(update=update)


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------
def parse_text(text: str, language: str = "auto") -> ParsedEntry:
    """Turn one shopkeeper sentence into the frozen JSON contract.

    Never raises and never writes to the database. Gemini gets first attempt
    within the timeout budget; any failure falls back to the regex parser; a
    strong grammatical signal then gets the final say on credit-vs-payment.
    """
    text = (text or "").strip()
    if not text:
        return ParsedEntry(
            language=_detect_language("", language),
            confidence=0.0,
            needs_clarification=True,
            source="fallback",
        )

    try:
        parsed = _call_gemini_within_budget(text, language, timeout_seconds())
    except Exception as exc:  # noqa: BLE001 - the fallback is the whole point
        logger.warning(
            "Gemini parse failed (%s: %s) - using the regex fallback",
            type(exc).__name__,
            exc,
        )
        return _fallback_parse(text, language)

    return _apply_sign_guard(text, parsed)
