# Roadmap to 5 Lakh Outlets Called in a Day

**Deliverable B, part two.** What has to change between this prototype and 500,000 calls
a day.

---

## 1. What the number actually demands

500,000 calls a day is not a load-testing exercise. Working it out changes the design.

| Quantity | Working | Result |
|---|---|---|
| Calls per day | given | 500,000 |
| Usable calling hours | Retailers are reachable roughly 09:00–20:00, and the workbook's own calling windows are two hours wide | **~10 hours** |
| Calls per second, averaged | 500,000 ÷ 36,000 s | **~14 / s** |
| Calls per second at peak | Preferred windows cluster in late morning and early evening; assume a 2.5× peak | **~35 / s** |
| Mean call duration | observed in the prototype | ~3 minutes |
| **Concurrent voice sessions at peak** | 35 / s × 180 s | **~6,300** |
| Model turns per day | ~8 turns × 500,000 | **4 million** |
| Speech minutes per day | 3 min × 500,000 × 2 directions | **3 million** |
| Orders per day | at 35% conversion | **175,000** |
| Order rows per day | ~2.5 lines each | **~440,000** |

Three of these are the real constraints, and none of them is the language model:

1. **~6,300 concurrent voice sessions.** This is a telephony and media problem.
2. **3 million speech minutes a day.** This is the dominant cost line and the dominant
   quality risk.
3. **175,000 orders a day landing in the distributor OMS.** This is an integration
   problem, and the one with the most expensive failure mode.

A further non-technical constraint outranks all three: **retailer tolerance.** Five lakh
calls a day across a base of a few million outlets means most retailers are called every
few days. Frequency capping is a first-class feature, not an afterthought (§3).

---

## 2. What the prototype already gets right for scale

Worth naming, because these are the decisions that would be expensive to retrofit:

- **Stateless request handling.** All call state is in PostgreSQL, not in process
  memory. Any instance can serve any turn, so horizontal scaling needs no sticky
  sessions.
- **Ports and adapters at every boundary.** Telephony, speech, model provider, order
  submission and every repository sit behind an interface. Each item in §3 below is an
  adapter swap, not a rewrite.
- **The business layer does not depend on the model.** All nineteen scenarios pass with
  no LLM. At scale this is what lets the model be routed, cached, downgraded or
  rate-limited without the order logic changing behaviour.
- **Money as integer paise, orders as transactions, consent bound to a hash,
  idempotency keys on submission.** The invariants that matter when 175,000 orders a day
  flow through are already enforced rather than assumed.
- **An audit event per tool call.** At 4 million model turns a day, "why did the agent
  say that" has to be answerable from data.

---

## 3. What has to change

### 3.1 Telephony and media — the first and largest build

The prototype is a telecaller console with browser speech. Production needs a **voice
platform**:

- SIP trunking with ~6,300 concurrent channels at peak, across at least two carriers for
  redundancy and for DLT/TRAI compliance diversity.
- A media layer that streams audio bidirectionally with **barge-in** — a retailer must
  be able to interrupt mid-sentence, and an agent that talks over a shopkeeper will be
  hung up on.
- Target **sub-800 ms** turn latency end to end. Beyond roughly a second the retailer
  starts speaking again, and the conversation degrades into collisions. The business
  layer currently answers in 100–170 ms, so the budget belongs almost entirely to
  speech and the model.
- Answering-machine and IVR detection, ring-no-answer handling, and retry policy.
- Carrier-grade call-detail records reconciled against conversation sessions.

In India this is **Exotel, Ozonetel, Knowlarity or Twilio**; at this volume, probably two
of them. The conversation layer does not change: the platform terminates into the same
`SpeechPort` and the same `/sessions/{id}/messages` turn interface.

### 3.2 Speech — the dominant cost and the dominant quality risk

3 million minutes a day makes the browser path untenable and the provider choice
material.

- **Server-side streaming Indic ASR**, trained on code-mixed Indian trade speech, not
  adapted to it. **Sarvam AI** (Saarika) is the strongest fit and, importantly, the only
  route that covers **Odia and Assamese** — ten retailers in a 100-retailer sample, so
  tens of thousands in a national base.
