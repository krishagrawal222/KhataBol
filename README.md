# KhataBol

Udhaar (credit) bookkeeping for small Indian shopkeepers — record a sale by
speaking or typing in Gujarati, Hindi or Hinglish.

Built for **Rack It Up 2026**.

## Stack

- **FastAPI** (Python) — one process serves both the JSON API and the frontend
- **SQLite** — a single file, no database server to install
- **Plain HTML/CSS/JS** — no React, no npm, no build step

## Run it on Windows

```cmd
py -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env
.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```
Then open <http://127.0.0.1:8000> (frontend) or <http://127.0.0.1:8000/docs> (API docs).

### The Gemini API key

`app/llm.py` calls Gemini through the official `google-genai` SDK, so you need a
free key:

1. Open <https://aistudio.google.com/apikey> and sign in with a Google account.
2. Click **Create API key** and copy it.
3. Put it in your local `.env` (never in `.env.example`, never in code):

   ```cmd
   copy .env.example .env
   notepad .env
   ```

   Set `GEMINI_API_KEY=your-key-here` and save.

`.env` is gitignored, so the key never reaches GitHub. If the key is missing,
wrong, or Google is slow, the app does **not** break — `app/llm.py` falls back to
a regex parser that still extracts the name, amount and credit-vs-payment.

Default model is `gemini-3.5-flash-lite` (fastest and cheapest on the free
tier). Override it with `GEMINI_MODEL` in `.env`.

### Notes for Windows

- Always call the venv interpreter directly (`.venv\Scripts\python.exe -m ...`).
  This sidesteps the PowerShell execution-policy problem that blocks
  `.venv\Scripts\activate`, and it can never hit the wrong Python.
- To test from a phone on the same Wi-Fi:
  ```cmd
  .venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
  ```
  Find your PC's IPv4 with `ipconfig`, then open `http://<that-ip>:8000` on the
  phone and allow Python through Windows Firewall when the popup appears.

## Project layout

```
app/
  main.py      FastAPI app, routes, static mount
  db.py        SQLite schema, connections, queries
  schemas.py   Pydantic models (the JSON contract)
  llm.py       Gemini parser + deterministic regex fallback + sign guard
  reminders.py Reminder templates (Hinglish/Hindi/Gujarati) + UPI & wa.me links
tests/
  test_parser.py     20 sentences across Hinglish, Hindi and Gujarati
  test_api.py        balance, name matching, FIFO ageing, validation
  test_reminders.py  dashboard, reminder templates, UPI encoding, settings
data/          khatabol.db lives here (gitignored)
static/        index.html, styles.css, app.js — no build step
```


## Data model

Two tables, plus a settings table. No stored balance — it is always computed from `entries`.

- `customers(id, name, name_key, phone, created_at)`
- `entries(id, customer_id, type, amount, items_json, raw_text, entry_date, created_at)`
- `settings(key, value)` — `shop_name` and `upi_id`, with `demo@upi` as the
  clearly-marked placeholder default

`type` is always from the **shopkeeper's** point of view:

| Sentence | `type` | Balance |
|---|---|---|
| "Ramesh ne 340 udhaar liya" | `gave_credit` | **+340** (he owes more) |
| "Ramesh ne 500 diya" | `got_payment` | **−500** |

Balance = `SUM(credits) − SUM(payments)`.

## Status

- [x] Steps 1–3: scaffold, venv, SQLite schema, Pydantic models
- [x] Step 4: Gemini parser (`app/llm.py`) + regex fallback + sign guard
- [x] Step 5: `POST /api/parse`
- [x] Steps 6–8: entries / customers endpoints
- [x] Steps 9–10: capture + confirm screens, voice input
- [x] Step 11: dues dashboard, per-customer ledger, bottom navigation
- [x] Step 12: reminder templates (3 languages), UPI link, WhatsApp share, settings
- [ ] Step 13: seed data and demo rehearsal
