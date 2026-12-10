# Marico AI Telecalling Agent

An AI sales agent that calls a General Trade retailer, speaks their language, works from
their purchase history, checks the right distributor's stock, captures a validated order,
reads it back, gets an explicit yes, and emits a structured OMS record — handling
refusals, complaints, callbacks and escalation as outcomes rather than failures.

Built for the Marico AI-Powered General Trade Telecalling Build Challenge.

```
                 ┌──────────────┐
  retailer ◄────►│   console    │  React 19 · Web Speech API
                 └──────┬───────┘
                        │ HTTP/JSON
                 ┌──────▼───────┐
                 │   FastAPI    │  orchestrator · tool policy · state machine
                 └──────┬───────┘
              ┌─────────┴─────────┐
       ┌──────▼──────┐     ┌──────▼──────┐
       │  AgentPort  │     │  18 MCP     │  no SQL · no shell · no price
       │ mock│gemini │     │  tools      │  no self-granted consent
       └─────────────┘     └──────┬──────┘
                                  │
                           PostgreSQL 14
```

**The design decision everything follows from:** the language model is a conversational
interface, not a business authority. It cannot see the database, set a price, or decide
that the retailer agreed. All nineteen scenarios from `Call_Scenarios` pass with **no
language model at all** — 855 tests, no API key.

---

## Deliverables

| | Document |
|---|---|
| A | The prototype in this repository — see *Running it* below |
| B | [deliverables/ARCHITECTURE.md](deliverables/ARCHITECTURE.md) and [deliverables/SCALE_TO_500K.md](deliverables/SCALE_TO_500K.md) |
| C | [deliverables/BUSINESS_LOGIC.md](deliverables/BUSINESS_LOGIC.md) |
| D | [deliverables/BUSINESS_IMPACT.md](deliverables/BUSINESS_IMPACT.md) |
| E | [deliverables/FUTURE_ROADMAP.md](deliverables/FUTURE_ROADMAP.md) |

### The two required decks

| Deck | File |
|---|---|
| Solution presentation — architecture, technology stack, key integrations (5 slides) | [PDF](deliverables/slides/Marico_Solution_Presentation.pdf) · [PPTX](deliverables/slides/Marico_Solution_Presentation.pptx) |
| Scalability approach — pilot to 5 lakh retailers across geographies and languages (3 slides) | [PDF](deliverables/slides/Marico_Scalability_Approach.pdf) · [PPTX](deliverables/slides/Marico_Scalability_Approach.pptx) |

Both are drawn from the markdown deliverables above, which carry the full working. Each
slide has speaker notes.

---

## Running it

### What you need before running

