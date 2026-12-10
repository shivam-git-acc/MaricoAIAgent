# Business Impact Assessment

**Deliverable D.** What this changes commercially, by what mechanism, and what it would
cost.

**A note on the numbers.** This prototype has no live conversion data, so nothing below
is a measured result. What follows is an explicit model: the dataset facts are measured,
the operating assumptions are named and sourced to industry norms, and the arithmetic is
shown so a reviewer can disagree with an input and recompute. Where the honest answer is
"we do not know yet", §7 says so and names the experiment that would settle it.

---

## 1. What the supplied data implies about the channel

Measured from `Marico_Synthetic_Data.xlsx` (100 retailers, 1,000 purchase records):

| Measure | Value |
|---|---|
| Typical order value | mean **Rs 6,336**, median Rs 5,946 (range Rs 1,212 – 17,615) |
| Purchase frequency | mean **17.8 days**, median 16 (range 4 – 33) |
| Implied orders per retailer per year | **≈ 26** |
| Implied annual billing per retailer | mean **Rs 2.11 lakh**, median Rs 1.46 lakh |
| Assortment penetration | **exactly 10 of 20 SKUs** for every one of the 100 retailers — **50%** |
| Retailer mix | 49% Medium, 23% Low, 16% High, 12% Rural/Semi-urban |
| Lines at or past reorder interval | **49.4%** of all purchase rows have a due ratio above 1.50 |

Two of these carry most of the commercial argument.

**Half the catalogue is unsold to every retailer.** Not a long tail — a flat 50% for all
100 outlets. Ten SKUs each that the retailer's own distributor stocks and the retailer
does not buy.

**Half of all lines are substantially overdue.** A due ratio above 1.50 means the line
has gone more than half again past that retailer's own ordering rhythm. Some of that is
deliberate; some of it is a call that was never made.

Both are coverage problems, and coverage is exactly what a channel constrained by human
hours cannot fix.

---

## 2. The mechanism: what actually changes

Six effects, in descending order of confidence.

### 2.1 Coverage — the effect with the least uncertainty

A human telecaller places roughly 50–70 outbound dials a day and holds perhaps 35–45
conversations. That is a hard ceiling set by hours, and it is the reason the other five
effects exist. An agent that costs single-digit rupees per call is not limited by hours
but by telephony concurrency and retailer tolerance.

The consequence is not "the same calls, cheaper". It is **calls that were never
commercially worth a human's time**: the Rs 1,200-order rural outlet, the 33-day-cycle
retailer, the follow-up to a retailer who said "call me Thursday". Marico's own data
shows a 14× spread in typical order value (Rs 1,212 to Rs 17,615); a human roster
rationally concentrates on the top of that range, and the bottom of it goes uncalled.

### 2.2 Retailer engagement — consistency, language, and being remembered

- **Every call opens with the retailer's own history.** Not "would you like to order
  Parachute" but *"9 din pehle 23 piece liye the"*. The retailer's time is respected
  because the agent already knows the answer to the first two questions.
- **Every call is in the retailer's language**, including the nine the dataset lists
  beyond Hindi, without rostering a Malayalam-speaking telecaller in a Kerala territory
  and a Gujarati-speaking one in Gujarat. A mid-call switch costs nothing.
- **Calling windows are honoured.** `Preferred_Calling_Window` is in the data and is
  used; a human roster struggles to honour 100 different two-hour windows.
- **A complaint is captured rather than absorbed.** Every grievance becomes an
  `escalations` row with the retailer's own words. Today a complaint raised to a
  telecaller may travel no further than that call.

### 2.3 Order conversion — three specific leak points closed

Conversion improves not because the agent is more persuasive but because fewer orders
are lost to friction:

1. **Nothing is pitched that cannot be supplied.** Out-of-stock SKUs are filtered
   against the retailer's own mapped distributor *before* the suggestion is made. A
   pitch that ends in "actually that's unavailable" costs the order and the credibility.
2. **Quantity is capped truthfully, never silently.** "Only 13 available — shall I put
   down 13?" converts into a 13-unit order. Silently trimming 50 to 13 converts into a
   delivery dispute and a lost retailer.
3. **The order is read back and confirmed before it is placed.** Order-entry errors —
   wrong pack, wrong quantity, wrong SKU among five Parachute variants — are caught in
   the conversation rather than at delivery.

