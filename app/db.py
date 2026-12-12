"""SQLite storage for KhataBol — schema, connections and queries.

Two tables only. There is deliberately NO ``balance`` column on ``customers``:
a stored balance goes wrong the first time an entry is edited or deleted, so
balances are always computed from ``entries`` on read.

Money note: ``amount`` is stored as REAL and rounded to 2 decimals on write and
on aggregate. That is precise enough for whole-rupee kirana amounts and keeps
the schema readable; if this ever needs paise-exact accounting, switch the
column to INTEGER paise and convert at the API boundary.
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import date
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = BASE_DIR / "data" / "khatabol.db"

# The two entry types, always from the SHOPKEEPER's point of view.
GAVE_CREDIT = "gave_credit"  # "Ramesh ne 340 udhaar liya" -> balance goes UP
GOT_PAYMENT = "got_payment"  # "Ramesh ne 500 diya"       -> balance goes DOWN
ENTRY_TYPES = (GAVE_CREDIT, GOT_PAYMENT)

# Shop settings. The UPI ID default is deliberately an obvious placeholder, so a
# demo can never send a customer's money to a stranger's account.
DEFAULT_SHOP_NAME = "Meri Dukaan"
DEFAULT_UPI_ID = "demo@upi"

# Set to "1" by app/seed.py when the demo customers are created, so the Settings
# screen can label them honestly instead of implying the shopkeeper typed them.
DEMO_FLAG_KEY = "demo_seeded"

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL,
    name_key    TEXT    NOT NULL UNIQUE,
    phone       TEXT,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS entries (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    type        TEXT    NOT NULL CHECK (type IN ('gave_credit', 'got_payment')),
    amount      REAL    NOT NULL CHECK (amount > 0),
    items_json  TEXT    NOT NULL DEFAULT '[]',
    raw_text    TEXT    NOT NULL DEFAULT '',
    entry_date  TEXT    NOT NULL,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_entries_customer ON entries(customer_id);
CREATE INDEX IF NOT EXISTS idx_entries_date     ON entries(entry_date);

-- Shop name and UPI ID. A key/value table rather than one row with columns:
-- adding a third setting later needs no migration at all.
CREATE TABLE IF NOT EXISTS settings (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL DEFAULT ''
);
"""


# ---------------------------------------------------------------------------
# Connection handling
# ---------------------------------------------------------------------------
def resolve_db_path(db_path: str | Path | None = None) -> Path:
    """Work out which SQLite file to use (arg > DATABASE_PATH env > default)."""
    if db_path is None:
        db_path = os.getenv("DATABASE_PATH") or DEFAULT_DB_PATH
    path = Path(db_path)
    if not path.is_absolute():
        path = BASE_DIR / path
    return path


def get_connection(db_path: str | Path | None = None) -> sqlite3.Connection:
    """Open a connection with row access by name and foreign keys enforced."""
    path = resolve_db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _env_default(name: str, fallback: str) -> str:
    """A setting's starting value: the environment if set, else the constant.

    Read at call time rather than import time, because main.py loads .env after
    the module imports. SHOP_NAME / SHOP_UPI_ID are only the *initial* values —
    once the shopkeeper saves settings in the app, the saved ones win.
    """
    return (os.getenv(name) or "").strip() or fallback


def init_db(db_path: str | Path | None = None) -> Path:
    """Create the tables and indexes if they do not exist yet. Safe to re-run."""
    conn = get_connection(db_path)
    try:
        conn.executescript(SCHEMA)
        # Seed the starting values once. INSERT OR IGNORE leaves a saved value
        # alone, so re-running init_db never overwrites the shopkeeper's own
        # settings; SHOP_NAME / SHOP_UPI_ID from .env apply on first run only.
        conn.executemany(
            "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
            [
                ("shop_name", _env_default("SHOP_NAME", DEFAULT_SHOP_NAME)),
                ("upi_id", _env_default("SHOP_UPI_ID", DEFAULT_UPI_ID)),
            ],
        )
        conn.commit()
    finally:
        conn.close()
    return resolve_db_path(db_path)


def table_counts(conn: sqlite3.Connection) -> dict[str, int]:
    """Row counts for the health check."""
    return {
        "customers": conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0],
        "entries": conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0],
    }


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def name_key(name: str) -> str:
    """Normalise a customer name so "Ramesh", " ramesh " and "RAMESH" match."""
    return " ".join(name.split()).strip().lower()