| | Why it is needed |
|---|---|
| **PostgreSQL 14+**, running locally | Every call state, order, consent record and audit row lives in Postgres. Two databases are used: `marico_sales` and `marico_sales_test`. |
| **The supplied workbook, imported** | `Marico_Synthetic_Data.xlsx` at the repo root is the master data — 20 products, 100 retailers, 1,000 purchase records, 200 inventory snapshots. The agent reads nothing from Excel at runtime, so the import has to be run once before the system has anything to work with. |
| **A Google Gemini API key** | This is the AI integration. It drives the live conversation when `LLM_PROVIDER=gemini`. Get one free at <https://aistudio.google.com/apikey> and put it in `backend/.env` as `GEMINI_API_KEY`. It is read only inside the provider adapter on the server, redacted from logs, and never reaches the browser. |
| **Python 3.12** via [uv](https://docs.astral.sh/uv/), **Node 20+** | Backend and console. |
| **Google Chrome** | Voice in the browser uses the Web Speech API. Text input works everywhere. |

`setup.sh` does the first two for you: it creates the role and both databases, applies the
migrations, and imports the workbook, printing the row counts so you can see it landed.
The API key is the one thing it cannot fetch — add it to `backend/.env` yourself.

**You can verify the prototype before you have a key.** The deterministic agent is the
default, and it runs the whole system: all 855 tests and all nineteen challenge scenarios
pass with no key and no network. The key is what turns on the Gemini-backed conversation.

### The short way

```bash
./setup.sh      # role, databases, dependencies, schema, data — then proves it
                # then add GEMINI_API_KEY and LLM_PROVIDER=gemini to backend/.env
./run.sh        # API on :8000, console on :5173, Ctrl-C stops both
```

`setup.sh` is safe to re-run: every step checks for its own result first, so a run that
fails partway can be fixed and started again from the top. It installs nothing
system-wide — PostgreSQL, uv and Node are yours to provide, and it names the one that is
missing rather than guessing.

Then open <http://localhost:5173>, pick **Sai Kirana Store (R043)** and press *Start
call*. That retailer was chosen from the data: two of its distributor's lines are out of
stock and two more are low, so one call exercises stock substitution, a quantity above
availability, a unit conversion and a cross-sell without any seeding.

The rest of this section is the same thing done by hand, for when a step needs changing.

### 1. Database

PostgreSQL has to be running and reachable before anything else. Create the login role and
the two databases:

```bash
sudo -u postgres psql -c "CREATE ROLE $USER LOGIN PASSWORD 'marico_local' CREATEDB;"
sudo -u postgres psql -c "CREATE DATABASE marico_sales OWNER $USER;"
sudo -u postgres psql -c "CREATE DATABASE marico_sales_test OWNER $USER;"
```

### 2. Backend

```bash
cd backend
cp .env.example .env            # replace YOUR_USER in both DATABASE_URL lines
uv venv --python 3.12 && uv sync --frozen --all-extras
.venv/bin/python -m alembic upgrade head
.venv/bin/python -m app.cli import-workbook ../Marico_Synthetic_Data.xlsx
.venv/bin/python -m uvicorn app.main:app --reload
```

The `import-workbook` line is the step that loads the supplied dataset. It is required:
until it has run, the database is empty and no retailer can be called. It is also
re-runnable — it upserts by stable key, so running it again is safe.

The import should report 20 products, 100 retailers, 100 preference rows, 1,000 purchase
records and 200 inventory snapshots, with zero rejections.

Check it: `curl localhost:8000/health` → `{"status":"ok","database":"ok",…}`
API documentation: <http://localhost:8000/docs>

### 3. Front end

```bash
cd frontend && npm install && npm run dev
```

Open <http://localhost:5173>. The console proxies the API, so one origin serves both.

### 4. The Gemini API key — the AI integration

This is the step that turns on the live model-backed conversation. Get a free key from
<https://aistudio.google.com/apikey>, then in `backend/.env`:

```dotenv
LLM_PROVIDER=gemini
GEMINI_API_KEY=...
```

Restart the backend. `/health` reports which agent is live, and how many requests this
process has spent on each model. If the key is absent or the API is unreachable, the
system falls back to the deterministic agent and says so, rather than failing mid-call.

**The free tier is smaller than it looks.** The limit that bites is requests per *day*
per project per model, and it is in the tens, not the hundreds — a run of the 45-test
scenario suite against the live model exhausted every model in the failover chain
(`gemini-2.5-flash` → `gemini-3.5-flash` → `gemini-3.6-flash`) partway through, with
Google reporting a daily limit of 20 for the last of them. It resets at midnight
Pacific. Two consequences worth knowing before a demo:

- A live model-backed call costs several requests — one per turn, plus one per tool
  round trip — so the budget is a handful of calls, not a handful of turns.
- Nothing in the business layer depends on it. The deterministic agent drives all 855
  tests and every one of the nineteen scenarios, and takes over mid-call if the model
  stops answering. Running the demo on `LLM_PROVIDER=mock` is a supported choice, not a
  degraded one.

---

## Trying it without a browser

A whole call, scripted, against the real database:

```bash
cd backend && .venv/bin/python -m app.cli smoke-call R043
```

The built-in script exercises identity confirmation, a personalised opening, a
multi-product order in the retailer's own units, an out-of-stock line, a quantity above
available stock, a read-back, a mid-confirmation amendment that voids the earlier
agreement, a second read-back and a confirmed submission — then prints the order and the
full tool trace. Add `--say` to script your own:

```bash
.venv/bin/python -m app.cli smoke-call R043 \
  -s "haan main hi bol raha hoon" \
  -s "Livon Serum 50 ml same as last time" \
  -s "Saffola Masala Oats double bhej do"
```

Other commands: `db-check`, `config`, `import-workbook`.

---

## Tests

```bash
cd backend
.venv/bin/python -m pytest              # 855 tests
.venv/bin/python -m pytest tests/unit   # no database needed
```

| Suite | Covers |
|---|---|
| `tests/unit` | Pure rules — unit resolution, colloquial quantities, consent across ten languages, intent reading, recommendation scoring, order rules, the Gemini adapter against a fake client |
| `tests/integration` | Every endpoint, all 18 tools, and the MCP server as a genuinely spawned stdio process |
| `tests/scenarios` | All 19 `Call_Scenarios` rows against the sheet's own pass criteria, plus elliptical references, bare affirmations and history-anchored quantities |

The same nineteen scenarios can be re-run against the live model as a
conversation-quality check — not a gate, since phrasing is a judgement:

```bash
MARICO_SCENARIO_AGENT=gemini .venv/bin/python -m pytest tests/scenarios -q
```

---

## Demo path

Retailers chosen because the workbook's own data makes them interesting — nothing is
seeded.

1. **R001 Sharma Traders** — carries `Do_Not_Call`, and is the retailer in the brief's
   own illustrative script. "Start call" is blocked, by the backend and not just the
   button.
2. **R043 Sai Kirana Store** (Delhi, D005, Hindi) — Saffola Gold 1 L and Saffola Oats
   1 kg are genuinely out of stock at its distributor, and Parachute 1 L is down to 13
   units. One call reaches the out-of-stock path, the stock cap ("sirf 13 unit available
   hain — 13 likh dun?"), the pack-ambiguity question, the box refusal ("ek box mein
   kitne piece aate hain, ye hamare paas defined nahi hai"), a history-anchored quantity
   ("Livon Serum 50 ml same as last time" → 33, said back with where it came from), a
   mid-confirmation amendment and a confirmed order.
3. **R079 Om Provision Store** (Patna, D008, Hindi) — Saffola Gold 1 L *is* in stock
   here, so "Saffola Gold 10 litre bhej do" shows the documented unit conversion: ten
   1-litre packs, with the conversion read back.
4. **Switch to English mid-call** — the language chip flips and the cart is untouched.
5. **Change a quantity after the read-back** — the order version changes, the earlier
   consent visibly voids, and the whole order is read back again.
6. **Refuse, then ask for a 5 pm callback** — a `callback_tasks` row, no order, and the
   agent stops selling.
7. **Complain about a previous delivery** — an `escalations` row and no invented
   resolution.
8. **Say "don't call again"** — the flag flips, is audited, and the next call is blocked.

The **tool trace** in the console is worth watching throughout: it shows the inventory
call that returned 13 next to the sentence that said 13.

---

## Layout

```
backend/
  app/
    domain/          entities, value objects, rules — imports no framework
    application/     services, ports, orchestration (loop, policy, state machine)
    infrastructure/  database, MCP tools, agents, importers, speech
    api/             FastAPI routers and schemas
    cli.py           import-workbook · db-check · smoke-call · config
  tests/             unit · integration · scenarios
frontend/src/
  features/          retailer · conversation · cart · recommendations · voice · ops
  shared/            API client, types, UI primitives
deliverables/        the five challenge documents
```

---

## Notes

- The dataset's "today" is **2026-11-20** — every purchase row and every inventory
  snapshot agrees on it. The system runs two clocks: real time for audit, and
  `DATA_AS_OF_DATE` for anything about reorder-due or stock freshness.
- Voice is the browser's Web Speech API: Chrome-only, no code-mixing model, and **no Odia
  or Assamese**. The backend keeps a `SpeechPort` with stub endpoints precisely because
  this is the gap; see [ARCHITECTURE.md](deliverables/ARCHITECTURE.md) §7.
- All data is synthetic. The UI deliberately uses a neutral palette rather than Marico's
  branding: this is a candidate prototype and should not present itself as the real
  thing.