- **Streaming TTS** with low time-to-first-byte (Sarvam Bulbul, or a comparable Indic
  voice). Natural prosody in Hindi matters more to retailer acceptance than model
  sophistication does.
- **A domain lexicon** biasing recognition toward the catalogue: brand names, pack sizes,
  "peti", "darjan", "katta". Generic ASR mis-hears "Parachute" and "paanch" far more
  often than it mis-hears ordinary speech.
- **Noise robustness.** The retailer is in a shop with customers and traffic. This, not
  language understanding, is where real-world accuracy will be lost.
- **Caching the fixed phrases.** Greetings, read-back scaffolding and closing lines are
  templated; synthesising them once per language instead of 500,000 times a day removes a
  meaningful share of the TTS bill.

### 3.3 The model layer

4 million turns a day, which is large but the least structurally difficult part:

- **Prompt caching on the static system prompt and language notes.** They are identical
  across every call; the per-turn variable content is small.
- **Tiered routing.** Most turns are routine — an identity confirmation, a quantity, a
  yes. Route those to the cheapest adequate model and reserve the strongest for
  complaints, ambiguity and objections. The `AgentPort` boundary already makes this a
  policy decision rather than a code change.
- **The deterministic agent as a genuine fallback tier**, not a test double. If a
  provider degrades, calls continue with reduced fluency instead of stopping.
- **Multi-provider**, for the same reason two carriers are needed.
- **Semantic caching of recommendation explanations** per (retailer segment, SKU, reason
  code) rather than regenerating a sentence 500,000 times.

### 3.4 Data layer

- **Partition the hot tables** — `conversation_messages`, `conversation_events`,
  `orders` — by date. Four million event rows a day needs a retention and archival
  policy from day one, not after the first slow query.
- **Read replicas** for the master data that every call reads: products, retailers,
  preferences, inventory snapshots.
- **Cache inventory in Redis** with a short TTL and write-through on each confirmed
  order. Inventory is the hottest read in the system and the one that must never be
  stale when a quantity is validated: the final check at submission stays against the
  authoritative store.
- **Pre-compute the call list nightly.** Recommendation scoring for a national base is a
  batch job, not a per-call computation. Scores become a materialised table the call
  reads.
- **Keep transcripts out of the operational database** beyond a short window. Object
  storage, with the conversation row retaining a pointer.

### 3.5 Orchestration and the calling queue

This is the component the prototype genuinely lacks:

- A **campaign and queue service** that decides who is called, in what order, in which
  window, with what retry policy.
- **Frequency capping** per retailer — hard limits per day and per week, honouring
  `Preferred_Calling_Window` and the retailer's own history of refusals. This matters
  more than throughput: a channel that over-calls destroys the asset it is monetising.
- **Concurrency governors** per carrier, per distributor and per language, so a
  recognition outage in one language does not consume the whole dialler.
- **Backpressure.** When the OMS, the ASR provider or the model degrades, the dialler
  slows down rather than generating 6,300 broken conversations.
- **A kill switch** per campaign, per region and globally, reachable in seconds.

### 3.6 OMS integration

175,000 orders a day into distributor systems, and the failure mode is a real order that
never arrives:

- **Durable queue** (Kafka or SQS) between order confirmation and OMS submission. The
  retailer's consent is committed locally the moment it is given; delivery to the OMS is
  retried.
- **Idempotency throughout.** The prototype already keys submissions on
  `order_id:snapshot_hash`.
- **A dead-letter queue with a human work-list.** An order that cannot be delivered after
  retries becomes someone's task, visible and owned. It must never be silently dropped,
  and the retailer must never have been told it was placed when it was not — which is why
  the prototype reports success only after a committed write.
- **Reconciliation.** Daily, orders placed against orders accepted, per distributor.

### 3.7 Observability and conversation quality at scale

At 500,000 calls a day, quality is a measurement problem:

- **Per-turn tracing** across telephony, ASR, model, tools and TTS, with latency
  attribution. Which component pushed a turn over 800 ms is a question that gets asked
  daily.
- **Automated conversation scoring** on a sample: did the agent read the order back? did
  it state stock it had not looked up? did it pitch twice after a refusal? These are
  checkable from the trace without a human listening.
