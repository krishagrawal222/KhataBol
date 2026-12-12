"""Tests for the dues dashboard, reminders and shop settings.

Run it with:

    .venv\\Scripts\\python.exe tests\\test_reminders.py

Uses a throwaway SQLite file in a temp folder, so data/khatabol.db is untouched.
The things being proved here are the ones that cost a shopkeeper real money or
real goodwill:

1. The UPI link is a valid upi://pay URL with every value percent-encoded, so a
   shop name containing a space or an "&" cannot corrupt the payment request.
2. The message states the exact balance in the customer's language, and never
   invents a number.
3. The default UPI ID is a placeholder, and the API says so, so nobody sends a
   real customer to a fake address by accident.
4. A settled customer cannot be sent a reminder asking for money they paid.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

# Windows consoles default to cp1252 and cannot print Devanagari or Gujarati.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Point the app at a scratch database BEFORE app.main is imported.
TMP_DIR = Path(tempfile.mkdtemp(prefix="khatabol-reminder-test-"))
os.environ["DATABASE_PATH"] = str(TMP_DIR / "test.db")
# Keep the demo seeder out of the fixture database: these tests assert exact
# customer counts and would otherwise count eight seeded strangers.
os.environ["KHATABOL_SEED"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from app import db, reminders  # noqa: E402
from app.main import app  # noqa: E402

GAVE_CREDIT = "gave_credit"
GOT_PAYMENT = "got_payment"

PASSED: list[str] = []
FAILED: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    """Record and print one assertion."""
    if condition:
        PASSED.append(name)
        print(f"  PASS  {name}")
    else:
        FAILED.append(name)
        print(f"  FAIL  {name}  {detail}")


def add(client: TestClient, name: str, entry_type: str, amount: float,
        entry_date: str | None = None) -> dict:
    payload: dict = {"customer_name": name, "type": entry_type, "amount": amount}
    if entry_date:
        payload["entry_date"] = entry_date
    response = client.post("/api/entries", json=payload)
    if response.status_code != 201:
        raise AssertionError(f"POST /api/entries failed: {response.status_code} {response.text}")
    return response.json()


def query_params(url: str) -> dict[str, list[str]]:
    """Pull the query string out of a upi:// URL.

    urlparse does not treat upi:// as a network scheme, so the parts are read
    from the raw string the same way a UPI app would.
    """
    return parse_qs(url.split("?", 1)[1], keep_blank_values=True)


def run() -> int:
    today = date.today()
    old_date = (today - timedelta(days=34)).isoformat()

    with TestClient(app) as client:
        # --- 1. settings start on a clearly marked placeholder ----------------
        print("\n1. Settings defaults")
        settings = client.get("/api/settings").json()
        check("shop name has a default", bool(settings["shop_name"]),
              f"got {settings['shop_name']!r}")
        check("UPI ID defaults to the placeholder 'demo@upi'",
              settings["upi_id"] == "demo@upi", f"got {settings['upi_id']!r}")
        check("the API flags the UPI ID as a placeholder",
              settings["upi_is_placeholder"] is True)

        # --- 2. saving settings round-trips through the database --------------
        print("\n2. Saving settings")
        saved = client.put("/api/settings", json={
            "shop_name": "Shah Kirana Store",
            "upi_id": "shahkirana@okhdfcbank",
        }).json()
        check("shop name is saved", saved["shop_name"] == "Shah Kirana Store",
              f"got {saved['shop_name']!r}")
        check("UPI ID is saved", saved["upi_id"] == "shahkirana@okhdfcbank",
              f"got {saved['upi_id']!r}")
        check("a real UPI ID clears the placeholder flag",
              saved["upi_is_placeholder"] is False)

        reread = client.get("/api/settings").json()
        check("settings persist across requests",
              reread["shop_name"] == "Shah Kirana Store"
              and reread["upi_id"] == "shahkirana@okhdfcbank")

        partial = client.put("/api/settings", json={"shop_name": "Shah Store"}).json()
        check("a partial update leaves the UPI ID alone",
              partial["upi_id"] == "shahkirana@okhdfcbank",
              f"got {partial['upi_id']!r}")
        client.put("/api/settings", json={"shop_name": "Shah Kirana Store"})

        bad_upi = client.put("/api/settings", json={"upi_id": "not-a-upi-id"})
        check("a malformed UPI ID is rejected", bad_upi.status_code == 422,
              f"got {bad_upi.status_code}")
        check("the rejected UPI ID did not overwrite the good one",
              client.get("/api/settings").json()["upi_id"] == "shahkirana@okhdfcbank")

        # --- 3. the dashboard total is the sum of the cards -------------------
        print("\n3. Dues dashboard")
        add(client, "Ramesh", GAVE_CREDIT, 340, old_date)
        add(client, "Sunita", GAVE_CREDIT, 1250)
        add(client, "Mahesh", GAVE_CREDIT, 500, (today - timedelta(days=5)).isoformat())
        add(client, "Mahesh", GOT_PAYMENT, 100)

        customers = client.get("/api/customers").json()
        names = [c["name"] for c in customers]
        check("three customers owe money", len(customers) == 3, f"got {names}")

        total = round(sum(c["balance"] for c in customers), 2)
        check("total outstanding is the sum of the balances", total == 340 + 1250 + 400,
              f"got {total}")

        check("the oldest debt is listed first", names[0] == "Ramesh", f"got {names}")
        check("Ramesh's debt is 34 days old", customers[0]["days_old"] == 34,
              f"got {customers[0]['days_old']}")
        check("the newest debt is listed last", names[-1] == "Sunita", f"got {names}")

        # --- 4. the reminder message in all three languages ------------------
        print("\n4. Reminder messages")
        ramesh_id = customers[0]["id"]
        for language, marker in (
            ("hinglish", "din se"),
            ("hi", "\u0926\u093f\u0928 \u0938\u0947"),      # Hindi "din se"
            ("gu", "\u0aa6\u0abf\u0ab5\u0ab8\u0aa5\u0ac0"),  # Gujarati "divas thi"
        ):
            body = client.get(
                f"/api/customers/{ramesh_id}/reminder", params={"language": language}
            ).json()
            check(f"{language}: message names the customer", "Ramesh" in body["message"])
            check(f"{language}: message states the exact amount",
                  "\u20b9340" in body["message"], f"got {body['message']!r}")
            check(f"{language}: message names the shop",
                  "Shah Kirana Store" in body["message"])
            check(f"{language}: message carries the UPI ID",
                  "shahkirana@okhdfcbank" in body["message"])
            check(f"{language}: message says how old the debt is",
                  marker in body["message"], f"got {body['message']!r}")
            check(f"{language}: response echoes the language", body["language"] == language)

        print("    Hinglish message:")
        hinglish = client.get(f"/api/customers/{ramesh_id}/reminder").json()
        for line in hinglish["message"].splitlines():
            print(f"      | {line}")

        # --- 5. the UPI link --------------------------------------------------
        print("\n5. UPI link")
        link = hinglish["upi_link"]
        check("the link uses the upi://pay scheme", link.startswith("upi://pay?"),
              f"got {link[:40]!r}")

        params = query_params(link)
        check("pa carries the UPI ID", params.get("pa") == ["shahkirana@okhdfcbank"],
              f"got {params.get('pa')}")
        check("pn carries the shop name", params.get("pn") == ["Shah Kirana Store"],
              f"got {params.get('pn')}")
        check("am carries the exact amount", params.get("am") == ["340"],
              f"got {params.get('am')}")
        check("cu is INR", params.get("cu") == ["INR"], f"got {params.get('cu')}")
        check("the shop name is percent-encoded, not plus-encoded",
              "Shah%20Kirana" in link and "Shah+Kirana" not in link,
              f"got {link!r}")

        # A shop name with an "&" must not be able to inject a parameter.
        client.put("/api/settings", json={"shop_name": "Shah & Sons"})
        tricky = client.get(f"/api/customers/{ramesh_id}/reminder").json()
        tricky_params = query_params(tricky["upi_link"])
        check("an '&' in the shop name cannot inject a parameter",
              tricky_params.get("pn") == ["Shah & Sons"] and "cu" in tricky_params,
              f"got {tricky['upi_link']!r}")
        check("the '&' is encoded as %26", "%26" in tricky["upi_link"],
              f"got {tricky['upi_link']!r}")

        client.put("/api/settings", json={"shop_name": "Shah Kirana Store"})

        # A placeholder UPI ID must still produce a link, but be flagged.
        client.put("/api/settings", json={"upi_id": "demo@upi"})
        placeholder = client.get(f"/api/customers/{ramesh_id}/reminder").json()
        check("the placeholder UPI ID is flagged in the reminder",
              placeholder["upi_is_placeholder"] is True)
        check("the placeholder still produces a valid link",
              placeholder["upi_link"].startswith("upi://pay?"))
        client.put("/api/settings", json={"upi_id": "shahkirana@okhdfcbank"})

        # --- 6. the WhatsApp share link --------------------------------------
        print("\n6. WhatsApp link")
        wa = hinglish["whatsapp_link"]
        check("the WhatsApp link points at wa.me", wa.startswith("https://wa.me/"),
              f"got {wa[:40]!r}")
        encoded = wa.split("text=", 1)[1]
        check("the whole message is percent-encoded in the link",
              unquote(encoded) == hinglish["message"])
        check("no raw space leaks into the URL", " " not in wa)

        with_phone = reminders.build_whatsapp_link("hi", "9876543210")
        check("a 10-digit number gets the 91 country code",
              with_phone.startswith("https://wa.me/919876543210?text="),
              f"got {with_phone[:50]!r}")
        no_phone = reminders.build_whatsapp_link("hi", None)
        check("without a number it opens the contact picker",
              no_phone.startswith("https://wa.me/?text="), f"got {no_phone[:40]!r}")

        # --- 7. a settled customer cannot be chased --------------------------
        print("\n7. Settled customers and errors")
        # Sunita's id is captured while she is still on the dashboard, because
        # once she is settled she disappears from it.
        sunita_id = next(c["id"] for c in customers if c["name"] == "Sunita")
        add(client, "Sunita", GOT_PAYMENT, 1250)
        check("a fully paid customer drops off the dashboard",
              "Sunita" not in [c["name"] for c in client.get("/api/customers").json()])

        settled = client.get(f"/api/customers/{sunita_id}/reminder")
        check("a settled customer is refused a reminder", settled.status_code == 400,
              f"got {settled.status_code} {settled.text[:80]}")
        check("the refusal explains why in plain words",
              "barabar" in settled.json().get("detail", ""),
              f"got {settled.text[:80]!r}")

        missing = client.get("/api/customers/9999/reminder")
        check("an unknown customer is a 404", missing.status_code == 404,
              f"got {missing.status_code}")

        unknown_lang = client.get(
            f"/api/customers/{ramesh_id}/reminder", params={"language": "klingon"}
        ).json()
        check("an unknown language falls back to Hinglish",
              unknown_lang["language"] == "hinglish",
              f"got {unknown_lang['language']!r}")

        # --- 8. the ledger the card opens ------------------------------------
        print("\n8. Ledger behind the card")
        add(client, "Mahesh", GAVE_CREDIT, 60)
        # Look Mahesh up by name: the dashboard order is by age, not by insert.
        mahesh = next(c for c in client.get("/api/customers").json()
                      if c["name"] == "Mahesh")
        detail = client.get(f"/api/customers/{mahesh['id']}").json()
        check("the ledger has every entry", detail["entry_count"] == 3,
              f"got {detail['entry_count']}")
        check("the ledger is newest first",
              detail["entries"][0]["entry_date"] >= detail["entries"][-1]["entry_date"])
        check("every row carries a running balance",
              all(row["balance_after"] is not None for row in detail["entries"]))
        check("the last running balance equals the headline balance",
              detail["entries"][0]["balance_after"] == detail["balance"],
              f"{detail['entries'][0]['balance_after']} vs {detail['balance']}")

        # --- 9. amount formatting ---------------------------------------------
        print("\n9. Amount formatting in messages")
        check("whole rupees lose the decimals",
              reminders.format_amount(340.0) == "340",
              f"got {reminders.format_amount(340.0)!r}")
        check("paise are kept when they exist",
              reminders.format_amount(340.5) == "340.50",
              f"got {reminders.format_amount(340.5)!r}")
        check("large amounts use Indian digit grouping",
              reminders.format_amount(1234567) == "12,34,567",
              f"got {reminders.format_amount(1234567)!r}")
        check("ten thousand groups as 10,000",
              reminders.format_amount(10000) == "10,000",
              f"got {reminders.format_amount(10000)!r}")

    # --- summary -----------------------------------------------------------
    total_checks = len(PASSED) + len(FAILED)
    print("\n" + "-" * 60)
    print(f"{len(PASSED)}/{total_checks} checks passed, {len(FAILED)} failed")
    if FAILED:
        for name in FAILED:
            print(f"  FAILED: {name}")
        return 1
    print("All reminder, settings and dashboard checks passed.")
    return 0


if __name__ == "__main__":
    try:
        exit_code = run()
    finally:
        shutil.rmtree(TMP_DIR, ignore_errors=True)
    sys.exit(exit_code)
