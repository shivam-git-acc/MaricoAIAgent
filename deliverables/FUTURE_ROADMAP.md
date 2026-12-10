# Future Roadmap: Prototype to Production

**Deliverable E.** What is missing between this working prototype and something Marico
could run.

The volume-driven work — telephony, Indic speech at scale, the dialler, OMS throughput,
compliance — is in [SCALE_TO_500K.md](SCALE_TO_500K.md). This document covers what has to
change regardless of volume: the gaps that would matter even at 200 calls a day.

---

## 1. Where the prototype actually stands

Being precise about this is the point of the section.

**Complete and verified**

- The full business layer: retailer context, catalogue and SKU resolution, inventory,
  recommendations, order capture, consent, callbacks, escalations, market insights, DNC.
- Sixteen allowlisted agent tools over MCP, reachable both in-process and as a genuinely
  spawned stdio server.
- All nineteen `Call_Scenarios` rows passing, plus the elliptical-reference,
  bare-affirmation and history-anchored-quantity cases that real speech produces.
  **855 automated tests, no API key required.**
- 34 REST endpoints with a central error mapping and strict request models.
- An operator console: call queue with priority reasoning, live call with state and
  language visible, MCP tool trace, draft order with the consent-bound order version,
  typed recommendations, outcome tabs with the OMS record.
- A Gemini adapter with native function calling, prompt caching-friendly structure, and
  a documented degradation path to the deterministic agent.

**Deliberately not built**

- **Real telephony.** This is a console, not a dialler.
- **Production speech.** Browser Web Speech API: Chrome-only, no code-mixing model, no
  Odia or Assamese.
- **Authentication.** No user accounts, no roles, no tenancy.
- **A live OMS.** The submission port writes to PostgreSQL and produces the structured
  record; nothing pushes it to SAP or a DMS.

**Known limits of the data, not of the code**

- `MOQ_Units = 1` for all twenty SKUs, so MOQ validation cannot be exercised by this
  workbook. It is implemented and unit-tested against a synthetic MOQ.
- No outcome labels anywhere, so recommendation ranking is rules — see §5.
- Twenty SKUs and one hundred retailers. The real catalogue is in the thousands and the
  base in the millions, which changes SKU resolution (§4) more than anything else.

---

## 2. Before a single real retailer is called

These are blocking. None is optional, and none depends on volume.

### 2.1 Identity, access and tenancy
No authentication exists. Production needs operator accounts with roles (telecaller,
supervisor, administrator), distributor-scoped data access so one distributor's team
cannot read another's retailers, and an audit of who opened which call. Every write
should be attributable to a person or to the agent acting under a named campaign.

### 2.2 Disclosure and consent at the start of the call
The retailer must be told they are speaking to an automated assistant, before anything
else, in their own language — a regulatory expectation, and the thing that most reduces
complaints. Recording consent must be captured per state and language, and the
"recording" and "automated" disclosures logged against the session.

### 2.3 A safety review of what the agent can say
The prototype constrains what the agent can *do* thoroughly. What it can *say* needs the
same treatment before it speaks to a real retailer:

- A hard refusal list: never promise a delivery date, a credit, a replacement, a scheme,
  a price change or an outcome a human has not approved.
- Automated transcript screening for promises and for figures that do not appear in any
  tool result from that call.
- A documented escalation path for anything the retailer raises that the agent cannot
  ground.

### 2.4 Secrets, keys and data handling
The API key currently lives in a gitignored `.env` and is read in one adapter. Production
needs a secrets manager with rotation, encryption at rest for transcripts, PII
minimisation in prompts (already partly done: the model receives a bounded,
disclosure-filtered snapshot), and a retention policy with deletion that actually
deletes.

### 2.5 Operational basics
Structured logging with a correlation ID per call; health and readiness probes;
alerting on error rate, latency and queue depth; a runbook; and a tested rollback. A
channel that talks to retailers needs an on-call rota before it needs more features.

---

## 3. Conversation quality: the 20% that needs the most work

The business layer is in good shape. Conversation quality is where a prototype is
furthest from production, and it is 20% of the challenge's own weighting for good reason.

### 3.1 Beyond two fully supported languages
The deterministic agent's phrasebook is complete for **Hindi and English**; the other
eight fall back to English. That is honest but not sufficient. Each of the ten needs:

- A reviewed phrasebook written by a speaker, not a translation.
- The right register: trade Hindi says "stock", "rate", "piece" and "delivery", not
  Sanskritised equivalents. The same holds in Tamil, Telugu and the rest.
- Script correctness, with brand names left in Latin because that is how the trade says
  them.
- Native-script consent and intent patterns tested by a speaker. The consent reader
  already covers all ten in romanised and native form, but "tested by a speaker" and
  "written by an engineer with a dictionary" are different standards.

### 3.2 A conversation evaluation harness
The nineteen scenarios are a pass/fail gate on *behaviour*. Quality needs a graded
rubric: was the read-back complete, was the refusal accepted first time, was the
quantity stated with its unit, was anything said that no tool supported, did it sound
like a person. Run it on every prompt change, sampled on live calls, scored
automatically where possible and by a human on a sample.

### 3.3 Interruption, silence and the mechanics of a real call
Barge-in, back-channel ("haan", "ji", "accha") that is acknowledgement rather than
consent, pauses while the retailer serves a customer, a second person taking the phone,
and background speech that is not addressed to the agent. None of these exist in a typed
console and all of them happen on every call. The consent reader already refuses to read
a bare honorific "ji" as agreement — that class of care has to extend to the whole
conversation.

