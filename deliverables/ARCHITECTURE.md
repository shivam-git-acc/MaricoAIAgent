# Product and Technology Architecture

**Deliverable B.** How the prototype is built, why it is built this way, and what each
component would be replaced by in production.

The companion document [SCALE_TO_500K.md](SCALE_TO_500K.md) covers the roadmap to five
lakh outlets called in a day.

---

## 1. The one design decision that matters

Everything else in this architecture follows from a single choice: **the language model
is a conversational interface, not a business authority.**

It does not decide what is in stock. It does not set a price. It does not decide that
the retailer agreed to the order. It cannot reach the database. Those decisions are
made by deterministic code and a relational database, and the model's only way to act
on the world is to call one of eighteen allowlisted tools, each of which validates its
own input and can refuse.

This is not caution for its own sake. An FMCG order is a financial commitment between a
distributor and a retailer. A system that can be talked into a wrong quantity, a
fabricated discount, or an order the retailer never agreed to is not deployable at any
scale, however fluent it sounds. So the prototype is built so that the worst a
mis-behaving model can do is say something clumsy — never place something wrong.

The practical proof: **all nineteen scenarios from `Call_Scenarios` pass with no
language model at all** (855 automated tests, zero API keys). The business layer is
complete and verified independently of the model, and the model is swapped in behind one
interface.

---

## 2. Stack

| Layer | Choice | Why this one |
|---|---|---|
| Conversational model | **Google Gemini** (`google-genai`, `gemini-2.5-flash`) with native function calling | Strong Indic-language handling, native tool calling, and a free tier that makes a candidate prototype reproducible by the reviewer. Behind one interface, so it is replaceable. |
| Agent boundary | `AgentPort` protocol — `MockAgent` \| `GeminiAgent` | The deterministic agent is the test harness, the key-free default, and the live-demo fallback. One environment variable switches providers. |
| Tool protocol | **Model Context Protocol** (official `mcp` Python SDK), stdio transport | The agent's capabilities are a published, typed, inspectable contract rather than ad-hoc function wiring. The server also runs standalone, so the same tools are reachable from any MCP client. |
| API | **FastAPI** + Pydantic v2 | Typed request/response models with `extra="forbid"`, and an OpenAPI document that is generated rather than written. 34 endpoints. |
| Database | **PostgreSQL 14**, SQLAlchemy 2.x async + psycopg 3, Alembic migrations | Orders, consent records and audit trails need transactions and foreign keys. The schema is migrated, not recreated. |
| Front end | **React 19 + TypeScript + Vite + Tailwind v4 + TanStack Query** | A dense operator console. No business logic client-side: not one price, total, stock figure or score is computed in the browser. |
| Speech (prototype) | Browser **Web Speech API** — `SpeechRecognition` + `speechSynthesis` | Needs nothing bought or installed, covers nine of the dataset's ten languages, and keeps the demo self-contained. |
| Speech (production) | Backend `SpeechPort` with stub endpoints already in place | The replacement path is a server-side Indic provider; see §7. |
| Recommendation engine | Deterministic weighted scoring in `domain/rules/recommendation_rules.py`, weights in `config/recommendation_weights.yaml` | Which products to suggest is a business decision, so it is computed in code the business can read and tune, not inferred by the model. Full scoring model in BUSINESS_LOGIC §2–3. |

Backend: ~16,700 lines of application Python plus ~8,300 of tests. Front end: ~3,200 lines of TypeScript. 855 tests.

---

## 3. Shape

