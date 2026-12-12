"""Demo data for KhataBol — eight kirana customers with a realistic history.

Why this exists: the hackathon demo runs on free hosting, where the container
filesystem (and therefore ``data/khatabol.db``) is wiped on every redeploy.
Without this, a judge who opens the deployed link would land on an empty
dashboard and see nothing working. ``main.py`` calls :func:`seed_if_empty` on
startup, so a fresh database always looks like a shop that has been used.

Rules this file keeps:

- It only ever runs when the database is empty, so it can never touch a real
  shopkeeper's books. ``KHATABOL_SEED=0`` switches it off completely.
- It writes through :func:`db.save_entry`, the same function ``/api/entries``
  uses, so a seeded row is indistinguishable from a typed one.
- Every customer and phone number is invented. The numbers are placeholders in
  the 98765 43xxx block and belong to nobody.

Ages run from 1 day to 67 days and amounts from ₹40 to ₹1,500, so the dashboard
shows a believable spread rather than eight identical cards.
"""

from __future__ import annotations

import json
import os
from datetime import date, timedelta

from . import db

# Written into the settings table when seeding happens, so the Settings screen
# can say "demo data" instead of pretending the shopkeeper typed all this.
SEED_FLAG_KEY = db.DEMO_FLAG_KEY

# Set KHATABOL_SEED=0 in the environment to keep a real shop's database clean.
SEED_ENV_VAR = "KHATABOL_SEED"

# Each entry is (days_ago, type, amount, raw_text, items). Oldest first.
# The Gujarati and Devanagari names are there on purpose: the dashboard, the
# ledger and the reminder message all have to render all three scripts.
DEMO_CUSTOMERS: list[dict] = [
    {
        "name": "Ramesh Patel",
        "phone": "9876543211",
        "entries": [
            (34, db.GAVE_CREDIT, 340, "Ramesh ne 340 udhaar liya", []),
            (26, db.GOT_PAYMENT, 100, "Ramesh ne 100 diya", []),
            (
                12,
                db.GAVE_CREDIT,
                120,
                "Ramesh ne 120 ka saman udhaar liya",
                [
                    {"name": "cheeni 1kg", "qty": 1, "rate": 45, "amount": 45},
                    {"name": "chai patti", "qty": 1, "rate": 75, "amount": 75},
                ],
            ),
        ],
    },
    {
        "name": "Sunita Joshi",
        "phone": "9876543212",
        "entries": [
            (61, db.GAVE_CREDIT, 1250, "Sunita ben ne 1250 udhaar liya", []),
            (20, db.GOT_PAYMENT, 500, "Sunita ben ne 500 diya", []),
        ],
    },
    {
        "name": "Mahesh Bhai",
        "phone": "9876543213",
        "entries": [
            (8, db.GAVE_CREDIT, 450, "Mahesh bhai ne 450 udhaar liya", []),
            (2, db.GOT_PAYMENT, 300, "Mahesh bhai ne 300 diya", []),
        ],
    },
    {
        "name": "\u0aab\u0abe\u0aa4\u0abf\u0aae\u0abe \u0aac\u0ac7\u0aa8",  # ફાતિમા બેન
        "phone": "9876543214",
        "entries": [
            (67, db.GAVE_CREDIT, 1500, "\u0aab\u0abe\u0aa4\u0abf\u0aae\u0abe \u0aac\u0ac7\u0aa8\u0ac7 1500 \u0a89\u0aa7\u0abe\u0ab0 \u0ab2\u0ac0\u0aa7\u0abe", []),
            (30, db.GOT_PAYMENT, 400, "\u0aab\u0abe\u0aa4\u0abf\u0aae\u0abe \u0aac\u0ac7\u0aa8\u0ac7 400 \u0a9a\u0ac2\u0a95\u0ab5\u0acd\u0aaf\u0abe", []),
        ],
    },
    {
        "name": "Imran Shaikh",
        "phone": "9876543215",
        "entries": [
            (45, db.GAVE_CREDIT, 890, "Imran ne 890 udhaar liya", []),
            (10, db.GOT_PAYMENT, 150, "Imran ne 150 diya", []),
            (5, db.GAVE_CREDIT, 200, "Imran ne 200 ka tel liya", [
                {"name": "sarson tel 1L", "qty": 1, "rate": 200, "amount": 200},
            ]),
        ],
    },
    {
        "name": "Priya Nair",
        "phone": "9876543216",
        "entries": [
            (1, db.GAVE_CREDIT, 220, "Priya ne 220 udhaar liya", []),
        ],
    },
    {
        "name": "Ganesh Kulkarni",
        "phone": "9876543217",
        "entries": [
            (22, db.GAVE_CREDIT, 640, "Ganesh ne 640 udhaar liya", []),
            (15, db.GAVE_CREDIT, 300, "Ganesh ne 300 ka saman liya", []),
            (3, db.GOT_PAYMENT, 240, "Ganesh ne 240 diya", []),
        ],
    },
    {
        "name": "\u0938\u0941\u0930\u0947\u0936 \u0917\u0941\u092a\u094d\u0924\u093e",  # सुरेश गुप्ता
        "phone": "9876543218",
        "entries": [
            (3, db.GAVE_CREDIT, 95, "\u0938\u0941\u0930\u0947\u0936 \u0928\u0947 95 \u0909\u0927\u093e\u0930 \u0932\u093f\u092f\u093e", []),
            (2, db.GAVE_CREDIT, 60, "\u0938\u0941\u0930\u0947\u0936 \u0928\u0947 60 \u0915\u093e \u0938\u093e\u092e\u093e\u0928 \u0909\u0927\u093e\u0930 \u0932\u093f\u092f\u093e", []),
            (1, db.GOT_PAYMENT, 40, "\u0938\u0941\u0930\u0947\u0936 \u0928\u0947 40 \u0926\u093f\u092f\u093e", []),
        ],
    },
]