### 3.4 Memory across calls
Today each call is independent. A retailer who said "not interested in Oats" last week
should not be pitched Oats this week. This is a small amount of state — per-retailer
preferences and refusals, with a decay — and it is the difference between a channel that
learns and one that repeats itself.

---

## 4. Catalogue and master data at real scale

Twenty SKUs make SKU resolution easy. A few thousand make it the hardest text problem in
the system.

- **Phonetic and fuzzy matching** over brand, sub-brand, variant and pack, tuned for how
  retailers actually name products — abbreviated, mixed-language, sometimes by a
  discontinued name.
- **Retailer-specific aliases** learned from their own history: if this retailer has
  always meant 500 ml by "Parachute", that is a prior, not a rule.
- **A pack-configuration table** that actually exists. The prototype refuses "2 boxes"
  because the workbook defines no box configuration, which is correct — but in production
  the configuration should be known per SKU per distributor, and "peti", "case" and
  "katta" resolved instead of refused.
- **Live inventory**, not a daily snapshot. The prototype judges snapshot freshness
  against the dataset's as-of date and refuses to assert availability from a stale read;
  production should be reading the DMS.
- **Price and scheme hierarchy.** Real distributor pricing has slabs, trade schemes and
  regional variation. The architectural answer stays the same — the agent reads prices
  and cannot set them — but what it reads becomes considerably more complex.

---

## 5. From rules to learning, in the right order

Recommendations are deterministic rules today, because the supplied data has **no
outcome labels**. Fixing that is an instrumentation problem before it is a modelling one,
and doing it in the wrong order produces a model that optimises the wrong thing.

1. **Instrument first.** For every suggestion: was it pitched, was it accepted, at what
   quantity, after what objection, in which language, at what point in the call. Six
   months of this is the dataset that does not currently exist.
2. **Then calibrate the existing weights** against observed acceptance. The weights are
   already in a config file and sum to 1.0; fitting them is a small, auditable change
   with a clear before-and-after.
3. **Then learn ranking** — propensity per (retailer, SKU) — while keeping the reason
   codes. A suggestion a telecaller cannot explain is a suggestion a retailer will not
   accept, so explainability is a product requirement, not a modelling constraint.
4. **Then learn quantity.** Harder and more dangerous: a model that systematically
   over-suggests quantity converts into returns and a damaged relationship. The cap must
   stay real stock, and the retailer must always state or confirm the number.

Two further models, each with a clear business case: **churn and lapse prediction** from
the due-ratio trajectory, which is a better call-list signal than due-ness alone; and
**best-time-to-call** learned from answer rates per retailer, which beats the stated
calling window within weeks of collecting the data.

---

## 6. Integration beyond order capture

- **Distributor OMS / DMS** as the authoritative inventory and pricing source and the
  order destination, with the durable-queue and reconciliation design in
  [SCALE_TO_500K.md](SCALE_TO_500K.md) §3.6.
- **The field sales force.** The agent should hand a territory officer a prioritised
  list: the retailers it could not close, the complaints it escalated, the insights it
  recorded. The AI channel and the human channel working the same base without talking
  to each other is the most likely way this fails commercially.
- **WhatsApp as a follow-up channel.** Order confirmations, read-backs as text, and
  reorder nudges. Far cheaper than a call for the retailers who prefer it, and for some
  segments it may be the better primary channel — which is worth testing rather than
  assuming.
- **Marico's own BI.** Call outcomes, assortment movement and the market-insight table
  belong in the same place as the rest of the commercial reporting, not in a separate
  dashboard.

---

## 7. Sequence

| Horizon | Focus |
|---|---|
| **0–3 months** | Blockers from §2: auth, disclosure, safety review, secrets, operations. Real telephony and Indic speech for one territory. Phrasebooks for the top three languages. |
| **3–6 months** | Pilot measurement against a matched human control ([BUSINESS_IMPACT.md](BUSINESS_IMPACT.md) §7). Conversation evaluation harness. Live OMS integration with reconciliation. Instrumentation for recommendation outcomes. |
| **6–12 months** | Remaining seven languages, reviewed by speakers. Cross-call memory. Catalogue scale-out and fuzzy SKU resolution. Weight calibration against observed acceptance. Territory-level rollout. |
| **12 months +** | Learned ranking with reason codes retained. Best-time-to-call. Churn prediction. WhatsApp as a second channel. National scale per [SCALE_TO_500K.md](SCALE_TO_500K.md). |

---

## 8. The two judgements that matter most

Everything above is work that can be planned. Two things cannot, and they should be
decided deliberately rather than by default.

**How much the agent is allowed to promise.** The prototype's answer is: nothing it
cannot ground in a tool result, and no price at all. That is restrictive, and it will
sometimes cost an order that a human would have closed with a small concession. It is
the right default, because the alternative — an agent that improvises commercially — is
unrecoverable at volume. But it is a commercial decision, not a technical one, and
Marico should make it explicitly.

**How often a retailer is called.** Technically reachable and commercially wise are far
apart here. The retailer relationship is the asset this channel monetises, and
over-calling spends it faster than any order volume replaces it. Frequency caps,
honouring refusals permanently, and measuring retailer sentiment are the guardrails; they
belong in the product from the first pilot, not after the first complaint.
