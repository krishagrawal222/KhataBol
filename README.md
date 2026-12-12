# KhataBol

**Bolkar udhaar likho.** A shopkeeper says one sentence — *"Ramesh ne 340 udhaar
liya"* — and it becomes a proper ledger entry. In Gujarati, Hindi or Hinglish.

Built for **Rack It Up 2026**.

---

## The problem

India has roughly 13 million kirana shops, and most of them keep udhaar (credit)
in a paper *khatta* book: one page per customer, written in a hurry, often in
the middle of serving three other people. That book answers none of the three
questions a shopkeeper actually needs every evening:

- **Who** owes me money?
- **How much**, in total?
- **How long** has it been outstanding?

The paper book also makes the awkward part worse. Chasing a neighbour for ₹340
is a social problem, not a spreadsheet problem — so it gets postponed, and the
debt quietly ages.

Existing khata apps ask a shopkeeper to type in English on a smartphone
keyboard. Many won't. KhataBol's answer is to stop asking them to learn a new
interface: they already say the sentence out loud, so let them *say* it.

## What it does

| Feature | Detail |
|---|---|
| **Speak or type** | Web Speech API (`hi-IN` / `gu-IN` / `en-IN`) with a text box that always works as the fallback |
| **Understands the sentence** | Gemini extracts the customer, amount, goods and whether credit was given or a payment received |
| **Confirm before saving** | Nothing is written until *Confirm karo* is pressed. Amount and credit-vs-payment are the two biggest controls, and both are editable |
| **Never flips the sign** | A grammar check decides credit-vs-payment *before* the model does, and wins when the sentence is explicit (see below) |
| **Dues dashboard** | Total outstanding, then one card per customer, oldest debt first — "₹1100 · 67 din se" |
| **Ledger** | Every entry for one customer, newest first, each with its running balance |
| **Reminder + UPI** | Template message in Hinglish / Hindi / Gujarati, a copy button, a WhatsApp share link, and a `upi://pay` deep link |
| **Works when the LLM doesn't** | No key, no network, a timeout or junk JSON — a deterministic regex parser still gets the name, amount and sign |
| **Add to home screen** | PWA manifest, so it opens full-screen like an app |

## How it works

### One process, no build step

```
Phone (any browser)
   static/index.html + app.js + styles.css     <- 4 screens, plain JS
        |  fetch() JSON, same origin, no CORS
        v
FastAPI (uvicorn, port 8000)
   POST /api/parse                        -> Gemini -> structured JSON
   POST /api/entries                      -> the only write
   GET  /api/customers                    -> dues dashboard
   GET  /api/customers/{id}               -> one ledger
   GET  /api/customers/{id}/reminder      -> message + UPI + wa.me links
   GET/PUT /api/settings                  -> shop name, UPI ID
        |
        v
   SQLite file at data/khatabol.db
```

One Python process serves both the API and the frontend, so deployment is one
command and there is no CORS, no Node, no npm and no bundler anywhere.

### The credit/payment rule — the thing that must never be wrong

Every entry is stored **from the shopkeeper's point of view**, never the
customer's:

| Sentence | `type` | Effect on balance |
|---|---|---|
| "Ramesh ne 340 udhaar liya" | `gave_credit` | **+340** — he owes more |
| "Ramesh ne 500 diya" | `got_payment` | **−500** — he owes less |
| "રમેશે 450 ઉધાર લીધા" | `gave_credit` | **+450** |
| "મહેશે 300 ચૂકવ્યા" | `got_payment` | **−300** |

and the balance is always, in one place and one place only:

```
balance = SUM(gave_credit) - SUM(got_payment)
```

There is **no stored `balance` column**. A stored balance goes wrong the first
time an entry is edited or deleted, so it is computed from `entries` on every
read.

Two independent things decide the sign, so a single bad guess cannot flip it:

1. `detect_type()` in `app/llm.py` — pure grammar, no network. An explicit word
   (`udhaar`, `उधार`, `ઉધાર` = credit; `diya`, `दिया`, `ચૂકવ્યું`, `jama` =
   payment) settles it as a *strong* signal.
2. Gemini, from the same sentence.

If the grammar signal is strong it overrides the model. Everything is validated
against the `EntryType` enum on the way out, so an invented third value becomes a
visible "please pick one" on the confirm screen instead of a wrong balance.

### How old is this udhaar? FIFO, not "first ever credit"

Payments are applied to the **oldest** credits first. Credit ₹100 ninety days
ago, credit ₹200 thirty days ago, payment ₹100 today: the payment clears the
oldest credit, so the ₹200 still outstanding is reported as **30 days old**, not
90. A naive `MIN(credit_date)` would nag the customer about a debt they already
paid — the fastest way to lose a customer's trust.

