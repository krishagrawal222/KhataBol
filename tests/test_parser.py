"""Twenty real shopkeeper sentences through every layer of the parser.

Run it with:

    .venv\\Scripts\\python.exe tests\\test_parser.py

It checks three independent paths, because they fail in different ways:

1. detect_type()  - the deterministic grammar rules. Must be right even with
                    no internet, no API key and no model.
2. _fallback_parse - the offline regex parser.
3. parse_text()   - the real path, Gemini plus the sign guard.

The sign is the thing that matters. A parser that gets the amount slightly
wrong is annoying; one that turns "Ramesh paid 500" into "Ramesh owes 500 more"
is a bug that loses a shopkeeper his money.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

# Windows consoles default to cp1252 and cannot print Devanagari or Gujarati.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from app.llm import _fallback_parse, detect_type, parse_text  # noqa: E402

GAVE_CREDIT = "gave_credit"
GOT_PAYMENT = "got_payment"

# The Gemini free tier allows 15 requests per minute for gemini-3.5-flash-lite.
# Without pacing, the live pass below trips a 429 and silently measures the
# fallback instead of the model. 4.5s between calls keeps it under the limit.
PACE_SECONDS = 4.5

# (sentence, expected type, expected amount, expected name fragment)
CASES: list[tuple[str, str, float, str]] = [
    # --- Hinglish, credit given -------------------------------------------
    ("Ramesh ne 340 udhaar liya", GAVE_CREDIT, 340, "Ramesh"),
    ("Suresh bhai ne 1250 ka saman udhaar liya", GAVE_CREDIT, 1250, "Suresh"),
    ("Priya ne 500 udhar liya", GAVE_CREDIT, 500, "Priya"),
    ("Aaj Mahesh ne 2000 ka maal khaate mein liya", GAVE_CREDIT, 2000, "Mahesh"),
    ("Kiran ko 750 udhaar diya", GAVE_CREDIT, 750, "Kiran"),
    # --- Hinglish, payment received ---------------------------------------
    ("Ramesh ne 500 diya", GOT_PAYMENT, 500, "Ramesh"),
    ("Suresh ne 1200 jama kiye", GOT_PAYMENT, 1200, "Suresh"),
    ("Priya ne 300 payment kiya", GOT_PAYMENT, 300, "Priya"),
    ("Mahesh se 800 liya", GOT_PAYMENT, 800, "Mahesh"),
    # --- Hindi (Devanagari), credit given ---------------------------------
    ("रमेश ने 340 उधार लिया", GAVE_CREDIT, 340, "रमेश"),
    ("सुरेश ने 1500 का सामान उधार लिया", GAVE_CREDIT, 1500, "सुरेश"),
    ("किरण को 600 उधार दिया", GAVE_CREDIT, 600, "किरण"),
    # --- Hindi (Devanagari), payment received -----------------------------
    ("रमेश ने 500 दिया", GOT_PAYMENT, 500, "रमेश"),
    ("सुरेश ने 900 जमा किए", GOT_PAYMENT, 900, "सुरेश"),
    ("प्रिया से 450 लिया", GOT_PAYMENT, 450, "प्रिया"),
    # --- Gujarati, credit given -------------------------------------------
    ("રમેશે 340 ઉધાર લીધા", GAVE_CREDIT, 340, "રમેશ"),
    ("સુરેશને 1200 ઉધાર દીધા", GAVE_CREDIT, 1200, "સુરેશ"),
    ("કિરણને 800 ઉધાર આપ્યા", GAVE_CREDIT, 800, "કિરણ"),
    # --- Gujarati, payment received ---------------------------------------
    ("રમેશે 500 દીધા", GOT_PAYMENT, 500, "રમેશ"),
    ("સુરેશે 1500 ચૂકવ્યા", GOT_PAYMENT, 1500, "સુરેશ"),
]


def _type_of(value) -> str | None:
    return value.value if hasattr(value, "value") else value


def _verdict(entry_type, amount, name, expected_type, expected_amount, expected_name) -> str:
    """PASS only when type, amount and name all match. Type is listed first."""
    problems = []
    if _type_of(entry_type) != expected_type:
        problems.append(f"type={_type_of(entry_type)} want {expected_type}")
    if amount is None or abs(float(amount) - expected_amount) > 0.01:
        problems.append(f"amount={amount} want {expected_amount:g}")
    if not name or expected_name not in name:
        problems.append(f"name={name!r} want {expected_name!r}")
    return "PASS" if not problems else "FAIL (" + ", ".join(problems) + ")"


def _report(title: str, results: list[bool]) -> int:
    correct = sum(results)
    print(f"\n  {title}: {correct}/{len(results)} correct")
    return correct


def main() -> int:
    print("=" * 78)
    print(f"KhataBol parser — {len(CASES)} sentences")
    print("=" * 78)

    # ---- 1. deterministic sign rules ------------------------------------
    print("\n[1] detect_type() — grammar only, no network")
    det_results = []
    for sentence, expected_type, _amount, _name in CASES:
        entry_type, strength = detect_type(sentence)
        ok = _type_of(entry_type) == expected_type
        det_results.append(ok)
        if not ok:
            print(f"    FAIL {sentence!r}: got {_type_of(entry_type)} ({strength})")
    _report("detect_type", det_results)

    # ---- 2. offline regex fallback --------------------------------------
    print("\n[2] _fallback_parse() — offline regex")
    fb_results = []
    for sentence, expected_type, expected_amount, expected_name in CASES:
        parsed = _fallback_parse(sentence)
        verdict = _verdict(
            parsed.type, parsed.amount, parsed.customer_name,
            expected_type, expected_amount, expected_name,
        )
        fb_results.append(verdict == "PASS")
        print(f"    {verdict:<12} {sentence}")
    _report("fallback", fb_results)

    # ---- 3. the real path: Gemini + sign guard ---------------------------
    print("\n[3] parse_text() — Gemini live, with the sign guard")
    live_results = []
    sign_results = []
    sources: dict[str, int] = {}
    for index, (sentence, expected_type, expected_amount, expected_name) in enumerate(CASES):
        if index and PACE_SECONDS:
            time.sleep(PACE_SECONDS)  # stay under the free tier's 15 requests/min
        parsed = parse_text(sentence)
        sources[parsed.source] = sources.get(parsed.source, 0) + 1
        verdict = _verdict(
            parsed.type, parsed.amount, parsed.customer_name,
            expected_type, expected_amount, expected_name,
        )
        live_results.append(verdict == "PASS")
        sign_results.append(_type_of(parsed.type) == expected_type)
        print(f"    {verdict:<12} {sentence}")
        print(
            f"                 -> {_type_of(parsed.type)}, ₹{parsed.amount}, "
            f"{parsed.customer_name!r}, {parsed.language}, "
            f"conf={parsed.confidence:.2f}, via {parsed.source}"
        )
    _report("parse_text", live_results)
    print(f"  sources used: {sources}")

    # ---- summary ---------------------------------------------------------
    total = len(CASES)
    print("\n" + "=" * 78)
    print(f"  detect_type   {sum(det_results):2d}/{total}")
    print(f"  fallback      {sum(fb_results):2d}/{total}")
    print(f"  parse_text    {sum(live_results):2d}/{total}")
    print("=" * 78)

    # The sign is non-negotiable, so it gets its own line.
    sign_ok = sum(sign_results)
    print(f"\n  credit/payment sign correct: {sign_ok}/{total}")
    return 0 if sign_ok == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