- **A regression suite that grows.** The nineteen `Call_Scenarios` become hundreds,
  drawn from real transcripts, run against every prompt and model change. This is the
  single highest-leverage investment in conversation quality.
- **Drift alarms.** Clarification rate, escalation rate, refusal rate and mean turns per
  order, tracked per language and per region. A model update that quietly degrades Tamil
  must be visible within hours, not at the next quarterly review.

### 3.8 Compliance, consent and governance

Non-negotiable at this volume, and the fastest route to the channel being shut down if
neglected:

- **TRAI / DLT registration**, headers, and scrubbing against the national DND registry
  on every call, in addition to Marico's own DNC list.
- **Disclosure.** The retailer is told at the start that they are speaking to an
  automated assistant. This is both a regulatory expectation and the right thing to do;
  it also measurably reduces complaints.
- **Recording consent** per state and per language, with recordings stored under a
  defined retention policy.
- **Data residency** in India, with PII minimised in prompts — the prototype already
  sends the model a bounded, disclosure-filtered snapshot rather than the retailer's
  record.
- **An audit trail per order** sufficient to resolve a dispute months later. Already
  built: confirming words, snapshot hash, tool trace.

---

## 4. Phasing, and what each phase costs

| Phase | Scope | Builds | Duration | Team |
|---|---|---|---|---|
| **0** | This prototype | Business layer, 18 tools, 19 scenarios, console | done | — |
| **1 — Pilot** | 1 distributor, ~500 retailers, ~200 calls/day | Real telephony, Indic ASR/TTS, campaign queue v1, OMS sandbox | 8–10 weeks | 3 engineers, 1 product, 1 territory sales lead |
| **2 — Territory** | 1 state, ~50,000 retailers, ~10,000 calls/day | Partitioning, Redis, batch scoring, conversation QA, DLT compliance, dead-letter work-list | 10–12 weeks | 5 engineers, 1 data scientist, 1 compliance |
| **3 — National** | ~5 lakh calls/day | Multi-carrier, multi-provider routing, tiered models, regional isolation, 24×7 on-call | 16–20 weeks | 8–10 engineers, 2 data scientists, dedicated SRE |

**Indicative run-rate at phase 3**, at the per-call economics in
[BUSINESS_IMPACT.md](BUSINESS_IMPACT.md) §3 (~Rs 5 per call, before volume discounts):

- Variable cost: 500,000 × Rs 5 ≈ **Rs 25 lakh a day**, ≈ **Rs 75 crore a year**
- Platform and engineering: **Rs 8–12 crore a year** (team, infrastructure, licences)
- Against **175,000 orders a day** at a mean Rs 6,336 — a channel handling a very large
  share of General Trade billing

At that volume telephony and speech rates are negotiated, not list, so the variable line
should be read as an upper bound. The orders-per-day figure depends entirely on the
conversion assumption, which §7 of [BUSINESS_IMPACT.md](BUSINESS_IMPACT.md) says plainly
is unproven and names the experiment for.

---

## 5. The honest risks at this scale

1. **Retailer fatigue is the real ceiling, not throughput.** Five lakh calls a day is
   technically reachable long before it is commercially wise. Frequency capping,
   honouring refusals, and measuring retailer sentiment are what keep the channel alive.
   The constraint is the relationship, and it is Marico's most valuable asset in General
   Trade.
2. **Speech accuracy in a noisy shop on code-mixed speech** is the hardest unsolved
   technical problem here, and it degrades unevenly — worst in exactly the rural and
   semi-urban outlets (12% of the sample) where incremental coverage is most valuable.
3. **A systematic error becomes systematic at volume.** One wrong unit-conversion rule is
   a bad call in a pilot and a national delivery incident at five lakh. This is why the
   invariants are in code with tests, not in a prompt.
4. **Provider concentration.** Indic ASR of this quality has few suppliers. Multi-provider
   capability is a commercial necessity, not an engineering preference.
5. **Regulatory change.** Automated outbound calling rules in India are actively
   evolving. Disclosure, consent and DND handling should be built to be tightened
   without re-architecting.
6. **The human team must be redeployed, not removed.** Escalations, complaints and
   relationship calls still need people, and the 10–15% of calls that reach them are
   harder than the 100% they handle today. That is a change-management programme, not a
   deployment.
