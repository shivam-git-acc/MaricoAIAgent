# 02 — Architecture

## 1. Architecture style

Start with a **modular monolith**: one deployable FastAPI backend with clearly separated modules. This gives clean boundaries and testability without the operational complexity of microservices. Later, high-load modules can be extracted into services based on measured bottlenecks.

## 2. Logical components

```text
React + TypeScript Chat UI
          |
          v
FastAPI API / Agent Host
          |
          v
ConversationOrchestrator ---- Session / Conversation State
    |          |          |
    |          |          +---- RetailerContext + Application Services
    |          |
    |          +---- AgentPort (MockAgent / LLMAgent) <----> LLM Provider
    |
    +---- MCP Client
              |
              v
        Marico MCP Server
              |
       Allowlisted MCP Tools
              |
              v
       Application Services
   (catalogue, recommendations,
    inventory, orders, callbacks,
    escalation, retailer context)
              |
              v
       Repository Interfaces
              |
              v
          PostgreSQL
``**

Supporting adapters:
- Workbook importer → application services/repositories.
- LLM provider adapter → external model API.
- MCP server adapter → exposes selected application capabilities as typed tools.
- MCP client adapter → connects the orchestrator to the MCP server.
- Future telephony adapter → conversation application interface.
- Future OMS adapter → order submission interface.

MCP is a tool-integration protocol, not the agent itself and not a reason to split the prototype into microservices. Keep the MCP server independently runnable, but it may live in the same repository and run locally during development. Use a local transport for development and choose a deployment transport later.

## 3. Responsibility boundaries

### Frontend
- Displays retailer selector, chat messages, recommendation cards and cart/order summary.
- Sends user messages and UI actions to backend.
- Does not calculate recommendation scores, inventory or order totals.
- Does not store LLM secrets.

### Presentation/API layer
- Validates HTTP input/output with Pydantic.
- Authenticates requests when auth is introduced.
- Calls application services.
- Converts application errors to consistent HTTP responses.

### Conversation orchestrator
- Loads session context and conversation state.
- Sends relevant context to the agent.
- Receives structured intent/action proposals.
- Validates and dispatches allowed actions.
- Adds tool results back into conversation context.
- Produces a response and updates session state.
- Does not contain SQL queries or product-specific business calculations.

### Agent adapter
- `MockAgent` for deterministic development/testing.
- `LLMAgent` for model-backed language understanding, tool selection and response generation.
- Both implement the same `AgentPort` interface.
- The model may request only tools exposed to it for the current turn.
- LLM output and tool arguments are untrusted input. Validate them before execution.

### MCP client and server
- The MCP client is called by the orchestrator; the model does not connect to MCP directly.
- The MCP server exposes a small allowlist of typed tools that delegate to application services.
- MCP tool handlers must not contain duplicate business logic or issue ad hoc SQL.
- Tool results are structured, bounded and safe to return to the model.
- MCP SDK imports stay in `infrastructure/mcp`; domain and application layers depend on ports, not MCP SDK types.

### Application services
- `RetailerContextService`
- `RecommendationService`
- `ProductCatalogService`
- `InventoryService`
- `OrderService`
- `CallbackService`
- `EscalationService`
- `ConversationService`

### Domain layer
Contains business entities, value objects, rules and domain errors. Must not import FastAPI, SQLAlchemy, pandas or a particular LLM SDK.

### Infrastructure layer
Implements repositories, database access, workbook import, LLM provider client and future external integrations.

## 4. Request flow: a chat message

1. React sends `POST /api/v1/sessions/{session_id}/messages`.
2. API validates request and calls `ConversationService.handle_message`.
3. Orchestrator loads session, retailer context and recent history.
4. Orchestrator supplies the agent with conversation history, retailer context, current state and the allowed MCP tool schemas.
5. Agent returns either a user-facing response or one/more structured tool requests.
6. Orchestrator checks iteration limits, tool allowlist, session state and authorization, then invokes the MCP client.
7. MCP server validates tool input and delegates to the relevant application service; service/domain rules validate the actual business operation.
8. Tool results are appended to the model context; the agent reasons again and either requests another permitted tool or responds.
9. Orchestrator persists messages/state and returns response, recommendations and current draft order.
9. UI renders the response and updated state.

The LLM never receives raw database credentials and never directly calls a database or writes an order. An order can be submitted only through a backend confirmation workflow after explicit retailer confirmation; the model cannot bypass that gate.

## 5. Dependency direction

Use dependency inversion:
- API depends on application interfaces.
- Application depends on domain and repository/service ports.
- Infrastructure implements ports.
- Domain depends on no outer layer.

Composition root (`app/main.py` or `app/container.py`) wires concrete implementations.

## 6. Future HLD evolution

Do not implement these now, but keep boundaries ready for:
- campaign scheduler and outbound call queue;
- worker pools and concurrency limits;
- telephony, streaming STT/TTS and interruption handling;
- distributed cache;
- message broker for asynchronous calls/callbacks;
- OMS integration with idempotency and retry policies;
- stock reservation/atomic inventory updates;
- observability, audit, secrets management and multi-tenant authorization;
- horizontally scalable conversation workers.

The challenge mentions a scale target of 5 lakh outlets/day. Treat that as a later capacity-design exercise, not an MVP promise.