```
┌─────────────────────────────────────────────────────────────────────┐
│  React console  (telecaller workstation)                            │
│  call queue · live call · draft order · tool trace · outcomes        │
│  Web Speech API: recognition in the retailer's active language       │
└───────────────────────────────┬─────────────────────────────────────┘
                                │ HTTP / JSON  (34 endpoints)
┌───────────────────────────────▼─────────────────────────────────────┐
│  PRESENTATION   FastAPI routers, Pydantic models, error mapping      │
├──────────────────────────────────────────────────────────────────────┤
│  APPLICATION                                                         │
│    ConversationService                                               │
│    ConversationOrchestrator ── bounded loop, max 6 tool iterations    │
│      ├─ ContextBuilder      ── bounded, disclosure-filtered snapshot  │
│      ├─ ToolPolicy          ── which tools exist this turn            │
│      └─ ConversationStateMachine ── which states are reachable        │
│    10 application services (retailer context, catalogue, inventory,   │
│    recommendation, order, callback, escalation, insight, DNC, …)      │
├───────────────┬──────────────────────────────┬───────────────────────┤
│  AgentPort    │  MCP tool layer              │  Repository ports     │
│  Mock │Gemini │  18 allowlisted tools        │  SQLAlchemy adapters  │
├───────────────┴──────────────────────────────┴───────────────────────┤
│  DOMAIN  entities · value objects · rules — imports no framework      │
│    unit resolver · quantity parser · consent reader · intent reader   │
│    recommendation scoring · order rules · snapshot hashing            │
└──────────────────────────────────────────────────────────────────────┘
                                │
                      PostgreSQL 14  ·  Alembic
```

Hexagonal, four layers, dependencies pointing inward. The domain layer imports no
framework: no FastAPI, no SQLAlchemy, no model SDK. That is what makes the business
rules unit-testable without a database and reviewable without reading infrastructure
code.

Composition happens in exactly one file (`app/container.py`). The agent provider, the
speech provider and the order-submission adapter are chosen there and nowhere else,
which is why swapping any of them is a configuration change rather than a refactor.

---

## 4. One turn, end to end

What happens between the retailer speaking and the agent replying:

1. **Speech → text.** Browser recognition, with `lang` set from the session's *active*
   language, so a mid-call switch moves the microphone with the conversation.

2. **The utterance is persisted first.** It is evidence. It is written before anything
   acts on it, with a database-assigned sequence number so transcript order never
   depends on a timestamp tie-break.

3. **Consent is read deterministically, before the model sees anything.** A dedicated
   rule module classifies the words as `AFFIRMED`, `REFUSED`, `QUALIFIED` or `NONE`
   across all ten languages in both romanised and native script. If — and only if — a
   read-back is outstanding and the reading is `AFFIRMED`, consent is recorded against
   the order's exact snapshot hash. **This is the only route by which an order ever
   acquires consent.** The model is not consulted and cannot override it.

4. **The context is built, bounded three ways.** By *size* (14-message window, 10
   purchase lines, 3 recommendations). By *disclosure* — before identity is confirmed
   the retailer-specific sections are not redacted, they are **absent**, so there is
   nothing to leak. By *authority* — the tool list comes from `ToolPolicy`, computed
   from the current state, and the agent is told which tools are withheld and why.

   The policy applies four rules, in order: **identity** (nothing touching the account
   before the retailer confirms who they are), **state** (submission exists only in
   `AWAITING_ORDER_CONFIRMATION`), **consent** (submission is withheld until the order
   carries live consent bound to its current snapshot hash), and **assortment** — while
   any ranked product has not been put to this retailer on this call, the order cannot
   be read back. That last one is a commercial
   rule enforced as an architectural one: a call that only refills the existing basket
   can grow volume but never breadth, and in testing the model skipped the cross-sell
   roughly whenever the cart was full and the retailer had just said no. Telling it to
   try harder does not survive that pull; withholding the read-back does. The model
   still chooses *which* product and *how* to say it — three questions per call,
   each discharged whatever the retailer answers, with a message ceiling so the gate can
   never hold a call open.

5. **The agent is asked.** It returns either tool calls or something to say.

6. **Tool calls are validated and dispatched**, each inside the request's transaction,
   each writing an audit row (tool, sanitised arguments, outcome, latency, iteration).
   The context is then *rebuilt* rather than patched, because a tool may have confirmed
   identity or changed the order, and that changes what is permitted next. At most six
   iterations; exhaustion produces a truthful "I did not get there" rather than an
   invented conclusion.

7. **The state machine resolves the outcome.** The agent can *propose* a state; the
   machine decides. Four states — awaiting confirmation, callback requested, escalation
   requested, blocked — cannot be proposed by the agent at all, because each asserts
   something that must have actually happened.

8. **The reply is persisted and spoken**, and the turn response carries the whole
   picture to the console: session, draft order, consent reading, tool trace.

Measured end-to-end latency per turn with the deterministic agent, including PostgreSQL
round trips: **100–170 ms**.

### Remembering a call without re-sending it