### 2.4 Average order value — assortment, not pressure

AOV moves through **basket width**, which is where the 50% headroom sits:

- Replenishment lines that are due but would have been forgotten are raised, each with a
  reason the retailer can evaluate.
- **At most one** cross-sell and **one** trade-up per call, each justified by the
  retailer's own preferred brands, categories or the explicit opportunity in their
  record. The cap is deliberate: a four-product pitch to a shopkeeper serving a customer
  converts worse than one well-aimed suggestion, and annoyance is a cost that does not
  appear in this quarter's numbers.
- The trade-up motion the workbook itself flags (Parachute 200 ml → 500 ml, 23 of 100
  retailers) raises value per unit sold without asking the retailer to buy more units.

### 2.5 Assortment penetration — the largest single opportunity

Ten unsold SKUs per retailer, all stocked at their distributor. Moving the average
retailer from 10 SKUs to 11 is a **10% assortment gain** and, at roughly proportional
value, a material increase in annual billing per outlet — achieved by one justified
suggestion per call rather than by a trade scheme.

This is also the effect most likely to be *overstated*, because the data cannot say which
of the ten unsold SKUs a retailer has a real reason to stock. The system's answer is to
require a reason that can be said out loud and checked — an explicit opportunity from the
workbook, a preferred brand, an existing category, or, failing all three, what the rest
of the book actually buys: *"51 of 100 retailers stock this and move about 13 units a
month."*

That last source matters more than it sounds. 23 of 100 retailers carry "No clear
opportunity", and on an earlier build they were offered nothing outside their own
purchase history — their slate was three replenishments, so the call could only re-sell
the basket they already had. Across the whole book, **45 of 100 retailers were ever shown
a product they did not already buy. It is now 100 of 100**, with one slot of the three
reserved for something new. The assortment effect above is only available on calls where
a new SKU is actually named; before, it was unavailable on more than half of them.

### 2.6 Market intelligence — a by-product with real value

`record_market_insight` turns the call that produces no order into one that produces
something. A retailer mentioning a competitor's scheme, a price movement or a demand
shift is recorded against retailer, city and brand. At scale this is a **daily national
read on competitor activity** at essentially zero marginal cost, which no current
telecalling process captures systematically.

---

## 3. Cost per order

### Assumptions, stated so they can be challenged

| Input | Value | Basis |
|---|---|---|
| Telecaller fully loaded cost | Rs 28,000 / month | Typical Indian metro BPO-grade salary plus overhead, 2026 |
| Working days | 22 / month | — |
| Dials per telecaller per day | 60 | Industry norm for outbound trade calling |
| Human order conversion per dial | 40% | Assumption; Marico's own data would replace it |
| AI call duration | 3 minutes | Observed from the prototype's own scripted calls |
| Outbound telephony | Rs 0.50 / min | Indian cloud-telephony outbound rate |
| Speech-to-text (Indic) | Rs 0.40 / min | Indian provider pricing |
| Text-to-speech | Rs 0.30 / min | As above |
| Language model | Rs 1.00 / call | `gemini-2.5-flash`, ~8 turns, prompt caching on the static system prompt |
| Infrastructure and amortised engineering | Rs 0.40 / call | §4 of [SCALE_TO_500K.md](SCALE_TO_500K.md) |
| AI order conversion per connected call | 35% | Set **below** the human assumption on purpose; see §7 |

### The arithmetic

**Human:** Rs 28,000 / 22 days = Rs 1,273 per day. 60 dials = **Rs 21 per dial**. At 40%
conversion → 24 orders → **≈ Rs 53 per order**.

**AI:** 3 min × (0.50 + 0.40 + 0.30) = Rs 3.60, plus Rs 1.00 model, plus Rs 0.40 infra =
**≈ Rs 5 per call**. At 35% conversion → **≈ Rs 14 per order**.

**Roughly a 60–75% reduction in cost per order**, and that holds even with the AI
assumed to convert *worse* than a human.

### What this comparison leaves out, and should not

- **The human team does not disappear.** Escalations, complaints and relationship calls
  still need people. The honest framing is that telecallers move from dialling to
  handling the 10–15% of calls that require judgement — which is also better work.
- **Supervision and QA are new costs.** Conversation review, model-drift monitoring and
  a safety audit of transcripts are ongoing, not one-off.
