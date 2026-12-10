# 05 — HTTP API Contracts (v1)

Base path: `/api/v1`. JSON request and response bodies. All IDs are opaque strings.

## 1. Retailers

### `GET /retailers?query=...`
Search/select synthetic retailers.

Response:
```json
{
  "items": [
    {
      "retailer_id": "R002",
      "name": "Modern Kirana Store",
      "city": "Lucknow",
      "preferred_language": "Hindi",
      "distributor_id": "D001",
      "do_not_call": false
    }
  ]
}
```

### `GET /retailers/{retailer_id}/context`
Returns profile, preferences and concise purchase context. DNC must be visible to the UI/operator.

## 2. Products

### `GET /products?query=...&brand=...&category=...`
Search catalogue. Return SKU, brand, product name, pack size, category, selling unit, MOQ and billing price.

## 3. Recommendations

### `GET /retailers/{retailer_id}/recommendations`
Optional query: `limit=3`.

Response:
```json
{
  "retailer_id": "R002",
  "recommendations": [
    {
      "sku_id": "P001",
      "product_name": "Parachute Coconut Oil",
      "pack_size": "500 ml",
      "type": "REPLENISHMENT",
      "score": 0.86,
      "reason_codes": ["REORDER_DUE", "PURCHASE_HISTORY"],
      "explanation": "You ordered this SKU previously and its usual reorder interval is approaching.",
      "available_stock_units": 134
    }
  ]
}
```
Scores are ranking values, not probabilities.

## 4. Conversation sessions

### `POST /sessions`
Request:
```json
{ "retailer_id": "R002", "channel": "CHAT" }
```
Response:
```json
{
  "session_id": "session_123",
  "retailer_id": "R002",
  "status": "ACTIVE",
  "language": "Hindi",
  "initial_message": "Namaste! Kya abhi do minute baat kar sakte hain?"
}
```
Reject normal call-session creation for DNC retailers. For a simulated chat, make the operator explicitly choose a test override only if the product owner wants DNC scenarios tested; log it and never represent it as a real call.

### `POST /sessions/{session_id}/messages`
Request:
```json
{ "text": "Parachute 500 ml ke 10 pieces add kar do" }
```
Response:
```json
{
  "message": {
    "speaker": "agent",
    "text": "Bilkul. Main 500 ml ke 10 pieces draft order mein add kar raha hoon."
  },
  "proposed_actions": [],
  "draft_order": {
    "order_id": "draft_123",
    "status": "DRAFT",
    "items": [
      { "sku_id": "P001", "quantity": 10, "unit": "piece" }
    ],
    "subtotal_inr": 1760
  },
  "needs_confirmation": false
}
```

## 5. Draft order operations

### `GET /orders/{order_id}`
Retrieve draft or submitted order.

### `POST /orders/{order_id}/items`
Add an item:
```json
{ "sku_id": "P001", "quantity": 10, "unit": "piece" }
```

### `PATCH /orders/{order_id}/items/{sku_id}`
Update quantity:
```json
{ "quantity": 15, "unit": "piece" }
```

### `DELETE /orders/{order_id}/items/{sku_id}`
Remove an item.

### `POST /orders/{order_id}/validate`
Revalidate all line items against latest inventory and MOQ.
Response includes per-line availability and any required retailer decision. Do not auto-reduce quantities silently.

### `POST /orders/{order_id}/confirm`
Request:
```json
{ "retailer_confirmed": true }
```
Backend must independently verify current state, inventory and explicit confirmation. Do not trust a frontend flag alone if the confirmation was not captured in the conversation/session context.

### `POST /orders/{order_id}/submit`
Submits only an order in a valid confirmed state. Return order ID/status. In the prototype, this can persist to a local `orders` table as a simulated OMS.

## 6. Callbacks and escalations

### `POST /sessions/{session_id}/callbacks`
Request:
```json
{ "requested_time": "2026-12-08T17:00:00+05:30", "note": "Retailer is busy" }
```

### `POST /sessions/{session_id}/escalations`
Request:
```json
{ "reason": "PREVIOUS_ORDER_COMPLAINT", "summary": "Retailer reports incorrect previous delivery." }
```

## 7. API conventions

- Use Pydantic request/response DTOs.
- Return `400` for invalid input, `404` for missing entities, `409` for state/stock conflicts, `422` for schema validation and `500` only for unexpected failures.
- Include stable error codes in response bodies.
- Add pagination to list endpoints before data grows.
- Add request correlation ID and idempotency key to order submission in the later hardening milestone.
- Never expose provider API keys or internal stack traces.
