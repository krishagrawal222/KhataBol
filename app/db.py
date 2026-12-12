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


def init_db(db_path: str | Path | None = None) -> Path:
    """Create the tables and indexes if they do not exist yet. Safe to re-run."""
    conn = get_connection(db_path)
    try:
        conn.executescript(SCHEMA)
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
# Dashboard
# ---------------------------------------------------------------------------
# Credit adds to what the customer owes, a payment subtracts from it.
BALANCE_EXPR = (
    "SUM(CASE WHEN e.type = 'gave_credit' THEN e.amount ELSE -e.amount END)"
)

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


def get_customers_with_balances(conn: sqlite3.Connection) -> list[dict]:
    """Everyone who still owes money, oldest debt first.

    ``days_old`` is measured from the oldest credit entry — a first-cut answer
    to "how old is this udhaar". Step 7 replaces it with FIFO allocation over
    the ledger if there is time.
    """
    rows = conn.execute(CUSTOMER_BALANCE_SQL).fetchall()
    today = date.today()
    result: list[dict] = []

    for row in rows:
        oldest = _parse_date(row["oldest_credit_date"])
        last = _parse_date(row["last_entry_date"])
        result.append(
            {
                "id": row["id"],
                "name": row["name"],
                "phone": row["phone"],
                "balance": round(row["balance"] or 0.0, 2),
                "oldest_credit_date": oldest,
                "days_old": (today - oldest).days if oldest else 0,
                "last_entry_date": last,
                "entry_count": row["entry_count"],
            }
        )

    return result
