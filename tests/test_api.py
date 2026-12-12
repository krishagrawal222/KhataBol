"""API tests for /api/entries, /api/customers and the ledger.

Run it with:

    .venv\\Scripts\\python.exe tests\\test_api.py

Every run uses a throwaway SQLite file in a temp folder, so the real
data/khatabol.db is never touched. The three things being proved are the ones
that decide whether a shopkeeper can trust the app:

1. Balance is exactly SUM(gave_credit) - SUM(got_payment).
2. "ramesh", "Ramesh " and "Ramesh" are one customer, not three.
3. "How old is this udhaar" is answered by FIFO over the ledger, so a payment
   that clears an old credit stops that credit from counting as old.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

# Windows consoles default to cp1252 and cannot print Devanagari or Gujarati.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Point the app at a scratch database BEFORE app.main is imported.
TMP_DIR = Path(tempfile.mkdtemp(prefix="khatabol-test-"))
os.environ["DATABASE_PATH"] = str(TMP_DIR / "test.db")
# Keep the demo seeder out of the fixture database: these tests assert exact
# customer counts and would otherwise count eight seeded strangers.
os.environ["KHATABOL_SEED"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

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


def add(
    client: TestClient,
    name: str,
    entry_type: str,
    amount: float,
    entry_date: str | None = None,
) -> dict:
    """POST one entry and return the parsed response body."""
    payload: dict = {
        "customer_name": name,
        "type": entry_type,
        "amount": amount,
    }
    if entry_date:
        payload["entry_date"] = entry_date

    response = client.post("/api/entries", json=payload)
    if response.status_code != 201:
        raise AssertionError(
            f"POST /api/entries failed for {name!r}: "
            f"{response.status_code} {response.text}"
        )
    return response.json()


def dues(client: TestClient) -> list[dict]:
    response = client.get("/api/customers")
    assert response.status_code == 200, response.text
    return response.json()


def run() -> int:
    today = date.today()
    old_date = (today - timedelta(days=90)).isoformat()
    mid_date = (today - timedelta(days=30)).isoformat()

    # The context manager runs the app's lifespan, which creates the tables.
    with TestClient(app) as client:
        # --- 1. a credit of 340 for Ramesh shows 340 owed --------------------
        print("\n1. Credit of 340 for Ramesh")
        saved = add(client, "Ramesh", GAVE_CREDIT, 340)
        check("new name creates a customer", saved["customer_created"] is True)
        check("POST reports the balance as 340", saved["balance"] == 340.0,
              f"got {saved['balance']}")

        customers = dues(client)
        check("dashboard has exactly one customer", len(customers) == 1,
              f"got {len(customers)}")
        ramesh = customers[0]
        ramesh_id = ramesh["id"]
        check("Ramesh owes 340", ramesh["balance"] == 340.0,
              f"got {ramesh['balance']}")
        check("name is stored trimmed", ramesh["name"] == "Ramesh",
              f"got {ramesh['name']!r}")
        check("a brand new debt is 0 days old", ramesh["days_old"] == 0,
              f"got {ramesh['days_old']}")
        check("entry_count is 1", ramesh["entry_count"] == 1,
              f"got {ramesh['entry_count']}")

        # --- 2. a payment of 100 afterwards makes it 240 ---------------------
        print("\n2. Payment of 100 afterwards")
        saved = add(client, "Ramesh", GOT_PAYMENT, 100)
        check("the existing customer is reused",
              saved["customer_created"] is False)
        check("POST reports the balance as 240", saved["balance"] == 240.0,
              f"got {saved['balance']}")

        customers = dues(client)
        check("dashboard shows 240 owed", customers[0]["balance"] == 240.0,
              f"got {customers[0]['balance']}")
        check("240 == SUM(gave_credit) - SUM(got_payment)",
              customers[0]["balance"] == 340 - 100)

        # --- 3. case and spaces are one customer -----------------------------
        print("\n3. Name matching ignores case and spaces")
        add(client, "ramesh", GAVE_CREDIT, 60)
        add(client, "  Ramesh  ", GOT_PAYMENT, 10)

        customers = dues(client)
        check("ramesh / 'Ramesh ' stay one customer", len(customers) == 1,
              f"got {len(customers)}: {[c['name'] for c in customers]}")
        check("the customer id never changed", customers[0]["id"] == ramesh_id,
              f"got {customers[0]['id']}")
        check("balance is 240 + 60 - 10 = 290", customers[0]["balance"] == 290.0,
              f"got {customers[0]['balance']}")
        check("four entries are attached to that one customer",
              customers[0]["entry_count"] == 4,
              f"got {customers[0]['entry_count']}")

        # --- 4. ledger with a running balance --------------------------------
        print("\n4. Ledger for one customer")
        response = client.get(f"/api/customers/{ramesh_id}")
        check("ledger endpoint returns 200", response.status_code == 200,
              f"got {response.status_code}")
        detail = response.json()
        check("ledger has all four entries", len(detail["entries"]) == 4,
              f"got {len(detail['entries'])}")
        check("ledger balance matches the dashboard", detail["balance"] == 290.0,
              f"got {detail['balance']}")

        newest = detail["entries"][0]
        check("newest entry is first",
              newest["type"] == GOT_PAYMENT and newest["amount"] == 10.0,
              f"got {newest['type']} {newest['amount']}")
        check("balance_after on the newest row is 290",
              newest["balance_after"] == 290.0, f"got {newest['balance_after']}")

        running = [entry["balance_after"] for entry in detail["entries"]]
        check("running balance reads 290, 300, 240, 340",
              running == [290.0, 300.0, 240.0, 340.0], f"got {running}")
        check("the oldest row shows the first balance of 340",
              detail["entries"][-1]["balance_after"] == 340.0)

        # --- 5. FIFO decides how old the unpaid debt is ----------------------
        print("\n5. FIFO: a payment clears the OLDEST credit first")
        add(client, "Suresh", GAVE_CREDIT, 100, entry_date=old_date)
        add(client, "Suresh", GAVE_CREDIT, 200, entry_date=mid_date)
        add(client, "Suresh", GOT_PAYMENT, 100, entry_date=today.isoformat())

        by_name = {c["name"]: c for c in dues(client)}
        suresh = by_name.get("Suresh")
        check("Suresh is on the dashboard", suresh is not None)
        if suresh:
            check("Suresh owes 200", suresh["balance"] == 200.0,
                  f"got {suresh['balance']}")
            check("the 90-day credit is paid off, so the debt is 30 days old",
                  suresh["days_old"] == 30, f"got {suresh['days_old']}")
            check("oldest unpaid credit is the 30-day one",
                  suresh["oldest_credit_date"] == mid_date,
                  f"got {suresh['oldest_credit_date']}")

        # --- 6. a fully paid customer leaves the dues list -------------------
        print("\n6. Fully paid customer")
        add(client, "Mohan", GAVE_CREDIT, 500, entry_date=old_date)
        paid = add(client, "Mohan", GOT_PAYMENT, 500, entry_date=today.isoformat())
        check("Mohan's balance is 0", paid["balance"] == 0.0,
              f"got {paid['balance']}")
        check("Mohan drops off the dues list",
              "Mohan" not in [c["name"] for c in dues(client)],
              f"got {[c['name'] for c in dues(client)]}")
        mohan_detail = client.get(f"/api/customers/{paid['customer_id']}").json()
        check("but his ledger is still readable", mohan_detail["balance"] == 0.0
              and len(mohan_detail["entries"]) == 2)

        # --- 7. dashboard ordering ------------------------------------------
        print("\n7. Dashboard ordering")
        order = [(c["name"], c["days_old"]) for c in dues(client)]
        check("oldest debt is listed first", order[0][0] == "Suresh",
              f"got {order}")
        check("days_old descends down the list",
              all(order[i][1] >= order[i + 1][1] for i in range(len(order) - 1)),
              f"got {order}")

        # --- 8. bad input is rejected, not saved ----------------------------
        print("\n8. Validation")
        check("unknown customer returns 404",
              client.get("/api/customers/999999").status_code == 404)

        zero = client.post("/api/entries",
                           json={"customer_name": "X", "type": GAVE_CREDIT,
                                 "amount": 0})
        check("amount 0 is rejected", zero.status_code == 422,
              f"got {zero.status_code}")

        negative = client.post("/api/entries",
                               json={"customer_name": "X", "type": GAVE_CREDIT,
                                     "amount": -50})
        check("a negative amount is rejected", negative.status_code == 422,
              f"got {negative.status_code}")

        bad_type = client.post("/api/entries",
                               json={"customer_name": "X", "type": "paid",
                                     "amount": 10})
        check("an unknown type is rejected", bad_type.status_code == 422,
              f"got {bad_type.status_code}")

        blank = client.post("/api/entries",
                            json={"customer_name": "   ", "type": GAVE_CREDIT,
                                  "amount": 10})
        check("a blank name is rejected", blank.status_code == 422,
              f"got {blank.status_code}")

        check("none of the rejected writes created a customer",
              "X" not in [c["name"] for c in dues(client)])

    # --- summary -----------------------------------------------------------
    total = len(PASSED) + len(FAILED)
    print("\n" + "-" * 60)
    print(f"{len(PASSED)}/{total} checks passed, {len(FAILED)} failed")
    if FAILED:
        for name in FAILED:
            print(f"  FAILED: {name}")
        return 1
    print("All API checks passed.")
    return 0


if __name__ == "__main__":
    try:
        exit_code = run()
    finally:
        shutil.rmtree(TMP_DIR, ignore_errors=True)
    sys.exit(exit_code)
