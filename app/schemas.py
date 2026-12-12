"""Pydantic models — the exact JSON shapes the frontend and the LLM agree on.

Freeze this contract before writing the parser prompt (step 4). Everything the
LLM returns is validated against ``ParsedEntry`` before it reaches the confirm
screen, so a hallucinated type or a missing amount becomes a visible
clarification instead of a wrong balance.
"""

from __future__ import annotations

from datetime import date
from enum import Enum

from pydantic import BaseModel, Field, field_validator


class EntryType(str, Enum):
    """From the shopkeeper's point of view."""

    gave_credit = "gave_credit"  # customer took udhaar -> they owe more
    got_payment = "got_payment"  # customer paid       -> they owe less


class LineItem(BaseModel):
    """One line of a bill, when the sentence names goods instead of a total."""

    name: str = ""
    qty: float | None = None
    rate: float | None = None
    amount: float | None = None


# ---------------------------------------------------------------------------
# /api/parse
# ---------------------------------------------------------------------------
class ParseRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=500)
    language: str = Field(default="auto", description="auto | gu | hi | hinglish")


class ParsedEntry(BaseModel):
    """What the LLM (or the regex fallback) extracted. Never saved directly."""

    customer_name: str = ""
    items: list[LineItem] = Field(default_factory=list)
    amount: float | None = None
    type: EntryType | None = None
    entry_date: date = Field(default_factory=date.today)
    language: str = "hinglish"
    confidence: float = 0.0
    needs_clarification: bool = False
    source: str = Field(default="llm", description="llm | fallback")

    @field_validator("amount")
    @classmethod
    def _round_amount(cls, value: float | None) -> float | None:
        return None if value is None else round(float(value), 2)

    @field_validator("confidence")
    @classmethod
    def _clamp_confidence(cls, value: float) -> float:
        return min(1.0, max(0.0, float(value)))

    @field_validator("customer_name")
    @classmethod
    def _tidy_name(cls, value: str) -> str:
        return " ".join(value.split())


# ---------------------------------------------------------------------------
# /api/entries
# ---------------------------------------------------------------------------
class EntryCreate(BaseModel):
    """The user-confirmed values from the confirm screen."""

    customer_name: str = Field(..., min_length=1, max_length=80)
    phone: str | None = Field(default=None, max_length=20)
    type: EntryType
    amount: float = Field(..., gt=0)
    items: list[LineItem] = Field(default_factory=list)
    raw_text: str = Field(default="", max_length=500)
    entry_date: date | None = None
    language: str = "hinglish"

    @field_validator("customer_name")
    @classmethod
    def _tidy_name(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("customer_name cannot be blank")
        return cleaned

    @field_validator("amount")
    @classmethod
    def _round_amount(cls, value: float) -> float:
        return round(float(value), 2)


class EntryOut(BaseModel):
    id: int
    customer_id: int
    type: EntryType
    amount: float
    items: list[LineItem] = Field(default_factory=list)
    raw_text: str = ""
    entry_date: date
    created_at: str
    # Filled in for the ledger (GET /api/customers/{id}); null elsewhere.
    balance_after: float | None = None


class EntryCreated(BaseModel):
    """What /api/entries returns: the saved row plus the customer's new balance."""

    entry: EntryOut
    customer_id: int
    customer_name: str
    customer_created: bool = False
    balance: float


# ---------------------------------------------------------------------------
# /api/customers
# ---------------------------------------------------------------------------

class CustomerSummary(BaseModel):
    id: int
    name: str
    phone: str | None = None
    balance: float
    oldest_credit_date: date | None = None
    days_old: int = 0
    last_entry_date: date | None = None
    entry_count: int = 0


class CustomerDetail(CustomerSummary):
    entries: list[EntryOut] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# /api/customers/{id}/reminder
# ---------------------------------------------------------------------------
class ReminderOut(BaseModel):
    customer_id: int
    message: str
    upi_link: str
    whatsapp_link: str | None = None