def _as_iso(value: date | str | None) -> str:
    if value is None:
        return date.today().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)[:10]


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _load_items(raw: str | None) -> list[dict]:
    """items_json back into a list; a corrupt value degrades to [] ."""
    try:
        value = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def row_to_entry(row: sqlite3.Row) -> dict:
    """Turn an ``entries`` row into the JSON shape of ``EntryOut``."""
    return {
        "id": row["id"],
        "customer_id": row["customer_id"],
        "type": row["type"],
        "amount": round(float(row["amount"]), 2),
        "items": _load_items(row["items_json"]),
        "raw_text": row["raw_text"] or "",
        "entry_date": _parse_date(row["entry_date"]) or date.today(),
        "created_at": row["created_at"] or "",
    }


# ---------------------------------------------------------------------------
# Customers
# ---------------------------------------------------------------------------
def find_customer_by_key(conn: sqlite3.Connection, key: str) -> sqlite3.Row | None:
    """Look a customer up by their normalised name."""
    return conn.execute(
        "SELECT * FROM customers WHERE name_key = ?", (name_key(key),)
    ).fetchone()


def insert_customer(
    conn: sqlite3.Connection, name: str, phone: str | None = None
) -> int:
    """Insert a new customer and return their id."""
    cur = conn.execute(
        "INSERT INTO customers (name, name_key, phone) VALUES (?, ?, ?)",
        (" ".join(name.split()), name_key(name), phone),
    )
    conn.commit()
    return int(cur.lastrowid)


# ---------------------------------------------------------------------------
# Entries
# ---------------------------------------------------------------------------
def insert_entry(
    conn: sqlite3.Connection,
    customer_id: int,
    entry_type: str,
    amount: float,
    items_json: str = "[]",
    raw_text: str = "",
    entry_date: date | str | None = None,
) -> int:
    """Insert one credit/payment entry and return its id."""
    if entry_type not in ENTRY_TYPES:
        raise ValueError(f"entry_type must be one of {ENTRY_TYPES}, got {entry_type!r}")
    if amount is None or float(amount) <= 0:
        raise ValueError("amount must be greater than zero")

    cur = conn.execute(
        """INSERT INTO entries (customer_id, type, amount, items_json, raw_text, entry_date)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (
            customer_id,
            entry_type,
            round(float(amount), 2),
            items_json,
            raw_text,
            _as_iso(entry_date),
        ),
    )
    conn.commit()
    return int(cur.lastrowid)


def save_entry(
    conn: sqlite3.Connection,
    *,
    customer_name: str,
    entry_type: str,
    amount: float,
    phone: str | None = None,
    items_json: str = "[]",
    raw_text: str = "",
    entry_date: date | str | None = None,
) -> dict:
    """Upsert the customer by name_key, then insert the entry — one transaction.

    Lookup and insert share a single commit, so a failure can never leave a
    customer row behind with no entry attached to it. ``name_key`` is what makes
    "ramesh", "Ramesh " and "RAMESH" one shopkeeper's customer instead of three.
    """
    if entry_type not in ENTRY_TYPES:
        raise ValueError(f"entry_type must be one of {ENTRY_TYPES}, got {entry_type!r}")
    if amount is None or float(amount) <= 0:
        raise ValueError("amount must be greater than zero")

    key = name_key(customer_name)
    clean_name = " ".join(customer_name.split())
    created = False

    row = conn.execute("SELECT * FROM customers WHERE name_key = ?", (key,)).fetchone()
    if row is None:
        cur = conn.execute(
            "INSERT INTO customers (name, name_key, phone) VALUES (?, ?, ?)",
            (clean_name, key, phone),
        )
        customer_id = int(cur.lastrowid)
        created = True
    else:
        customer_id = int(row["id"])
        if phone and phone != row["phone"]:
            conn.execute(
                "UPDATE customers SET phone = ? WHERE id = ?", (phone, customer_id)
            )

    cur = conn.execute(
        """INSERT INTO entries (customer_id, type, amount, items_json, raw_text, entry_date)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (
            customer_id,
            entry_type,
            round(float(amount), 2),
            items_json,
            raw_text,
            _as_iso(entry_date),
        ),
    )
    entry_id = int(cur.lastrowid)
    conn.commit()

    return {
        "entry_id": entry_id,
        "customer_id": customer_id,
        "customer_created": created,
    }


