# 01 — Product Requirements

## 1. Objective

Create a helpful, natural sales conversation for a General Trade retailer, not an IVR-style order form. The agent should understand retailer needs, use purchase context, recommend relevant products and capture a validated order.

## 2. Users and actors

- **Retailer:** interacts with the agent, asks questions, accepts/rejects recommendations and confirms an order.
- **Sales agent:** conversational interface that communicates naturally and gathers intent.
- **Application backend:** controls state, executes business rules and persists data.
- **Human representative:** receives escalations or follow-up tasks.
- **Distributor/OMS (simulated initially):** source for distributor-specific inventory and destination for confirmed orders.

## 3. MVP scope

### Included
- Simulated outbound call represented by a chat session.
- Retailer selection using synthetic `Retailer_ID`.
- Retailer profile, preferred language, distributor mapping and DNC check.
- Purchase-history context and product catalogue.
- Replenishment, cross-sell and pack-size trade-up recommendations.
- Inventory-aware product suggestions.
- Natural-language chat with optional LLM integration.
- Draft cart with add, update and remove operations.
- Product/pack/SKU resolution and quantity parsing for supported units.
- Stock and MOQ validation.
- Order summary, explicit confirmation and structured order persistence.
- Basic refusal, callback and complaint/escalation outcomes.
- Conversation and order history.

### Explicitly out of scope for the first version
- Real phone calls and telephony provider integration.
- Real distributor OMS integration.
- Production campaign scheduler.
- Multi-region deployment and 5-lakh/day capacity.
- Machine-learned recommender.
- Payment collection, credit checks or invoicing.
- Automatic order placement without retailer confirmation.

## 4. Main user journey

1. Operator selects a synthetic retailer.
2. Backend checks DNC eligibility. If DNC is Yes, do not initiate the conversation.
3. Backend loads retailer profile, preferences, distributor, purchase history and relevant stock.
4. Agent greets retailer in preferred language and asks whether it is a good time to talk.
5. Agent asks how previously purchased products are selling and whether replenishment is needed.
6. Agent may offer a small number of relevant recommendations. Ask permission before a new-product pitch where appropriate.
7. Retailer chooses products and quantities.
8. Backend maintains a draft order and validates product identity and units.
9. At finalization, backend rechecks stock and calculates order value using distributor billing price.
10. Agent reads back the complete order and asks for explicit confirmation.
11. Only after confirmation does backend submit/persist the order.
12. Agent reports success only after the backend returns a confirmed order ID/status.

## 5. Business requirements and guardrails

- Do not infer current retailer shelf stock from distributor-to-retailer purchase history.
- Use purchase history to personalize questions, not to claim that the retailer is out of stock.
- Check the retailer's mapped distributor inventory, not a different distributor's stock.
- Do not recommend an item as immediately orderable if it is unavailable.
- Do not accept quantity above available stock.
- Use `Distributor_Billing_Price_INR` for illustrative order value. MRP is reference information, not the retailer's purchase cost.
- `Typical_Order_Value_INR` is context only, not a hard spending limit.
- Do not call a retailer whose DNC flag is Yes.
- Do not claim an order was submitted unless persistence/OMS confirms success.
- Respect refusal. A callback request creates a callback task; it is not an order.
- Complaints and uncertain cases can be escalated; never claim a human has responded unless the system confirms it.

## 6. Acceptance criteria

- A DNC retailer cannot start a call session through the normal campaign/call flow.
- The agent can retrieve a retailer's last order quantities and days since last order.
- Recommendations are explainable and inventory-aware.
- A product is uniquely identified by SKU, including pack size.
- Unit mismatches or ambiguous product names trigger clarification.
- Draft cart changes do not silently alter a previously submitted order.
- Order submission requires explicit confirmation.
- Stock is revalidated at final submission.
- Order record contains retailer ID, distributor ID, line items, quantities, unit prices, total, status and timestamps.
- Core business tests run with no external LLM/API dependency.

## 7. Challenge alignment

The challenge expects retailer identification, preferred-language adaptation, personalization, product discovery, recommendations, inventory awareness, order capture/validation, explicit confirmation, structured order output and exception handling. The live scenarios include language switching, out-of-stock products, incorrect previous order complaints, quantity changes, boxes versus pieces, and refusal with callback.
