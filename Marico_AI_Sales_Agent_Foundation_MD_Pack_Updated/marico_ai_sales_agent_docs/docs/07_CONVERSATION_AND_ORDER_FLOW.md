# 07 — Conversation State and Order Lifecycle

## 1. Conversation states

Suggested session states:
- `CREATED`
- `ACTIVE`
- `WAITING_FOR_RETAILER`
- `AWAITING_CLARIFICATION`
- `AWAITING_ORDER_CONFIRMATION`
- `CALLBACK_REQUESTED`
- `ESCALATION_REQUESTED`
- `COMPLETED`
- `CANCELLED`

Use explicit transition functions. Do not let arbitrary message text directly set state.

## 2. Conversation phases

1. **Pre-call eligibility/context:** load retailer, DNC, preferred language, calling window and purchase context.
2. **Opening:** identify the agent/company, greet, ask whether the retailer can talk.
3. **Relationship/check-in:** ask how previously purchased products are selling.
4. **Replenishment:** refer to past purchase facts and ask what quantity is needed.
5. **Optional recommendation:** offer relevant cross-sell/trade-up respectfully; do not overwhelm.
6. **Order capture:** resolve SKU and pack size, parse quantity and unit, update draft.
7. **Validation:** MOQ, unit, stock and price checks.
8. **Read-back:** summarize every line item and total.
9. **Explicit confirmation:** ask whether the retailer authorizes placing the order.
10. **Submission:** persist only after confirmed consent and successful backend validation.
11. **Close:** communicate the actual result; if submission fails, say it was not placed.

## 3. Order states

```text
DRAFT
  |
  v
PENDING_CONFIRMATION
  | retailer explicitly confirms
  v
CONFIRMED
  | backend revalidates stock and submits
  v
SUBMITTED
```

Alternative transitions:
- `DRAFT -> CANCELLED`
- `PENDING_CONFIRMATION -> DRAFT` when retailer changes quantity/items
- `CONFIRMED -> REQUIRES_REVIEW` if stock changes or submission conflict occurs
- `REQUIRES_REVIEW -> PENDING_CONFIRMATION` after updated availability is presented and retailer agrees

A change after read-back invalidates the previous confirmation. Read back and ask again.

## 4. Draft cart behavior

- The draft cart is structured backend state, not inferred from chat transcript alone.
- Every line item uses SKU and canonical selling unit.
- If retailer says “10 litres” but product sells in 1-litre packs, convert only when pack/unit mapping is unambiguous; e.g. 10 litres = 10 one-litre packs. For a 5-litre pack, clarify whether they mean 2 packs or 10 one-litre packs if ambiguity exists.
- “10 boxes” must not be converted to pieces unless box configuration is known.
- A product name with multiple pack sizes requires clarification.
- Submitted orders are separate from the draft cart. Later conversation cannot mutate a submitted order.

## 5. Inventory validation strategy

Prototype:
- Check stock when suggesting/add item where practical.
- Revalidate every line at final submission.
- If availability is lower than requested, present the actual available quantity and ask whether to revise/remove.
- Never silently reduce quantities.
- If the stock snapshot is stale or unavailable, explain that availability cannot currently be confirmed and do not claim order success.

Future production:
- Atomic inventory reservation with TTL or OMS reservation API.
- Idempotent submission to prevent duplicate orders.
- Release reservations on cancellation/expiry.
- Retry only safe/idempotent operations.

## 6. Fast-track optional flow

A later enhancement may allow the retailer to submit an already-agreed portion while continuing the conversation:
- validate stock for that portion;
- read back and get explicit confirmation;
- submit and wait for confirmed order ID;
- keep remaining items in a separate draft;
- never overwrite or merge the submitted order silently.

This is optional. The standard final-confirmation flow should work first.