- **Engineering is a real line item**, not a rounding error, and is sized in
  [SCALE_TO_500K.md](SCALE_TO_500K.md).
- **Telephony rates fall sharply with volume.** At five lakh calls a day the per-minute
  assumptions above are conservative.
- **A badly handled call has a cost that does not appear here.** An annoyed retailer is a
  liability against the distributor relationship, which is why the agent accepts a
  refusal the first time and why "do not call again" is honoured permanently.

---

## 4. Calling productivity

| | Human telecaller | AI agent |
|---|---|---|
| Calls per day | 50–70 dials, 35–45 conversations | Bounded by telephony concurrency, not hours |
| Languages | 1–2 fluently | 10, switchable mid-call |
| Calling windows honoured | Broadly, by roster | Per retailer |
| Personalisation | From memory and notes | Every call, from the full purchase record |
| Variability across teams and markets | High — the brief names this explicitly | None in the business logic; the same rules everywhere |
| Callback discipline | Depends on the individual | A `callback_tasks` row, always |
| Market intelligence captured | Rarely, informally | Every call that produces one |

The variability point deserves emphasis, because it is the one the brief raises itself.
Today, calling productivity and order conversion "vary across teams and markets". In this
design the *business logic* does not vary at all: the same scoring weights, the same
stock rules, the same consent requirement, the same escalation triggers in Kerala as in
Punjab. What varies is conversation quality, and that is centrally measurable and
centrally improvable rather than distributed across a thousand individuals.

---

## 5. Revenue sensitivity, on the supplied base

Per 100 retailers resembling the workbook (mean Rs 2.11 lakh annual billing each,
**Rs 2.1 crore** in total):

| Effect | Mechanism | Illustrative annual effect |
|---|---|---|
| +1 SKU per retailer | Assortment, one justified suggestion per call | +Rs 2.1 crore × ~10% ≈ **+Rs 21 lakh** |
| +2 orders per retailer per year | Coverage: calls that were never worth a human's time | 200 × Rs 6,336 ≈ **+Rs 12.7 lakh** |
| Half the overdue lines recovered | 49.4% of lines are past due; recovering a portion | Material, but genuinely unquantifiable from this data |
| Order-entry errors eliminated | Read-back and stock validation | A cost avoided, not revenue |

These are illustrative arithmetic on an explicit base, not a forecast. The mechanisms
are real and implemented; the magnitudes are assumptions until measured.

---

## 6. What improves that is not a number

- **An auditable record of every commitment.** Each order carries the retailer's actual
  confirming words, a hash of the exact version they agreed to, and a timestamped trail
  of every tool call that produced it. Today, "I never ordered thirty" is unresolvable.
- **A consent and do-not-call posture that holds.** DNC is enforced in code, writable
  from the conversation, and audited. That is a compliance position, and it gets harder
  to maintain manually as call volume rises.
- **A channel that can be improved centrally.** A better explanation, a better
  objection-handling line, a better recommendation weight ships once and applies to
  every call.

---

## 7. What is not proven, and the experiment that would settle it

The one number that decides whether any of this is worth doing is **conversion on a
connected call, against a matched human control**. Nothing in a prototype can establish
it, and the model above deliberately assumes the AI converts *worse* (35% vs 40%) so the
cost case does not depend on winning that argument.

The experiment is small and cheap: **one distributor territory, three weeks, matched
retailer cohorts, random assignment.** Measure conversion per connected call, order
value, lines per order, assortment change, complaint rate and — the one most likely to
be forgotten — **retailer sentiment**, by asking a sample of called retailers whether
they would rather have had a person. The channel's long-run value depends on that answer
more than on the cost per order.

Three risks worth naming before they are discovered in the field:

1. **Retailer acceptance of a machine caller is unknown.** It may vary sharply by
   segment, by age, and by how long the retailer has dealt with a named human.
2. **Speech recognition on code-mixed Indian trade speech in a noisy shop** is the
   hardest technical problem in the system, and the prototype's browser-based path does
   not solve it — see [ARCHITECTURE.md](ARCHITECTURE.md) §7.
3. **A high-volume channel makes a systematic mistake systematically.** The invariants
   in [BUSINESS_LOGIC.md](BUSINESS_LOGIC.md) §5 exist because a wrong quantity at five
   lakh calls a day is not an incident, it is an outage.
