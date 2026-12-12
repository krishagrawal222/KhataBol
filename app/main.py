"""KhataBol — FastAPI entry point.

One process serves both the JSON API and the static frontend, so there is no
CORS setup and deployment is a single command:

    py -m uvicorn app.main:app --reload --port 8000
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import db, llm
from .schemas import (
    CustomerDetail,
    CustomerSummary,
    EntryCreate,
    EntryCreated,
    ParseRequest,
    ParsedEntry,
)

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"

# .env sits next to this app/ folder and is never committed.
load_dotenv(BASE_DIR / ".env")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Create the SQLite tables on startup (safe to re-run)."""
    db_path = db.init_db()
    print(f"[KhataBol] database ready at {db_path}")
    yield


app = FastAPI(
    title="KhataBol",
    description="Udhaar bookkeeping for small Indian shopkeepers.",
    version="0.1.0",
    lifespan=lifespan,
)


@app.get("/api/health", tags=["meta"])
def health() -> dict:
    """Prove the app and the database are both alive."""
    conn = db.get_connection()
    try:
        counts = db.table_counts(conn)
    finally:
        conn.close()

    return {
        "status": "ok",
        "database": str(db.resolve_db_path()),
        **counts,
    }


@app.post("/api/parse", response_model=ParsedEntry, tags=["parse"])
def parse_sentence(payload: ParseRequest) -> ParsedEntry:
    """Turn one spoken or typed sentence into structured fields.

    This endpoint NEVER writes to the database. It returns what it thinks the
    sentence means so the confirm screen can show it for approval; saving is a
    separate call to /api/entries. It also never raises: a Gemini failure, a
    timeout or a bad API key all degrade to the regex parser.
    """
    return llm.parse_text(payload.text, payload.language)


@app.post("/api/entries", response_model=EntryCreated, status_code=201, tags=["entries"])
def create_entry(payload: EntryCreate) -> EntryCreated:
    """Save one confirmed entry, creating the customer if they are new.

    The only endpoint that writes. The confirm screen posts here after the
    shopkeeper has approved (and possibly corrected) the parsed values, so the
    customer is upserted by name_key and two spellings stay one account.
    """
    conn = db.get_connection()
    try:
        saved = db.save_entry(
            conn,
            customer_name=payload.customer_name,
            entry_type=payload.type.value,
            amount=payload.amount,
            phone=payload.phone,
            items_json=json.dumps(
                [item.model_dump() for item in payload.items], ensure_ascii=False
            ),
            raw_text=payload.raw_text,
            entry_date=payload.entry_date,
        )
        entry_row = conn.execute(
            "SELECT * FROM entries WHERE id = ?", (saved["entry_id"],)
        ).fetchone()
        customer_row = db.get_customer(conn, saved["customer_id"])
        balance = db.sum_balance(conn, saved["customer_id"])
    finally:
        conn.close()

    return EntryCreated(
        entry=db.row_to_entry(entry_row),
        customer_id=saved["customer_id"],
        customer_name=customer_row["name"],
        customer_created=saved["customer_created"],
        balance=balance,
    )


@app.get("/api/customers", response_model=list[CustomerSummary], tags=["dues"])
def list_customers() -> list[dict]:
    """Everyone who still owes money, oldest debt first.

    ``balance`` is always SUM(gave_credit) - SUM(got_payment); ``days_old`` is
    measured from the oldest credit that is still unpaid (FIFO).
    """
    conn = db.get_connection()
    try:
        return db.get_customers_with_balances(conn)
    finally:
        conn.close()


@app.get("/api/customers/{customer_id}", response_model=CustomerDetail, tags=["dues"])
def customer_detail(customer_id: int) -> dict:
    """One customer's summary plus their full ledger, newest entry first."""
    conn = db.get_connection()
    try:
        detail = db.get_customer_detail(conn, customer_id)
    finally:
        conn.close()

    if detail is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    return detail


@app.get("/", include_in_schema=False)
def index():
    """Serve the frontend once it exists; before then, say so plainly."""
    index_file = STATIC_DIR / "index.html"
    if index_file.is_file():
        return FileResponse(index_file)
    return {
        "app": "KhataBol",
        "status": "backend only — the frontend arrives in step 9",
        "docs": "/docs",
        "health": "/api/health",
    }


# Mount the frontend last so it never shadows the API routes above.
# Guarded because static/ does not exist until step 9.
if STATIC_DIR.is_dir():
    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