The agent is given a bounded window of recent messages -- fourteen. On a long call the
sentence in which a retailer refused a product leaves that window while the decision it
expressed still stands, and an agent reading only the window will offer the same thing
again.

The answer is not a larger window, and not a summarisation pass: it is to stop asking
the agent to remember. What was suggested and what was refused is recorded against the
SKU on the session (`offered_skus`, `declined_skus`), and a declined product is removed
from the ranked list *before the agent is given it*. Nothing it cannot see can be
suggested twice, however long the call runs, and the context gets smaller rather than
larger -- the opposite of what re-sending more history would cost. The same memory
serves both agents, because it is kept by the orchestrator rather than by either of
them.

An offer is one named product. A reply naming several is the opening pitch reading out
the ranked list, and a retailer who picks one of three has not refused the other two.
An offer closes at the end of the turn that answered it: in the order means bought, not
in the order means passed over. Deciding this from the shape of the exchange rather than
from the words matters -- `detect_consent("Parachute 500 ml ka 12 piece bhej do")`
returns QUALIFIED, so classifying the reply would retire the whole ranked list on the
retailer's first order.

It also fixes what "no" means. A refusal while a suggestion is open and the order
already has lines refuses *the suggestion*: a retailer saying "nahi" to "shall I add the
oats?" is finishing an order, not cancelling one.

**And one layer out: a refusal that outlives the call.** The lists above die with the
session, which is correct for a transcript and wrong for a relationship -- an agent
whose memory resets at hangup asks the same shopkeeper about the same oats every week.
So offers and refusals are also written against the *retailer* (`retailer_suggestions`,
a count per retailer per SKU rather than an event log, upserted so two tools reporting
the same product in one turn still count once), and a refusal rests for a period that
lengthens each time it repeats: 21 days, then 60, then 150. One no is a circumstance;
three is a preference. How long is a pure rule in the domain layer, not a query. The
suppressed set is filtered out of the briefing and surfaced only to the console, with
the days remaining -- a model that can see a resting product is a model that can mention
it, and an unexplained gap in the ranked list reads to an operator as a bug. Business
reasoning in BUSINESS_LOGIC.md §4.

### What the provider adapter absorbs

Degradation is per *turn*, not per call — and before a turn degrades at all, it is
offered to another Gemini. A 503 is one model's capacity, not the API's, so the adapter
walks a configured chain (`LLM_MODEL` then `LLM_FALLBACK_MODELS`): overloaded, out of
quota for the minute, not served on this API version, or answering with an empty
candidate all move the turn to the next model. Only a request the adapter built wrong
stops the walk, because that fails identically everywhere. This matters for more than
uptime: the deterministic agent speaks a different register, so a call that drops to it
mid-way audibly changes voice.

If every model fails, that one turn is answered by the deterministic agent and the call
continues, with the reason recorded on the message
(`fallback_reason`: `RESOURCE_EXHAUSTED`, `TIMEOUT`, `EMPTY_CANDIDATE` and the rest).
The retailer is never left listening to silence, and the next turn tries the model
again. One case is worth naming because it is easy to get wrong: on the closing pass
the tools are withdrawn, and a model that answers with a tool call there has said
nothing. Treating that as a usable answer is what leaves a retailer with dead air
straight after agreeing to an order, so it counts as a failed turn like any other.

Two provider facts are handled in the adapter rather than worked around in the prompt.
Gemini attaches a *thought signature* to each function-call part and requires it back
when that call is replayed in a later request, so the adapter keeps the model's own
content object and sends it verbatim instead of rebuilding the call from its name and
arguments. And a tool result that this agent never asked for — one produced on a turn
the deterministic agent handled — has no model turn to attach to and no signature to
invent, so it is stated as a fact in the turn briefing instead. Both are consequences
of mixing two agents in one call, which is the price of degrading per turn, and both
are paid in one file.

---

## 5. The agent's capability surface

Eighteen tools, and the list is the security model:

**Read** — `get_retailer_context`, `get_recommendations`, `search_products`,
`check_inventory`, `get_draft_order`
**Write** — `confirm_retailer_identity`, `add_order_item`, `update_order_item`,
`remove_order_item`, `request_order_confirmation`, `submit_confirmed_order`,
`schedule_callback`, `create_escalation`, `record_market_insight`, `set_do_not_call`,
`end_call`
**Declare** — `offer_product`, `note_retailer_signal`