def seed_enabled() -> bool:
    """Demo data is on by default; KHATABOL_SEED=0 turns it off."""
    return os.getenv(SEED_ENV_VAR, "1").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }


def is_empty(conn) -> bool:
    """True when neither table has a row — the only state we may seed into."""
    counts = db.table_counts(conn)
    return counts["customers"] == 0 and counts["entries"] == 0


def seed_demo_data(conn, today: date | None = None) -> int:
    """Insert the demo customers and their entries. Returns how many were made.

    Refuses to run on a database that already has rows, so calling it twice is
    harmless. Writes through db.save_entry() so the seeded data goes through
    exactly the same upsert-by-name_key path as a sentence typed in the app.
    """
    if not is_empty(conn):
        return 0

    today = today or date.today()
    for customer in DEMO_CUSTOMERS:
        for days_ago, entry_type, amount, raw_text, items in customer["entries"]:
            db.save_entry(
                conn,
                customer_name=customer["name"],
                entry_type=entry_type,
                amount=amount,
                phone=customer.get("phone"),
                items_json=json.dumps(items, ensure_ascii=False),
                raw_text=raw_text,
                entry_date=today - timedelta(days=days_ago),
            )

    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, '1') "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (SEED_FLAG_KEY,),
    )
    conn.commit()
    return len(DEMO_CUSTOMERS)


def seed_if_empty(db_path=None) -> int:
    """Seed a brand-new database on startup. Returns 0 if there was nothing to do.

    This is what main.py calls from its lifespan hook: free hosting wipes the
    SQLite file on every deploy, and an empty dashboard is a bad first
    impression for a judge who has never seen the app.
    """
    if not seed_enabled():
        return 0

    conn = db.get_connection(db_path)
    try:
        return seed_demo_data(conn)
    finally:
        conn.close()


if __name__ == "__main__":
    # Manual run:  .venv\Scripts\python.exe -m app.seed
    path = db.init_db()
    created = seed_if_empty()
    if created:
        print(f"[KhataBol] demo data banaya: {created} customers in {path}")
    elif not seed_enabled():
        print(f"[KhataBol] {SEED_ENV_VAR}=0 — demo data band hai.")
    else:
        print(f"[KhataBol] {path} mein pehle se data hai — kuch nahi badla.")
