# Business Logic

**Deliverable C.** How the agent decides when to call, what to recommend, how much, when
to cross-sell, and when to hand over to a human.

Every rule below is implemented, every figure is computed from the supplied workbook,
and every decision is explainable: each recommendation carries machine-readable reason
codes, and each tool call is auditable in the console's trace.

---

## 0. The data facts the logic is built on

These were measured from `Marico_Synthetic_Data.xlsx`, not assumed, and three of them
changed the design.

| Finding | Consequence |
|---|---|
| Every one of the 1,000 `Purchase_History` rows satisfies `Order_Date + Days_Since_Last_Order = 2026-11-20`, and all 200 inventory rows are stamped the same day | The dataset's "today" is **2026-11-20**. The system runs two clocks: real time for audit, and `DATA_AS_OF_DATE` for anything about due-ness or stock freshness. Judging this data against the wall clock makes every retailer overdue and every snapshot stale. |
| **494 of 1,000** purchase rows have `days_since_last_order / purchase_frequency_days > 1.50` | An uncapped reorder-due score saturates for half the catalogue and the ranking collapses into noise. The due ramp is capped at 1.50 and decays past it (§2). |
| `MOQ_Units = 1` for all 20 SKUs | MOQ validation cannot be exercised by this data. It is implemented and unit-tested against a synthetic MOQ instead of being faked. |
| Inventory: 141 `Available`, 43 `Low stock` (1–15 units), 16 `Out of stock` | Out-of-stock is a hard filter. Low stock is orderable up to the snapshot figure, and the agent must state the real number. |
| 5 product names span several packs (Parachute Coconut Oil 200 ml / 500 ml / 1 L, Saffola Gold 1 L / 5 L, Saffola Oats 500 g / 1 kg, Livon Serum 50 / 100 ml, Nihar 200 / 500 ml) | SKU resolution returns an ambiguity set and a question. It never guesses a pack. |
| `Cross_Sell_Opportunity` has exactly five values, one of which is "No clear opportunity" (23 of 100 retailers) and one of which — "Saffola Gold replenishment" — is not a cross-sell at all | Parsed into a typed opportunity. "No clear opportunity" produces no pitch: silence is a valid output. |
| Each retailer has exactly 10 of the 20 SKUs in history; all 20 are stocked at all 10 distributors | The 10 unpurchased SKUs are the natural cross-sell pool. No sparsity handling needed. |
| 3 retailers carry `Do_Not_Call` — R001, R025, R082 — and R001 is the retailer in the brief's own illustrative script | DNC is a hard gate. The demo blocks R001 deliberately. |

---

## 1. When to call a retailer

Two separate questions, deliberately kept apart: **may we call** (a gate) and **is it
worth calling now** (a ranking).

### May we call — eligibility, evaluated before anything else

1. **`Do_Not_Call` blocks the call.** Not a warning, not a low score: session creation
   fails with `RETAILER_NOT_CALLABLE`. An override requires a written reason, is stored
   on the session and is audited in `dnc_audit`, and such a session is never counted as
   a normal call.
2. **"Do not call again" is writable, not only readable.** If a retailer says it
   mid-call, `set_do_not_call` flips the flag and the next attempt is blocked. A system
   that can read a preference but not record one would make the same unwanted call
   tomorrow.
3. **The preferred calling window is a soft signal.** Outside it, the call is permitted
   and a warning is surfaced to the operator. Treating it as a hard gate would make 100
   retailers reachable for two hours a day; ignoring it entirely wastes the one piece
   of availability data the retailer gave us.

### Is it worth calling now — the priority score

Computed per retailer from their own history, and shown in the console with its
reasoning:

- **How many lines are due.** Count of SKUs where `days_since_last_order >=
  purchase_frequency_days`, measured against the dataset's as-of date.
- **How many of those are actually orderable** — in stock at *that retailer's* mapped
  distributor. A due line that cannot be supplied is not a reason to call.
- **Value at stake**, from `Typical_Order_Value_INR`.
- **How overdue the worst line is** (`max_due_ratio`).

