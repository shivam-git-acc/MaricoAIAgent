# Marico AI Sales Agent — Foundation Pack

> Engineering hand-off for building the first working prototype with clean low-level design (LLD), while keeping the codebase extensible for a later high-level design (HLD) and production scale.

## 1. Product goal

Build a conversational AI sales assistant for Marico General Trade (GT) retailers. The first milestone is a **working text-chat prototype** that can:
- identify a retailer from the supplied synthetic data;
- load retailer preferences, purchase history, product catalogue and distributor stock;
- recommend relevant replenishment and cross-sell/upsell candidates;
- understand a retailer's requested products and quantities;
- maintain a draft order;
- validate SKU, unit, MOQ and distributor inventory;
- read back the order and obtain explicit confirmation;
- create a structured order record;
- handle refusal, callback request, complaint and escalation as explicit conversation outcomes.

The first version simulates the phone conversation through a chat UI. Keep the conversation and business logic independent of the UI so a voice/telephony interface can be added later.

## 2. Source-of-truth documents

Read these in order:
1. `docs/01_PRODUCT_REQUIREMENTS.md` — scope, users, use cases and acceptance criteria.
2. `docs/02_ARCHITECTURE.md` — component boundaries and request flow.
3. `docs/03_LLD_CODE_STRUCTURE.md` — package structure, classes, interfaces and design principles.
4. `docs/04_DOMAIN_MODEL.md` — entities, relationships and invariants.
5. `docs/05_API_CONTRACTS.md` — frontend/backend API contracts.
6. `docs/06_RECOMMENDATION_RULES.md` — initial deterministic recommendation logic.
7. `docs/07_CONVERSATION_AND_ORDER_FLOW.md` — conversation states and order lifecycle.
8. `docs/08_DATA_AND_IMPORT.md` — workbook mapping and repository/import design.
9. `docs/09_TESTING_STRATEGY.md` — unit, integration and scenario tests.
10. `docs/10_CONFIGURATION_AND_RUNBOOK.md` — environment variables, setup and run instructions.
11. `docs/11_AGENT_REASONING_AND_MCP_FLOW.md` — agent reasoning loop, tool contracts, control flow and safety gates.

## 3. Initial technology choices

| Layer | Initial choice | Boundary |
|---|---|---|
| Frontend | React + TypeScript + Vite | Chat experience only; no business rules |
| Backend | Python + FastAPI | HTTP API and application orchestration |
| Validation | Pydantic | Request/response and domain boundary validation |
| Persistence | PostgreSQL from the beginning, accessed through SQLAlchemy 2.0 + psycopg | Services depend on repository ports, not SQL or ORM models |
| Data import | pandas/openpyxl or Python Excel reader | Workbook import is an adapter, not the domain model |
| Agent / LLM | Provider-independent AgentPort; MockAgent first, then LLMAgent | LLM is replaceable; API key is server-side only |
| Tool integration | MCP client in the FastAPI agent host + local Marico MCP server | MCP exposes allowlisted tools; domain rules remain in application services |
| Tests | pytest + HTTPX; frontend tests can be added with Vitest | Business rules tested without a live LLM |

These are prototype choices. PostgreSQL is used from the beginning; a single FastAPI process is sufficient for the prototype, while production deployment topology is a later HLD concern.

## 4. Important design decisions

- Use a **modular monolith** initially. Do not create microservices prematurely.
- Keep `domain`, `application`, `infrastructure` and `presentation` concerns separate.
- The LLM interprets language and requests tools through MCP. It does not query the database, edit orders or commit transactions directly. The conversation orchestrator owns the reasoning loop, tool-call limits, state transitions and confirmation gate.
- The backend validates every action and executes it through application services.
- Deterministic business rules decide DNC eligibility, inventory, MOQ, unit conversion, price calculation, order confirmation and persistence.
- The LLM provider is behind an interface. A supplied API key can be configured later without changing business services.
- Never place API keys in frontend code, source control, prompts or logs.
- Recommendation logic starts rule-based and explainable. Do not train a model on the small synthetic dataset.
- `Purchase_History` records retailer purchases from the distributor. It does **not** tell us the retailer's current shelf stock or consumer sell-through. Ask the retailer how products are selling; do not assert stockout.
- `Available_Stock_Units` is a snapshot. Validate stock before order submission and never accept quantities above available stock.
- A retailer with `Do_Not_Call_Flag = Yes` must not be contacted by the calling workflow.
- Use synthetic contact details only. No real outbound calls unless there is an approved, consent-based setup.

## 5. Suggested implementation milestones

### Milestone 1 — working foundation
1. Create the FastAPI project, PostgreSQL connection, SQLAlchemy models, Alembic migration and health endpoint.
2. Import the workbook into normalized PostgreSQL tables.
3. Implement retailer context retrieval and product catalogue lookup.
4. Implement deterministic recommendation, inventory and draft-order services.
5. Implement the AgentPort and deterministic MockAgent.
6. Implement the ConversationOrchestrator and its bounded reasoning/tool loop.
7. Implement the Marico MCP server and MCP client adapter with typed, allowlisted tools.
8. Connect the orchestrator to MCP tools and enforce business rules in application services.
9. Build the React + TypeScript chat UI with retailer selector and conversation panel.
10. Add order summary, explicit confirmation and end-to-end scenario tests.

### Milestone 2 — conversation quality
- Better prompt and structured tool/action extraction.
- Language adaptation using retailer preference and current conversation.
- Complaint, callback and human escalation flows.
- Better quantity parsing and unit conversion.
- Conversation history persistence.

### Milestone 3 — HLD and production readiness
- Harden PostgreSQL with backups, connection pooling, indexes, migrations and operational monitoring.
- Add authentication, authorization, audit events, observability and rate limits.
- Add queue-based campaign execution and worker pools.
- Add telephony, speech-to-text and text-to-speech adapters.
- Add inventory reservation/atomic order submission and OMS integration.
- Design for concurrency, retries, idempotency, regional deployment and the challenge's 5-lakh-outlet/day scale target.

## 6. Definition of done for the first foundation

A developer should be able to:
- run the backend and frontend locally;
- select a synthetic retailer;
- see retailer profile and relevant purchase context;
- request recommendations and see why each candidate was selected;
- chat to add or change products and quantities;
- see a draft cart;
- validate stock and pricing;
- confirm an order explicitly;
- see a persisted order ID and structured order record;
- run automated tests without requiring a paid/live LLM key.

The LLM integration must be optional for local development. Provide a deterministic mock agent so the end-to-end application works before an API key is configured.