def get_entries_for_customer(
    conn: sqlite3.Connection, customer_id: int
) -> list[sqlite3.Row]:
    """Full ledger for one customer, newest first."""
    return conn.execute(
        """SELECT * FROM entries
           WHERE customer_id = ?
           ORDER BY entry_date DESC, id DESC""",
        (customer_id,),
    ).fetchall()


# ---------------------------------------------------------------------------
# Balances
# ---------------------------------------------------------------------------
# The one definition of a balance: credit adds to what the customer owes, a
# payment subtracts from it. Nothing else in the codebase may compute this.
BALANCE_EXPR = (
    "SUM(CASE WHEN e.type = 'gave_credit' THEN e.amount ELSE -e.amount END)"
)

# Money is stored as REAL, so compare with a tolerance, never against exact 0.
EPSILON = 0.005

CUSTOMER_BALANCE_SQL = f"""
SELECT c.id,
       c.name,
       c.phone,
       {BALANCE_EXPR}                                   AS balance,
       MIN(CASE WHEN e.type = 'gave_credit'
                THEN e.entry_date END)                  AS oldest_credit_date,
       MAX(e.entry_date)                                AS last_entry_date,
       COUNT(e.id)                                      AS entry_count
FROM customers c
JOIN entries e ON e.customer_id = c.id
GROUP BY c.id
HAVING balance > 0.005
ORDER BY oldest_credit_date ASC, balance DESC
"""


def sum_balance(conn: sqlite3.Connection, customer_id: int) -> float:
    """SUM(gave_credit) - SUM(got_payment) for one customer."""
    row = conn.execute(
        f"""SELECT COALESCE({BALANCE_EXPR}, 0) AS balance
            FROM entries e WHERE e.customer_id = ?""",
        (customer_id,),
    ).fetchone()
    return round(float(row["balance"] or 0.0), 2)


# ---------------------------------------------------------------------------
# FIFO allocation — which credit is still unpaid?
# ---------------------------------------------------------------------------
def allocate_fifo(entries: list) -> tuple[float, object | None]:
    """Apply payments to the OLDEST credits first; report what is left.

    ``entries`` must be oldest-first. Returns ``(balance, oldest_unpaid_date)``,
    the date being that of the earliest credit not yet fully covered — the
    honest answer to "how old is this udhaar".

    Example: credit 100 on 1 Jan, credit 200 on 1 Feb, payment 100 on 1 Mar.
    FIFO says the payment cleared January's credit, so the money still owed is
    200 and it is one month old, not two. A naive MIN(credit_date) would call
    the whole debt two months old and chase the customer too early.
    """
    open_credits: list[list] = []  # [entry_date, amount still unpaid]
    total_credit = 0.0
    total_paid = 0.0

    for row in entries:
        amount = float(row["amount"] or 0.0)
        if row["type"] == GAVE_CREDIT:
            open_credits.append([row["entry_date"], amount])
            total_credit += amount
            continue

        total_paid += amount
        remaining = amount
        while remaining > EPSILON and open_credits:
            head = open_credits[0]
            taken = min(head[1], remaining)
            head[1] -= taken
            remaining -= taken
            if head[1] <= EPSILON:
                open_credits.pop(0)

    balance = round(total_credit - total_paid, 2)
    oldest = open_credits[0][0] if open_credits and balance > EPSILON else None
    return balance, oldest


def _entries_by_customer(
    conn: sqlite3.Connection, customer_ids: list[int]
) -> dict[int, list[sqlite3.Row]]:
    """Every entry for the given customers, oldest-first, in a single query."""
    if not customer_ids:
        return {}
    placeholders = ",".join("?" * len(customer_ids))
    rows = conn.execute(
        f"""SELECT * FROM entries
            WHERE customer_id IN ({placeholders})
            ORDER BY customer_id, entry_date ASC, id ASC""",
        customer_ids,
    ).fetchall()

    grouped: dict[int, list[sqlite3.Row]] = {}
    for row in rows:
        grouped.setdefault(row["customer_id"], []).append(row)
    return grouped