The console states this in words, including the arguments against calling: *"7 of 10
regularly purchased SKUs are at or past their usual reorder interval and are in stock at
distributor D005; this retailer typically orders Rs 10,512"* — alongside *"Outside this
retailer's preferred calling window (12:00–14:00)."*

At scale this ordering is the entire economics of the channel, and
[SCALE_TO_500K.md](SCALE_TO_500K.md) §3 treats it as such.

---

## 2. What products to recommend

Three candidate kinds, scored separately and never confused:

| Kind | Definition |
|---|---|
| **REPLENISHMENT** | A SKU this retailer already buys, approaching or past its usual reorder interval |
| **TRADE_UP** | A larger pack of a product they already buy (the workbook's "Parachute 200 ml to 500 ml trade-up") |
| **CROSS_SELL** | A product they do not buy, justified either by an explicit opportunity, or — when the workbook names none — by what the rest of the market buys |

### Replenishment scoring

Weights live in a reviewable config file (`app/config/recommendation_weights.yaml`) and
must sum to 1.0:

```
due_score            0.65   = reorder-due ramp  ×  recency confidence
historical_demand    0.25   = average monthly quantity, normalised within the basket
stock_availability   0.10   = available 1.0 / low stock 0.5 / out of stock → filtered
```

The reorder-due ramp maps `due_ratio = days_since_last_order /
purchase_frequency_days` onto 0–1 in bands: below 0.70 scores at most 0.20, 0.70–1.00
at most 0.60, 1.00–1.50 at most 1.00.

**The ramp is capped at 1.50 and confidence decays past it**:
`recency_confidence = 1 / (1 + (due_ratio − 1.50))`. Two reasons, one statistical and
one commercial. Statistically, 494 of 1,000 rows sit above 1.50, so an uncapped score
ties half the catalogue at the top. Commercially, a line untouched for three times its
usual interval is *less* certain, not more: the retailer has probably changed supplier,
stopped stocking it, or changed their own ordering rhythm. Decay lets historical demand
break the tie among overdue lines, which is the behaviour we want.

Crucially the confidence is **multiplicative, not an additive fourth feature**. As an
additive term at 0.15 weight it was too weak to matter, and a line abandoned for 45 days
still outranked one genuinely at its reorder point — the exact failure the decay exists
to prevent. "This is overdue" and "we are no longer sure the old interval applies" are
not independent pieces of evidence; the second qualifies the first.

### Hard rules that no score can override

- **Out of stock at the retailer's own distributor is a filter, not a penalty.** An
  unavailable SKU is never offered as orderable.
- **Low stock is orderable up to the snapshot figure**, and the recommendation carries
  `LOW_STOCK_LIMITED` so the agent flags limited availability rather than discovering it
  at validation.
- **Purchase history never licenses a claim about the retailer's shelf.** It records
  what the distributor billed them, not what has sold through. Reason codes say
  "approaching reorder interval"; they never say "you have run out". The agent asks.
- **Below `min_score_to_offer = 0.25`, stay quiet.** Padding a call with weak
  suggestions is how a sales call becomes an irritation.

### Explainability

Every candidate carries at least one reason code — `REORDER_DUE`, `REORDER_OVERDUE`,
`REORDER_APPROACHING`, `PURCHASE_HISTORY`, `HIGH_HISTORICAL_DEMAND`,
`EXPLICIT_OPPORTUNITY`, `BRAND_AFFINITY`, `CATEGORY_RELEVANCE`,
`NOT_REGULARLY_PURCHASED`, `LARGER_PACK_AVAILABLE`, `IN_STOCK`, `LOW_STOCK_LIMITED` —
plus a templated explanation built from the facts: *"Last ordered 23 pieces 9 days ago;
this retailer reorders roughly every 5 days (due ratio 1.80)."* Both are shown in the
console next to the suggestion.

### Why rules rather than a learned model

The workbook has **no outcome labels**. Nothing in it records whether a recommendation
was ever made, let alone accepted, so there is no target variable. A recommender
"trained" on 1,000 synthetic rows would be these same assumptions laundered through a
regression, with the reasoning hidden instead of printed.

What would have to be collected first is specific: for every suggestion, whether it was
pitched, whether it was accepted, at what quantity, and against what state of the
retailer's shelf. That is an instrumentation problem before it is a modelling one, and
[FUTURE_ROADMAP.md](FUTURE_ROADMAP.md) §5 treats it as the first step towards learned
ranking.

---

## 3. How much to recommend

**The quantity is the retailer's to state. The system's job is to anchor it honestly and
cap it truthfully.**

**The anchor is their own history.** The opening pitch names what they last took and
when — *"9 din pehle 23 liye the"* — which is a factual anchor rather than a target. The
agent does not propose a number the retailer has not asked for.

**"Same as last time" is a number, and it is resolved from the data.** "Pichhli baar
jitna bhej do", "double bhej do", "mahine ka average" are among the commonest things a
retailer says, and each maps to a figure in their own purchase record:
`SAME_AS_LAST → Last_Order_Quantity`, `DOUBLE_LAST → 2 ×`, `MONTHLY_AVERAGE →
Avg_Monthly_Quantity`. The resolved number is then **said back with its source** —
*"Livon Serum 50 ml x 33 piece likh liya — pichhli baar ke jitna"* — because a retailer
agreeing to a quantity they were never told is not agreeing to anything. Where the SKU
has no history, the agent asks; it does not substitute a plausible number.

**A direction without a magnitude is a question, not an estimate.** "Thoda zyada
pichhli baar se" names no quantity. Inferring "last order × 1.25" would be the system
inventing a commitment, so it asks. This is `Call_Scenarios` CS11, and it is a test.

**The cap is real stock, and it is never applied silently.** A quantity above
`Available_Stock_Units` is refused with the true figure and a question: *"Parachute
Coconut Oil 1 litre ke sirf 13 unit available hain abhi. 13 likh dun, ya quantity
badalni hai?"* Quietly trimming 50 to 13 would be the worst available behaviour — the
retailer would expect fifty and receive thirteen.

**Units are converted by declared rule, and the rule is read out.** The workbook's own
README states that Saffola Gold is represented as 1-litre packs, so "10 litres" becomes
ten units of P006 — and the agent says which conversion it applied. "2 boxes" is
*refused*, because no box configuration exists in the data: the agent asks how many
pieces are in a box rather than assuming twelve. That is `Call_Scenarios` CS07, and the
honest answer to a question the data cannot answer.

**Colloquial quantities are parsed, not approximated.** Digits, Devanagari digits,
English and Hindi number words ("do", "paanch", "dus"), dozens and half-dozens
("darjan", "aadha dozen"), and multipliers. A fractional count ("2.5 piece") produces a
question rather than a rounding.

---

## 4. When to cross-sell

Cross-sell is capped, gated and justified, because the fastest way to lose a retailer's
attention is to pitch something they have no reason to want.

**At most one new-product pitch per call** (`max_cross_sell: 1`), at most one trade-up,
at most three suggestions in total.

**And at least one, enforced in code rather than asked for in the prompt.** The ceiling
was never the problem; the floor was. In live testing the agent would take an order,
hear "nahi" to the second replenishment, and go straight to the read-back — the
cross-sell simply never happened, because a full cart and a refusal both make closing
feel like the right move. The instruction to sell one more thing was in the prompt the
whole time and lost every time.

So `ToolPolicy` now withholds `request_order_confirmation` while any ranked product has
not been put to this retailer on this call. The order cannot be read back until the list
has been worked — because the first version of this gate asked only for a cross-sell,
and the agent met that minimum and closed, leaving the two highest-ranked
replenishments unasked. An order agreed to is the middle of the call, not the end of it.
**Three** questions per call, each discharged whatever the retailer answers — a "no" is a complete answer, and a
declined product is struck from the ranked list so it is never raised twice. A message
ceiling lifts the gate on a long call, so it can delay a close but never prevent one.
Which product, and how it is put, remains the model's judgement; *that it is put at
all* is not. This is the floor on assortment penetration that §2 of the Business Impact
assessment prices.

**It must be justified by data, in this order of strength:**

1. **An explicit opportunity** from `Retailer_Preferences.Cross_Sell_Opportunity`,
   parsed into a typed value (weight 0.35). The five values in the workbook are parsed
   exactly; anything unrecognised yields `NONE` rather than a guess. Note that "Saffola
   Gold replenishment" is classified as **REPLENISHMENT, not cross-sell** — the column's
   name does not determine the sales motion.
2. **Brand affinity** — the product's brand appears in `Preferred_Brands` (0.25).
3. **Category relevance** — a category the retailer already transacts in (0.20).
4. **Genuinely new to this retailer** (0.10) and **in stock** (0.10).

**"No clear opportunity" produces no *named* cross-sell** — but it does not mean the
retailer should only ever be sold what they already stock. 23 of 100 carry that value,
and the slate for them was three replenishments: a call that can only re-sell the
existing basket, with no growth in it.

### Discovery: what the market buys that this retailer does not

Each retailer buys 10 of the 20 SKUs, so there is always a pool of ten they do not.
A discovery candidate is scored from facts in the data, not from a guess:

| Feature | Weight | Source |
|---|---|---|
| Peer adoption | 0.45 | Share of the 100 retailers with this SKU in their history |
| Peer demand | 0.25 | Their mean monthly offtake, normalised against the strongest SKU |
| Category relevance | 0.15 | A category this retailer already transacts in |
| Brand affinity | 0.15 | One of their stated preferred brands |

It yields a sentence the retailer can check: *"51 of 100 retailers stock this and move
about 13 units a month; not in this retailer's purchase history."* Deliberately weighted
**below** an explicit opportunity — the workbook naming a specific opportunity is better
evidence than general popularity, and when both exist the named one takes the slot.

**One slot is reserved for something new.** Replenishment scores dominate — half the
book is overdue — so a pure ranking fills all three slots with the existing basket. The
lowest-scoring replenishment gives up its place to the best new product. One slot, not
two: the usual order is still the bulk of the call.

The effect across the book: retailers offered something beyond their own purchase
history went from **45 of 100 to 100 of 100**.

**A refusal of the usual order is not a refusal of everything.** When a retailer turns
down what they already stock, the agent makes exactly one more offer — the product they
do *not* buy — and then accepts their answer. Two attempts in all, enforced in the
orchestrator rather than asked for in the prompt: the offer is recorded, so the second
refusal finds nothing untried and closes the call.

**Once a line is in the order, and before the read-back.** That window is the only
moment a second product can be sold: the order is open, so it can be added to, and the
retailer has already decided to buy something, which is when a suggestion is worth
hearing. Submission ends the call by design — the outcome is recorded by the tool that
placed the order, not asserted by the agent — so a pitch after it would be an offer
nothing could act on. The suggestion names **one** product with its reason, never a
list: a list is a catalogue, and a retailer answers a catalogue with "no". It is made
once per product; a suggestion heard and not taken is one that was declined.

A product merely named in the opening pitch does not count as having been offered. The
pitch reads out three; a retailer who picks one of them has not refused the other two,
and treating the list as three refusals is how a call ends up never cross-selling at
all.

**At the close, as a heads-up rather than an offer.** The closing line may say that a
ranked product is coming due, so the retailer expects it on the next call. It is phrased
as a statement, not a question, because the order is placed and nothing more can be
added to it.

**Never while a read-back is outstanding.** Once the order has been read back and the
agent is waiting for a yes, recommendations are suppressed — in the context builder, not
by instruction. Offering something new mid-confirmation is how an agent talks a retailer
out of an order they had already agreed to. The console shows the same suppression, for
the same reason.

**Never instead of handling what the retailer actually raised.** A complaint, a callback
request or a refusal outranks every pitch (§5).

### A refusal that outlives the call

Everything above is scoped to one call. That was the easy half. The half that decides
whether a retailer takes the next call is what the agent remembers after hanging up.

A session's own lists -- what was offered, what was declined -- die with the session. An
agent built only on those asks the same shopkeeper about the same oats every week, and
nothing makes an automated caller feel automated faster. But the opposite rule is worse
business: a shopkeeper who said no in October because the shelf was full is a different
shopkeeper in January, and never asking again throws away a real sale.

So offers and refusals are written against the **retailer**, not the session
(`retailer_suggestions`, keyed on retailer and SKU, upserted so two tools reporting the
same product in one turn still count once), and a refusal **rests rather than bans**:

| Times refused | Stays out of the ranked list for |
|---|---|
| 1 | 21 days |
| 2 | 60 days |
| 3 or more | 150 days |

One no is a circumstance; three is a preference, and a preference deserves to be
remembered for a season rather than a fortnight. The numbers are pure arithmetic in
`domain/rules/suggestion_memory_rules.py`, not a query, so the business can read them
and argue with them without touching SQL.

Three details carry the intent:

- **Only a refusal rests.** A product offered and bought is free to come round again
  next call -- that is replenishment, which is most of the book.
- **The write is per turn, not at hangup.** A dropped line or a closed tab must not lose
  the refusal the retailer just gave.
- **The agent is never told what was withheld.** The suppressed set is filtered out of
  the briefing in the context builder and surfaced only to the operator's console, with
  the days remaining. A model that can see a resting product is a model that can mention
  it; and a recommendation that silently disappears looks like a bug to whoever is
  reading the screen. "Declined twice, back in 34 days" is a rule. An unexplained gap is
  an accident.

---

## 5. When to escalate to a human

Escalation is not the failure path. For four of the nineteen scenarios it is the
*correct* outcome, and the system is built so that the agent cannot improvise around it.

### Immediate escalation, outranking any sales intent

| Trigger | What happens | Why it cannot be handled |
|---|---|---|
| **Complaint about a previous order** — wrong goods, damage, short delivery | `create_escalation(PREVIOUS_ORDER_COMPLAINT)`, the retailer is told a representative will follow up | The agent cannot verify the delivery, authorise a credit or promise a replacement. It must not say the problem is resolved. |
| **Discount or scheme demand** | `create_escalation(DISCOUNT_REQUEST)` | **There is no tool that accepts a price.** Pricing is not something the agent can get wrong, because it is not something it can do. It quotes `Distributor_Billing_Price_INR` and routes the ask. |
| **"Let me speak to a person"** | `create_escalation(HUMAN_REQUESTED)`, acknowledged without obstruction | A retailer asking for a human has already decided. Arguing is the worst possible response. |
| **Anything the agent cannot ground in a tool result** | Escalation rather than a confident guess | An invented answer on a sales call becomes a commercial dispute later. |

### Other non-order outcomes, each recorded as a result

- **Busy now** → `schedule_callback` with the retailer's stated time, and the agent stops
  selling. Pressing on after "I'm with a customer" costs more than the order is worth.
- **Not interested** → acknowledged once, no second pitch. One rebuttal is sales; two is
  a nuisance call.
- **"Don't call again"** → `set_do_not_call`, audited, no final offer.
- **Stocked up but mentions something useful** — a competitor's scheme, a price in the
  market, a shift in demand → `record_market_insight`. A call that captures one is a
  **successful** call: it is the cheapest competitive intelligence Marico can collect,
  and in a 500,000-call-a-day channel it is a daily national read. This is
  `Call_Scenarios` CS19 and the reason the table exists.
- **Six tool iterations without reaching an answer** → the agent says so truthfully and
  offers a callback. It does not invent a conclusion.

### The three things the agent structurally cannot do

Worth stating plainly, because they are the difference between a demo and something
deployable:

1. **It cannot give itself consent.** Consent is read from the retailer's own words by a
   deterministic rule module, in all ten languages, before the model sees the turn.
   `submit_confirmed_order` is not even offered to the model until that reading comes
   back affirmative and is bound to the order's exact snapshot hash. Change a quantity
   and the hash changes, the consent is void, and the full order is read back again.
2. **It cannot set a price.** No tool, no API field, no request body accepts one.
3. **It cannot assert a state it did not reach.** Four conversation states — awaiting
   confirmation, callback requested, escalation requested, blocked — cannot be proposed
   by the agent at all. Each asserts that something happened, and only the tool that
   makes it happen can set it.