What is deliberately absent is as informative as what is present. There is no SQL tool,
no shell tool, no filesystem tool and no generic HTTP tool. There is **no tool that
accepts a price**, so a discount cannot be granted — only escalated. And there is **no
tool that confirms an order on the retailer's behalf**; `submit_confirmed_order` is not
even visible to the model until the retailer's own words have been read as agreement.

Each tool is a thin handler that validates typed input and calls exactly one
application service. The whole surface is published at `GET /api/v1/tools` and rendered
in the console, so a reviewer can read what the agent can do without reading the code.

### Why two of them only declare

The third group is not a capability. `offer_product` and `note_retailer_signal` change
nothing in the business: they record what the agent just put to the retailer, and what
it understood the retailer to say. They exist to settle a question this architecture
has to answer honestly — **which component is allowed to understand language.**

The deterministic rules read the retailer's words with regular expressions: a hundred
and thirty-odd patterns for consent, intent, quantity, refusal. That works, and it is
what lets the entire scenario suite run with no API key. But it reads Hindi and
romanised Hinglish, and **seventy of the hundred retailers in this dataset prefer
something else** — there is not one Tamil, Telugu or Bengali character in any pattern
in the codebase. Worse, the orchestrator had begun matching patterns against sentences
the *agent itself* had written, to recover facts the agent already knew: was that an
offer or just a mention? No amount of better matching fixes that shape. It is parsing
your own output to reverse-engineer your own intent, and it grows a pattern for every
new phrasing a retailer invents.

So the division of labour is drawn explicitly:

| | Decided by | Why |
|---|---|---|
| Price, stock ceiling, MOQ, snapshot binding, disclosure gate | **Code, on structured data** | Language-independent, and the failures are expensive and irreversible |
| Consent to submit an order | **Code, on the retailer's words** | The one signal a fluent model must never be able to assert on the retailer's behalf |
| Already stocked, wants to hang up, wrong number, not interested | **The model, reported as a typed signal** | Understanding is what it is for, and these must work in ten languages |
| What the agent just offered | **The model, declared** | It knows; nothing else can reliably tell an offer from a mention |

The patterns remain, demoted to what they should always have been: a fast path, and the
deterministic agent's own vocabulary — it has no model to ask, which is exactly the
point of it. When a signal is reported, it wins; when none is, the patterns still catch
the Hindi cases. Neither tool decides anything on its own: `note_retailer_signal`
reporting "not interested" does not close a call, it feeds the same code that always
decided when a call closes.

---

## 6. Invariants enforced in code, never in the prompt

Prompt instructions are advice. These are enforced below the agent, where the model has
no reach:

1. **An order cannot be submitted without consent bound to its exact version.** The
   snapshot hash is a SHA-256 over the sorted `(sku, quantity, unit_price)` tuples. Change
   a line and the hash changes, which voids the confirmation and forces a fresh
   read-back. The console shows the hash for exactly this reason.
2. **Stock is re-validated at submission.** A quantity above availability is rejected,
   never silently reduced.
3. **Line price is always the catalogue `Distributor_Billing_Price_INR`.** No API
   request body and no tool argument accepts a price.
4. **No account data before identity is confirmed.** Enforced in the context builder
   *and* in the tool policy, not in the prompt.
5. **A do-not-call retailer cannot be called** through the normal path; an override
   requires a written reason and is audited.
6. **Success is reported only after the database returns a committed order ID.**
7. **Money is integer paise throughout.** No float ever touches a monetary value.
8. **Two clocks.** `Clock.now()` is real time, for audit. `Clock.as_of()` is the
   dataset's own today — 2026-11-20, which every row in the workbook agrees on — and is
   what reorder-due and stock freshness are judged against. Without this separation
   every retailer reads as overdue and every stock snapshot as stale.

---

## 7. Voice: what is built, and what production needs

**Built now.** The browser's Web Speech API, wrapped in a `useVoice` hook. Recognition
language follows the session's active language (`hi-IN`, `ta-IN`, `te-IN`, `kn-IN`,
`ml-IN`, `gu-IN`, `mr-IN`, `bn-IN`, `en-IN`), with interim transcripts shown live in a
muted style so a partial guess never looks like something the retailer said.
Push-to-talk and hands-free modes; playback stops before the microphone opens, so the
agent's own voice is never transcribed as the retailer's reply.

