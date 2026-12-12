"""Reminder messages and UPI payment links — templates, never an LLM call.

Why templates instead of the model
----------------------------------
A reminder goes out in the shopkeeper's name to a real customer. It has to be
instant (the shopkeeper is standing in front of them), free (it is sent dozens
of times a day) and, above all, correct — an LLM that rounds ₹340 to ₹300 in a
payment request is a disaster. Three fixed templates and a formatted number
cannot drift.

Why the message names the UPI ID instead of the deep link
---------------------------------------------------------
``upi://pay?...`` is a phone-only URL scheme. Pasted into WhatsApp it is dead
text on most devices and looks broken on the rest. So the message carries the
readable UPI ID and the amount, which a customer can act on from any phone, and
the deep link is returned separately as ``upi_link`` for the shopkeeper to tap.
"""

from __future__ import annotations

import re
from urllib.parse import quote

# Kept in step with app.db's defaults; imported lazily to avoid a cycle.
FALLBACK_SHOP_NAME = "Meri Dukaan"

LANGUAGES = ("hinglish", "hi", "gu")

# One template per language. {name} {shop} {amount} {age} {upi} are filled in.
TEMPLATES: dict[str, str] = {
    "hinglish": (
        "Namaste {name} ji,\n"
        "{shop} se yaad dilana chahte hain \u2014 aapka \u20b9{amount} ka hisaab baaki hai{age}.\n"
        "UPI se bhej dein: {upi}\n"
        "Dhanyavaad!"
    ),
    "hi": (
        "\u0928\u092e\u0938\u094d\u0924\u0947 {name} \u091c\u0940,\n"
        "{shop} \u0915\u0940 \u0913\u0930 \u0938\u0947 \u092f\u093e\u0926 \u0926\u093f\u0932\u093e \u0930\u0939\u0947 \u0939\u0948\u0902 \u2014 "
        "\u0906\u092a\u0915\u093e \u20b9{amount} \u092c\u093e\u0915\u0940 \u0939\u0948{age}\u0964\n"
        "UPI \u0938\u0947 \u092d\u0947\u091c \u0926\u0947\u0902: {upi}\n"
        "\u0927\u0928\u094d\u092f\u0935\u093e\u0926!"
    ),
    "gu": (
        "\u0aa8\u0aae\u0ab8\u0acd\u0aa4\u0ac7 {name},\n"
        "{shop} \u0aa4\u0ab0\u0aab\u0aa5\u0ac0 \u0aaf\u0abe\u0aa6 \u0a95\u0ab0\u0abe\u0ab5\u0ac0\u0a8f \u0a9b\u0ac0\u0a8f \u2014 "
        "\u0aa4\u0aae\u0abe\u0ab0\u0abe \u20b9{amount} \u0aac\u0abe\u0a95\u0ac0 \u0a9b\u0ac7{age}.\n"
        "UPI \u0aa5\u0ac0 \u0aae\u0acb\u0a95\u0ab2\u0ac0 \u0aa6\u0acb: {upi}\n"
        "\u0a86\u0aad\u0abe\u0ab0!"
    ),
}

# How the age of the debt is worded. Empty when it is from today.
AGE_PHRASES: dict[str, str] = {
    "hinglish": " ({days} din se)",
    "hi": " ({days} \u0926\u093f\u0928 \u0938\u0947)",
    "gu": " ({days} \u0aa6\u0abf\u0ab5\u0ab8\u0aa5\u0ac0)",
}

_LANGUAGE_ALIASES = {
    "hinglish": "hinglish",
    "en": "hinglish",
    "english": "hinglish",
    "hi": "hi",
    "hindi": "hi",
    "hin": "hi",
    "gu": "gu",
    "gujarati": "gu",
    "gujrati": "gu",
}


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------
def normalise_language(value: str | None) -> str:
    """Map anything the caller sends onto one of the three templates."""
    return _LANGUAGE_ALIASES.get(str(value or "").strip().lower(), "hinglish")


def _indian_group(digits: str) -> str:
    """Group digits the Indian way: 1234567 -> 12,34,567.

    Last three digits, then pairs. A kirana shop reading a message aloud expects
    this, not 1,234,567.
    """
    if len(digits) <= 3:
        return digits
    head, tail = digits[:-3], digits[-3:]
    pairs: list[str] = []
    while len(head) > 2:
        pairs.insert(0, head[-2:])
        head = head[:-2]
    if head:
        pairs.insert(0, head)
    return ",".join(pairs + [tail])


def format_amount(amount: float) -> str:
    """340.0 -> "340", 340.5 -> "340.50", 12345.0 -> "12,345"."""
    value = round(float(amount or 0), 2)
    sign = "-" if value < 0 else ""
    value = abs(value)
    if value == int(value):
        return sign + _indian_group(str(int(value)))
    whole, paise = f"{value:.2f}".split(".")
    return f"{sign}{_indian_group(whole)}.{paise}"


# ---------------------------------------------------------------------------
# Message
# ---------------------------------------------------------------------------
def build_message(
    *,
    customer_name: str,
    amount: float,
    days_old: int = 0,
    shop_name: str = "",
    upi_id: str = "",
    language: str = "hinglish",
) -> str:
    """Fill one template. Deterministic: same input, same message, no network."""
    lang = normalise_language(language)
    template = TEMPLATES[lang]

    age = ""
    if days_old and days_old > 0:
        age = AGE_PHRASES[lang].format(days=int(days_old))

    return template.format(
        name=(customer_name or "").strip() or "\u0917\u094d\u0930\u093e\u0939\u0915",
        shop=(shop_name or "").strip() or FALLBACK_SHOP_NAME,
        amount=format_amount(amount),
        age=age,
        upi=(upi_id or "").strip(),
    )


# ---------------------------------------------------------------------------
# Links
# ---------------------------------------------------------------------------
def build_upi_link(
    *,
    upi_id: str,
    shop_name: str = "",
    amount: float,
    note: str = "KhataBol udhaar",
) -> str:
    """Build upi://pay?pa=...&pn=...&am=...&cu=INR&tn=...

    Every value is percent-encoded with ``quote(safe="")``. Two details matter:
    a shop name with a space must become ``%20`` and not ``+`` (some UPI apps
    treat a literal ``+`` as part of the payee name), and an ``&`` or ``?`` in
    the name must not be able to inject extra parameters.

    Returns "" when the UPI ID is missing or obviously malformed, so the UI can
    hide the button instead of handing the customer a broken link.
    """
    vpa = (upi_id or "").strip()
    if "@" not in vpa or len(vpa) < 3:
        return ""

    params = [
        ("pa", vpa),
        ("pn", (shop_name or "").strip() or FALLBACK_SHOP_NAME),
        ("am", format_amount(amount).replace(",", "")),
        ("cu", "INR"),
        ("tn", note),
    ]
    query = "&".join(f"{key}={quote(str(value), safe='')}" for key, value in params)
    return f"upi://pay?{query}"


def build_whatsapp_link(message: str, phone: str | None = None) -> str:
    """A wa.me link that opens WhatsApp with the message already typed.

    With a phone number it targets that chat; without one it opens WhatsApp's
    contact picker, which is what a shopkeeper wants anyway. A 10-digit Indian
    number gets the 91 country code, since wa.me requires it.
    """
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 10:
        digits = "91" + digits
    elif digits.startswith("0") and len(digits) == 11:
        digits = "91" + digits[1:]

    return f"https://wa.me/{digits}?text={quote(message or '', safe='')}"