### The parser, and what happens when it fails

```
sentence
  -> detect_type()            grammar, offline, instant
  -> Gemini (8s wall clock)   strict JSON schema, temperature 0
       -> validate against ParsedEntry (amount > 0, type in enum, name non-empty)
       -> success: confidence from the model, source = "llm"
       -> any failure (no key / 429 / timeout / bad JSON): regex fallback,
          confidence 0.4, source = "fallback"
```

The fallback finds the amount with `(\d+)`, the name from the token before `ne`
/ `ने` / `ને`, and the sign from the same grammar check. A parse under
`confidence < 0.7` makes the amount field glow amber on the confirm screen, so
the shopkeeper's eye goes to the number most likely to be wrong.

`POST /api/parse` never writes to the database. That separation is what makes
the confirm screen honest rather than decorative.

### Data model

```
customers(id, name, name_key, phone, created_at)
entries  (id, customer_id, type, amount, items_json, raw_text, entry_date, created_at)
settings (key, value)     -- shop_name, upi_id, demo_seeded
```

`name_key` is the lowercased, whitespace-collapsed name, so "ramesh",
"Ramesh " and "RAMESH" are **one** customer instead of three.

## Run it locally on Windows

Requires **Python 3.11+** (tested on 3.15). No Node, no Docker, no database
server.

```cmd
py -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env
notepad .env
```

Put your Gemini key in `.env` (see below), save, then:

```cmd
.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

Open <http://127.0.0.1:8000> for the app, or <http://127.0.0.1:8000/docs> for
the interactive API docs.

> **Why no `activate`?** Calling `.venv\Scripts\python.exe` directly sidesteps
> the PowerShell execution-policy error that blocks
> `.venv\Scripts\activate`, and it can never run the wrong Python.

### On a phone, same Wi-Fi

```cmd
.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
ipconfig
```

Open `http://<your-ipv4>:8000` on the phone and allow Python through the Windows
Firewall prompt. Voice input needs Chrome; the text box works everywhere.

## Environment variables

Copy `.env.example` to `.env` and fill it in. **`.env` is gitignored — never
commit a real key.** The three that matter:

| Variable | Required | What it does |
|---|---|---|
| `GEMINI_API_KEY` | recommended | Google Gemini key for parsing. Free at <https://aistudio.google.com/apikey>. Without it the app still runs on the regex parser |
| `SHOP_NAME` | optional | The shop's name in reminder messages. Only the **starting** value — once Settings is saved, the saved value wins |
| `SHOP_UPI_ID` | optional | The UPI ID customers pay to. Defaults to the obvious placeholder `demo@upi`, and the UI says so until it is changed |

Also available:

| Variable | Default | What it does |
|---|---|---|
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Fastest + cheapest model on the free tier |
| `GEMINI_TIMEOUT_SECONDS` | `8` | Wall-clock budget for one parse before the fallback answers |
| `DATABASE_PATH` | `data/khatabol.db` | Where the SQLite file lives |
| `PORT` | `8000` | Port the server binds to. Render sets this itself; `py -m app.main` reads it, and the start command passes `$PORT` |
| `KHATABOL_SEED` | `1` | Set to `0` to stop the demo data loading into an empty database |

## Deploy on Render (free)

This repo is already set up for Render: `.python-version` pins Python **3.12**,
`render.yaml` describes the service, every dependency in `requirements.txt` has a
binary wheel for 3.12 on Linux (so the build never needs a compiler), and the app
reads `PORT` from the environment. **No `.env` file is needed in production** —
Render injects the variables instead, and the app falls back to the regex parser
if the key is missing.

| Setting | Value |
|---|---|
| Runtime | Python 3 |
| Build Command | `pip install -r requirements.txt` |
| Start Command | `uvicorn app.main:app --host 0.0.0.0 --port $PORT` |
| Health Check Path | `/health` |
| Instance Type | **Free** |

### Create the service from the GitHub repo