**Playback picks its voice explicitly.** Setting `utterance.lang = 'hi-IN'` is a
request, not an instruction: with no voice attached the browser falls back to its own
default, which is whatever sits first in the platform's list. In testing that read
Devanagari in a Chinese voice — a Marico telecaller from nowhere near India. Two things
caused it, and both are fixed: `getVoices()` is empty on its first call in Chrome and
fills in asynchronously, so the list is now kept warm rather than read at the moment of
speaking; and the choice itself is scored rather than hoped for — exact tag, then the
same language in any region, then **any Indian voice**, preferring male within each
rung. An `en-IN` voice reading Hindi is wrong and is still the best wrong answer
available, because the accent is right and "Parachute 500 ml" comes out correctly. Below
that rung nothing is accepted: a German voice reading Hindi is not a near miss. The
console shows which voice is actually in use, because the only other way to notice this
class of bug is to listen for it.

**The limits, stated plainly.** Browser recognition is Chrome-only in practice. It has
no code-mixing model, so a Hindi recogniser transcribes an English brand name
phonetically. And it has **no Odia or Assamese at all** — ten retailers in the dataset,
and the console says so rather than failing quietly. Synthesis has a ceiling too: on
Linux the only Hindi voice Chrome can reach is espeak's, which is unmistakably
synthetic. A natural Indian male voice is a server-side concern, which is the next
paragraph.

**The production path is already wired.** The backend carries a `SpeechPort` with
`POST /api/v1/speech/stt`, `/tts` and `GET /api/v1/speech/config`. Today those endpoints
return an honest `501` rather than a stub transcript. A `VOICE_MODE=browser|server`
flag selects between them, and the conversation layer does not know the difference.

For production the strongest fit is **Sarvam AI** (Saarika ASR, Bulbul TTS): it is the
only route that covers Odia and Assamese, and it is trained on Indian code-mixed speech
rather than adapted to it. Telephony would be a SIP/voice platform (Exotel,
Ozonetel or Twilio in India) terminating into the same `SpeechPort`, so the move from
browser to real phone lines touches one adapter.

---

## 8. Data integration

The workbook is loaded by an explicit, re-runnable CLI (`python -m app.cli
import-workbook`), never on application startup: a database whose contents depend on
process restarts is not a database you can demo from. The importer validates sheets and
columns, coerces types, checks foreign keys, upserts master data by stable key, replaces
history and inventory snapshots, and writes an `import_runs` report with row counts and
rejections. Verified load: 20 products, 100 retailers, 100 preference rows, 1,000
purchase records, 200 inventory snapshots, zero rejections.

`Call_Scenarios` deliberately does **not** load into a runtime table. It is test
fixture data, and the nineteen rows are nineteen test cases.

Downstream, the order management system is an `OrderSubmissionPort`. The prototype's
adapter writes to PostgreSQL and produces the structured OMS record at
`GET /api/v1/orders/{id}/oms-record`, carrying retailer ID, distributor ID, lines with
SKU/pack/quantity/UOM/price, order value, confirmation status with its snapshot hash and
the retailer's actual confirming words, and an idempotency key of
`order_id:snapshot_hash`. Pointing that port at SAP, a DMS or a middleware queue is one
adapter.

**There is deliberately no outbound OMS client in this repository.** `infrastructure/
external/` is empty, and that is a decision rather than an omission: there is no
distributor endpoint to call, and a client written against an imagined contract would be
untested code asserting a compatibility nobody has verified. What the prototype owes an
integrator is the payload, the idempotency key and the port — all three exist and are
exercised by tests. The real client is scoped in SCALE_TO_500K §3.6, where the
interesting problems are: 175,000 orders a day, at-least-once delivery against a
distributor system that may be a nightly batch, and a failure mode where the retailer
has been told an order was placed.

---

## 9. What the console is for

Three columns, in the order the work happens: **who to call and why**, **the call**,
**what the call produced**.

The highest-value element is not the transcript — it is the **MCP tool trace**. Every
tool call is shown with its arguments, its result and its latency, successes and
refusals alike. When the agent says "only 13 available", the trace shows the inventory
call that returned 13. An agent with a confident answer and an empty trace is
hallucinating, and here that is visible rather than inferred. The read-back panel shows
the order version that consent is bound to, and visibly invalidates when the cart
changes.