def get_customers_with_balances(conn: sqlite3.Connection) -> list[dict]:
    """Everyone who still owes money, oldest debt first.

    ``balance`` is SUM(gave_credit) - SUM(got_payment). ``oldest_credit_date``
    and ``days_old`` come from FIFO allocation, so they describe the debt that
    is actually still outstanding rather than the customer's first ever credit.
    """
    rows = conn.execute(CUSTOMER_BALANCE_SQL).fetchall()
    if not rows:
        return []

    grouped = _entries_by_customer(conn, [row["id"] for row in rows])
    today = date.today()
    result: list[dict] = []

    for row in rows:
        _, oldest_raw = allocate_fifo(grouped.get(row["id"], []))
        oldest = _parse_date(oldest_raw) or _parse_date(row["oldest_credit_date"])
        last = _parse_date(row["last_entry_date"])
        result.append(
            {
                "id": row["id"],
                "name": row["name"],
                "phone": row["phone"],
                "balance": round(row["balance"] or 0.0, 2),
                "oldest_credit_date": oldest,
                "days_old": max(0, (today - oldest).days) if oldest else 0,
                "last_entry_date": last,
                "entry_count": row["entry_count"],
            }
        )

    # Oldest debt first: the shopkeeper's mental queue of who to chase.
    result.sort(key=lambda c: (-c["days_old"], -c["balance"], c["name"].lower()))
    return result


# ---------------------------------------------------------------------------
# One customer's ledger
# ---------------------------------------------------------------------------
def get_customer(conn: sqlite3.Connection, customer_id: int) -> sqlite3.Row | None:
    """Look a customer up by id."""
    return conn.execute(
        "SELECT * FROM customers WHERE id = ?", (customer_id,)
    ).fetchone()


def get_ledger(conn: sqlite3.Connection, customer_id: int) -> list[dict]:
    """Every entry for one customer, newest first, each with its balance after.

    The running balance is accumulated oldest-first — the only order in which
    it means anything — and the finished list is reversed for display.
    """
    rows = conn.execute(
        """SELECT * FROM entries
           WHERE customer_id = ?
           ORDER BY entry_date ASC, id ASC""",
        (customer_id,),
    ).fetchall()

    running = 0.0
    ledger: list[dict] = []
    for row in rows:
        delta = float(row["amount"])
        running += delta if row["type"] == GAVE_CREDIT else -delta
        entry = row_to_entry(row)
        entry["balance_after"] = round(running, 2)
        ledger.append(entry)

    ledger.reverse()
    return ledger


def get_settings(conn: sqlite3.Connection) -> dict:
    """Shop name and UPI ID, falling back to the placeholder defaults.

    ``upi_is_placeholder`` lets the UI warn the shopkeeper before they send a
    reminder asking a real customer to pay a fake address.
    """
    stored = {
        row["key"]: row["value"]
        for row in conn.execute("SELECT key, value FROM settings").fetchall()
    }
    shop_name = (stored.get("shop_name") or "").strip() or _env_default(
        "SHOP_NAME", DEFAULT_SHOP_NAME
    )
    upi_id = (stored.get("upi_id") or "").strip() or _env_default(
        "SHOP_UPI_ID", DEFAULT_UPI_ID
    )
    return {
        "shop_name": shop_name,
        "upi_id": upi_id,
        "upi_is_placeholder": upi_id.lower() == DEFAULT_UPI_ID,
        "demo_data": stored.get(DEMO_FLAG_KEY) == "1",
    }


def save_settings(
    conn: sqlite3.Connection,
    *,
    shop_name: str | None = None,
    upi_id: str | None = None,
) -> dict:
    """Upsert whichever settings were supplied, then return them all.

    An empty value resets that setting to its default rather than storing "".
    """
    updates: dict[str, str] = {}
    if shop_name is not None:
        updates["shop_name"] = " ".join(shop_name.split()) or DEFAULT_SHOP_NAME
    if upi_id is not None:
        updates["upi_id"] = upi_id.strip() or DEFAULT_UPI_ID

    for key, value in updates.items():
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
    if updates:
        conn.commit()
    return get_settings(conn)


def get_customer_detail(conn: sqlite3.Connection, customer_id: int) -> dict | None:
    """Summary plus full ledger for one customer, or None if they do not exist."""
    row = get_customer(conn, customer_id)
    if row is None:
        return None

    ledger = get_ledger(conn, customer_id)  # newest first
    _, oldest_raw = allocate_fifo(list(reversed(ledger)))
    oldest = _parse_date(oldest_raw)
    last = ledger[0]["entry_date"] if ledger else None
    today = date.today()

    return {
        "id": row["id"],
        "name": row["name"],
        "phone": row["phone"],
        "balance": sum_balance(conn, customer_id),
        "oldest_credit_date": oldest,
        "days_old": max(0, (today - oldest).days) if oldest else 0,
        "last_entry_date": last,
        "entry_count": len(ledger),
        "entries": ledger,
    }