1. Make sure the repo is pushed to GitHub (it is).
2. Sign in at <https://dashboard.render.com> using **GitHub**.
3. Click **New +** (top right) → **Web Service**.
4. Choose **Build and deploy from a Git repository** → **Next**.
5. Connect GitHub if asked, then select **KhataBol** → **Connect**.
6. Fill in the form:
   - **Name** — `khatabol` (this becomes `https://khatabol.onrender.com`)
   - **Language** — `Python 3`
   - **Branch** — `main`
   - **Region** — `Singapore` (closest to India)
   - **Root Directory** — leave empty
   - **Build Command** — `pip install -r requirements.txt`
   - **Start Command** — `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
   - **Instance Type** — **Free**
7. Open **Advanced** (or the **Environment Variables** section) and add:

   | Key | Value |
   |---|---|
   | `GEMINI_API_KEY` | your key from <https://aistudio.google.com/apikey> — click the **secret** toggle |
   | `SHOP_NAME` | your shop's name, e.g. `Sharma Kirana Store` |
   | `SHOP_UPI_ID` | your real UPI ID, e.g. `sharma@okhdfcbank` |

8. Click **Deploy Web Service**. The first build takes a few minutes.

Environment variables can also be changed later: open the service → **Environment**
→ **Add Environment Variable** → **Save Changes** (saving redeploys the service).
Nothing secret ever goes in the repo — `GEMINI_API_KEY` is set only in Render.

### Or deploy from the Blueprint

**New +** → **Blueprint** → pick the repo → **Apply**. Render reads `render.yaml`
and creates the same service, prompting for `GEMINI_API_KEY` because the file
marks it `sync: false`.

### What "free" means for this app

- **It sleeps** after 15 minutes without traffic. The next visit takes about a
  minute to wake up — warn the judges before they open the link.
- **The filesystem is wiped** on every deploy, restart and wake-up, so
  `data/khatabol.db` does not survive. The demo data reloads itself on each cold
  start, which is exactly why `app/seed.py` exists. A real shop's books would
  need a paid persistent disk or Postgres.
- **The health check queries SQLite**, not just the process, so Render restarts
  the service if the database ever stops opening.

## Demo data

Free hosting wipes the container filesystem on every deploy, so an empty
database would greet every judge with a blank dashboard. On startup, **if and
only if** both tables are empty, `app/seed.py` creates eight kirana customers
with a realistic history: amounts from ₹40 to ₹1,500, ages from 1 to 67 days,
some credits, some payments, names in Gujarati, Devanagari and Hinglish.

It can never touch a real shop's books: a database with any row in it is left
alone, and `KHATABOL_SEED=0` disables it entirely. The Settings screen shows a
**Demo data** note while those customers are present, explaining how to start
clean (delete `data/khatabol.db` and set `KHATABOL_SEED=0`).

To load it manually: `.venv\Scripts\python.exe -m app.seed`

## Tests

Each script uses a throwaway SQLite file in `%TEMP%`, so `data/khatabol.db` is
never touched. No pytest needed.

```cmd
.venv\Scripts\python.exe tests\test_parser.py
.venv\Scripts\python.exe tests\test_api.py
.venv\Scripts\python.exe tests\test_reminders.py
```

- `test_parser.py` — 20 sentences across Hinglish, Devanagari and Gujarati, half
  credits and half payments; checks the type, the amount and the name for each,
  and that the sign is never flipped.
- `test_api.py` — balance arithmetic, name matching, FIFO ageing, validation.
- `test_reminders.py` — dashboard totals, the three message templates, UPI/wa.me
  encoding, the placeholder UPI warning, and that a settled customer is refused
  a reminder.

## Project layout

```
app/
  main.py       FastAPI app, routes, static mount, startup seeding
  db.py         SQLite schema, queries, the one balance definition
  schemas.py    Pydantic models — the JSON contract
  llm.py        Gemini parser + grammar sign check + regex fallback
  reminders.py  Reminder templates (3 languages) + UPI & wa.me links
  seed.py       Eight demo customers, loaded into an empty database only
tests/
  test_parser.py  test_api.py  test_reminders.py
static/
  index.html    four screens in one page
  styles.css    mobile-first, no framework
  app.js        screen switching, fetch calls, Web Speech API
  manifest.webmanifest, icon.svg, icons/    PWA install assets
data/           khatabol.db lives here (gitignored)
.python-version Python 3.12 for Render (also honoured by pyenv / uv)
render.yaml     Render Blueprint: free web service, /health check, env vars
```

## Notes and limits

- **No service worker**, so there is no offline mode. Parsing needs the network
  unless the regex fallback is enough for you.
- **Install prompts need HTTPS.** Deployed, Chrome offers "Install app". On a LAN
  `http://192.168.x.x` address the browser menu's *Add to Home screen* still
  works, but it is a shortcut, not a full install.
- **SQLite on free hosting is ephemeral.** Great for a demo, not for a real
  shop's books — that needs a persistent volume or Postgres.
- **Amounts are stored as REAL**, rounded to 2 decimals. Fine for whole-rupee
  kirana bills; switch to integer paise if this ever handles real accounting.
- **No authentication.** Anyone who can reach the URL can read and write the
  ledger. Fine for a hackathon demo, a blocker for production.