The console computes nothing. Every price, total, stock figure, score and read-back line
is a value the backend produced, because the number an operator reads out to a retailer
has to be the number the agent used.

---

## 10. Testing

| Suite | What it covers | Needs |
|---|---|---|
| `tests/unit` | Pure rules: unit resolution, quantity parsing (including colloquial and Devanagari numerals), consent reading across ten languages, intent reading, recommendation scoring, order rules, the Gemini adapter against a fake client | Nothing |
| `tests/integration` | Every endpoint, all 18 tools in-process, and the MCP server as a genuinely spawned stdio process | PostgreSQL |
| `tests/scenarios` | All 19 `Call_Scenarios` rows, asserted against the sheet's own `Pass_Criteria`, plus elliptical-reference and bare-affirmation cases | PostgreSQL |

855 tests, all passing, no API key required. The negative battery is as deliberate as
the positive: submit without confirmation is rejected; an unknown tool is rejected; a
quantity above stock is rejected; a DNC session is rejected; a multi-pack product name
forces a clarification instead of a guess; an inventory lookup failure never asserts
availability; a persistence failure never reports success; a duplicate submission is
idempotent; mutating a submitted order is rejected.

The same nineteen scenarios can be re-run against the live model
(`MARICO_SCENARIO_AGENT=gemini pytest tests/scenarios`) as a conversation-quality check.
It is deliberately not a gate: a model's phrasing is a judgement, not an assertion.

**It was run, and it earned its keep.** Gemini answered 26 of the 45 before the free
tier's daily request limit cut the run off; the rest failed with "the model API did not
answer", which is the harness refusing to fall back to the deterministic agent rather
than a verdict on the model. Three findings came out of the part that did run, and all
three are now fixed in code rather than in the prompt:

- **A call that would not end.** Asked three times for nothing, the model wrote a
  courteous "theek hai ji, aur kuch chahiye to bata dijiye" and never called `end_call`.
  The retailer had finished; the session read ACTIVE with no outcome, and a book of
  those makes every conversion number wrong. A refusal with both pitch attempts spent,
  an empty cart and nothing else in the sentence to answer now ends the call in the
  orchestrator. `tests/scenarios/test_a_call_that_will_not_end.py` reproduces the
  behaviour with an agent built to swallow its own goodbye, so the backstop is proved
  without spending a request.
- **An escalation summary in the wrong language.** For "pichhli baar galat quantity
  aayi thi, do piece kam the" the model wrote "Retailer complained that the previous
  order had a quantity shortage of 2 pieces" — a fair paraphrase with the retailer's
  actual words gone. A rep calling that shop back needs what was said, so the
  triggering sentence is now appended verbatim to every escalation summary.
- **One of our own tests was wrong.** The box-conversion check asserted the romanised
  word "box" appeared in the reply. The model said "बॉक्स का ऑप्शन नहीं है, आप कितने
  पीस मंगवाना चाहेंगे?" — the right answer, in the Devanagari the same system prompt
  demands. The assertion now accepts both spellings.

That is the argument for running it: the deterministic agent cannot find these, because
it is the agent that was written to pass.

---

## 11. Honest limitations

- **Voice is browser-based**, so Chrome-only, no code-mixing model, and no Odia or
  Assamese. The `SpeechPort` exists because this is the gap, not because it is solved.
- **No real telephony.** The prototype is a telecaller console, not a dialler. Outbound
  calling needs the consent-based setup the brief itself requires.
- **MOQ validation is untestable on this data** — every SKU in the workbook has
  `MOQ_Units = 1`. It is implemented and unit-tested against a synthetic MOQ instead.
- **Recommendations are deterministic rules, not a learned model.** That is a
  consequence of the data: `Purchase_History` carries no outcome labels, so there is
  nothing to train on and a model would be decoration. §3 of
  [BUSINESS_LOGIC.md](BUSINESS_LOGIC.md) sets out what would have to be collected first.
- **Single-process deployment.** Fine for one operator and one demo; see
  [SCALE_TO_500K.md](SCALE_TO_500K.md) for what changes at five lakh calls a day.
