# 03 — Low-Level Design and Code Structure

## 1. Backend project structure

```text
backend/
  pyproject.toml
  .env.example
  app/
    main.py
    container.py
    api/
      deps.py
      v1/
        router.py
        retailers.py
        products.py
        recommendations.py
        sessions.py
        orders.py
    application/
      dto/
        agent_dto.py
        order_dto.py
        recommendation_dto.py
      ports/
        agent_port.py
        repositories.py
        inventory_port.py
        order_submission_port.py
      services/
        retailer_context_service.py
        recommendation_service.py
        product_catalog_service.py
        inventory_service.py
        conversation_service.py
        order_service.py
        callback_service.py
        escalation_service.py
      orchestration/
        conversation_orchestrator.py
        action_dispatcher.py
        action_registry.py
        reasoning_loop.py
    domain/
      entities/
        retailer.py
        product.py
        purchase_record.py
        inventory_snapshot.py
        conversation.py
        order.py
      value_objects/
        money.py
        quantity.py
        sku.py
      enums/
        conversation_status.py
        order_status.py
        opportunity_type.py
      rules/
        recommendation_rules.py
        order_rules.py
      exceptions.py
    infrastructure/
      db/
        models.py
        session.py
        repositories/
      importers/
        workbook_importer.py
      agents/
        mock_agent.py
        llm_agent.py
        prompts/
      mcp/
        client.py
        server.py
        tool_registry.py
        tools/
      external/
        llm_client.py
        oms_client.py
    tests/
      unit/
      integration/
      scenarios/
```

## 2. Frontend project structure

```text
frontend/
  src/
    app/
      App.tsx
      routes.tsx
    features/
      retailer/
        RetailerSelector.tsx
        retailerApi.ts
      conversation/
        ChatPage.tsx
        MessageList.tsx
        MessageComposer.tsx
        conversationApi.ts
      recommendations/
        RecommendationList.tsx
        RecommendationCard.tsx
      cart/
        DraftOrderPanel.tsx
        OrderConfirmation.tsx
        cartTypes.ts
    shared/
      components/
      api/
        httpClient.ts
      types/
    styles/
```

## 3. Key interfaces

Keep interfaces small and task-oriented. Example Python-style contracts:

```python
from typing import Protocol

class AgentPort(Protocol):
    async def process_turn(self, context: "AgentContext") -> "AgentTurnResult":
        ...

class RetailerRepository(Protocol):
    async def get_by_id(self, retailer_id: str) -> "Retailer | None":
        ...

class ProductRepository(Protocol):
    async def get_by_sku(self, sku_id: str) -> "Product | None":
        ...

class InventoryRepository(Protocol):
    async def get_stock(self, distributor_id: str, sku_id: str) -> "InventorySnapshot | None":
        ...

class OrderRepository(Protocol):
    async def save(self, order: "Order") -> "Order":
        ...
```

Use repository interfaces in application code; concrete PostgreSQL/SQLAlchemy implementations live in infrastructure. PostgreSQL is the prototype database from day one.

## 4. Core services

### RetailerContextService
- Input: `retailer_id`
- Retrieves retailer, preferences, distributor mapping and purchase history.
- Returns a typed `RetailerContext`.
- Enforces DNC eligibility for call initiation.

### RecommendationService
- Input: retailer context and distributor ID.
- Builds replenishment, cross-sell and trade-up candidates.
- Checks inventory through `InventoryService`.
- Returns ranked candidates with reason codes and human-readable explanations.

### ProductCatalogService
- Resolves exact SKU and pack size.
- Supports search by product name, brand, category and pack.
- Returns ambiguity when multiple SKUs match; never guesses pack size.

### InventoryService
- Reads stock for `(distributor_id, sku_id)`.
- Validates requested units against stock and MOQ.
- Exposes stock freshness timestamp.

### OrderService
- Creates and updates a draft cart.
- Validates products, quantities, unit compatibility, MOQ and stock.
- Calculates line totals using distributor billing price.
- Revalidates stock at submission.
- Requires a confirmed retailer action before saving a submitted order.
- Returns an order ID and final status.

### ConversationService / ConversationOrchestrator
- Owns conversation/session lifecycle and the bounded agent reasoning loop.
- Builds context from retailer data, recent messages, current conversation state and the draft order.
- Gives the agent only the MCP tool schemas permitted in the current state.
- Executes requested tools through the MCP client, appends structured results and lets the agent continue reasoning.
- Persists each user/assistant/tool event and updates state through explicit transition methods.
- Never lets the LLM bypass service validation or the order-confirmation gate.

### MCP server/client
- `MCPClient` connects the orchestrator to the Marico MCP server and exposes typed `list_tools` / `call_tool` operations to the application boundary.
- `MaricoMCPServer` registers the allowlisted tool handlers.
- Each handler validates its input and calls exactly one or a small cohesive set of application services.
- Keep MCP SDK types and transport details inside `infrastructure/mcp`; translate to application DTOs at the boundary.
- Do not expose generic SQL, arbitrary Python, filesystem, shell or unrestricted HTTP tools.

## 5. Action registry

Expose only explicit actions to the agent. Suggested initial allowlist:

- `get_retailer_context`
- `get_recommendations`
- `search_products`
- `check_inventory`
- `add_order_item`
- `update_order_item`
- `remove_order_item`
- `get_draft_order`
- `request_order_confirmation`
- `submit_confirmed_order`
- `schedule_callback`
- `create_escalation`

Each action has:
- typed input schema;
- authorization and state preconditions;
- one application-service handler;
- typed result schema;
- deterministic error mapping.

Do not expose arbitrary Python execution, raw SQL, shell commands or generic database tools.

## 6. Design principles

- Single Responsibility: each service owns one business capability.
- Open/Closed: add a new agent provider or repository adapter without rewriting domain rules.
- Liskov Substitution: MockAgent and LLMAgent satisfy the same AgentPort contract.
- Interface Segregation: avoid one giant service/repository interface.
- Dependency Inversion: application/domain depend on ports, not SDKs or database implementations.
- Composition over inheritance: compose services and policies.
- Explicit state transitions: validate transitions rather than mutating status anywhere.
- Typed boundaries: Pydantic DTOs at API edges; domain value objects internally.
- Fail safely: ambiguous SKU, missing inventory or failed submission must not become a successful order.

## 7. Agent reasoning loop

Implement the flow described in `11_AGENT_REASONING_AND_MCP_FLOW.md`. The essential sequence is:

1. Persist the incoming user message.
2. Build a bounded context snapshot (retailer profile, preferences, purchase history summary, conversation history, state and draft order).
3. Ask `AgentPort` for the next turn, supplying only currently permitted MCP tool definitions.
4. If the model returns a final response, validate the state transition, persist it and return.
5. If the model requests tools, validate tool names, schemas, permissions, state preconditions and per-turn iteration limits.
6. Invoke tools via MCP; append their structured results and continue the loop.
7. Stop safely on tool error, timeout, malformed output or iteration limit; never fabricate success.

The orchestrator—not the model—owns the loop and tool execution. The model decides what it needs next; backend code decides whether the requested action is allowed.

## 9. Error handling

Create domain/application errors such as:
- `RetailerNotFound`
- `RetailerNotCallable`
- `ProductNotFound`
- `AmbiguousProduct`
- `InvalidQuantity`
- `MOQNotSatisfied`
- `InsufficientStock`
- `InventoryUnavailable`
- `OrderNotDraft`
- `ConfirmationRequired`
- `OrderSubmissionFailed`

Map them centrally to API error responses. Do not scatter HTTP status codes across domain services.
