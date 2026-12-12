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
data/          khatabol.db lives here (gitignored)
static/        index.html, styles.css, app.js (step 9)
```

## Data model

Two tables. No stored balance — it is always computed from `entries`.

- `customers(id, name, name_key, phone, created_at)`
- `entries(id, customer_id, type, amount, items_json, raw_text, entry_date, created_at)`

`type` is always from the **shopkeeper's** point of view:

| Sentence | `type` | Balance |
|---|---|---|
| "Ramesh ne 340 udhaar liya" | `gave_credit` | **+340** (he owes more) |
| "Ramesh ne 500 diya" | `got_payment` | **−500** |

Balance = `SUM(credits) − SUM(payments)`.

## Status

- [x] Steps 1–3: scaffold, venv, SQLite schema, Pydantic models
- [ ] Step 4: LLM parser + regex fallback
- [ ] Steps 5–8: parse / entries / customers endpoints
- [ ] Steps 9–11: frontend (capture, confirm, dues dashboard)
- [ ] Step 12: reminder generator + UPI link
- [ ] Step 13: seed data and demo rehearsal
