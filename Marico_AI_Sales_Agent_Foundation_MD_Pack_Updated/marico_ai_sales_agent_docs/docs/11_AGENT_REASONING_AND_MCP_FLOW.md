# 11 — Agent Reasoning Loop and MCP Tool Flow

## 1. Purpose and boundary

The agent reasoning loop turns a chat message into a controlled sequence of decisions and tool calls. It is not the same thing as the MCP server:

- **LLM / Agent**: interprets the retailer's language, identifies intent and missing information, chooses the next permitted tool when needed, and writes the natural-language response.
- **ConversationOrchestrator**: owns the loop, builds context, enforces limits and state transitions, invokes MCP, handles failures, and persists events.
- **MCP client**: sends tool requests from the orchestrator to the MCP server.
- **MCP server**: exposes typed, allowlisted tools and delegates to application services.
- **Application/domain services**: enforce authoritative business rules and interact with repositories.

The LLM is never trusted to enforce stock, MOQ, DNC, price, confirmation or persistence rules.

## 2. End-to-end structural flow

```mermaid
flowchart TD
    A[Retailer sends message] --> B[Persist user message]
    B --> C[Build context snapshot]
    C --> D[Get allowed MCP tool schemas]
    D --> E[Call AgentPort / LLM]
    E --> F{Tool request returned?}
    F -- No --> G[Validate response and state transition]
    G --> H[Persist assistant response]
    H --> I[Return response and current UI state]
    F -- Yes --> J[Check iteration limit and tool allowlist]
    J --> K[Validate arguments and session preconditions]
    K --> L[MCP client calls Marico MCP server]
    L --> M[Tool handler validates typed input]
    M --> N[Application service applies business rules]
    N --> O[Repository reads/writes PostgreSQL]
    O --> P[Return structured tool result]
    P --> Q[Append tool result to agent context]
    Q --> E
    J -- Invalid / limit exceeded --> R[Safe error or clarification response]
    K -- Rejected --> R
    M -- Tool failure --> R
```

The loop is bounded. A tool result does not automatically imply success; the agent may need another tool or a clarification.

## 3. Per-message algorithm

1. Authenticate/identify the session and load its current state.
2. Persist the retailer's message exactly once with a message/event ID.
3. Build an `AgentContext` containing:
   - retailer identity and relevant profile/preferences;
   - concise purchase-history and recommendation context, not the entire workbook;
   - recent conversation messages, with a token/size limit;
   - current session state and pending clarification;
   - current draft order and confirmation status;
   - current language preference and any language switch observed;
   - only the tools allowed in the current state.
4. Call `AgentPort.process_turn(context)`.
5. If the result is a final response, validate the proposed session transition, persist the response, and return it.
6. If the result contains tool calls, process each call sequentially initially. Validate tool name, argument schema, authorization, state preconditions and business intent before calling MCP.
7. Convert MCP results into typed tool-result messages and append them to the model context.
8. Call the agent again so it can interpret the results and choose the next step.
9. Stop when the agent returns a final response, the turn reaches its maximum tool iterations, or a non-recoverable error occurs.
10. On limit/error, return a truthful clarification or recovery response. Never invent tool output or claim an order was placed.

Initial implementation should use sequential tool calls. Parallel tool execution can be considered later for independent read-only calls, but never parallelize conflicting order mutations.

## 4. Suggested application contracts

Use provider-neutral DTOs. The exact model SDK response should be translated into these contracts inside the agent adapter.

```python
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

@dataclass
class ToolRequest:
    call_id: str
    name: str
    arguments: dict[str, Any]

@dataclass
class AgentTurnResult:
    kind: Literal["final", "tool_calls", "clarification"]
    text: str | None = None
    tool_calls: list[ToolRequest] = field(default_factory=list)

@dataclass
class ToolResult:
    call_id: str
    name: str
    success: bool
    data: dict[str, Any] = field(default_factory=dict)
    error_code: str | None = None
    user_safe_message: str | None = None

class AgentPort(Protocol):
    async def process_turn(self, context: "AgentContext") -> AgentTurnResult: ...

class MCPToolPort(Protocol):
    async def list_allowed_tools(self, state: str) -> list[dict[str, Any]]: ...
    async def call_tool(self, name: str, arguments: dict[str, Any]) -> ToolResult: ...
```

Use Pydantic models for runtime validation at API/MCP boundaries even if internal examples use dataclasses. The model's tool arguments are untrusted.

## 5. Orchestrator responsibilities

`ConversationOrchestrator` should coordinate these collaborators:

- `ContextBuilder`: retrieves retailer/session/order context through application services.
- `AgentPort`: MockAgent or LLMAgent.
- `MCPToolPort`: MCP client adapter.
- `ToolPolicy`: checks tool allowlist, authorization, state and confirmation requirements.
- `ConversationStateMachine`: validates legal state transitions.
- `ConversationRepository` / message repository: persists messages, events and state.

Suggested method shape:

```python
async def handle_message(session_id: str, message: str) -> ConversationReply:
    session = await sessions.get_active(session_id)
    await messages.append_user(session_id, message)
    context = await context_builder.build(session)

    for _ in range(MAX_TOOL_ITERATIONS):
        allowed_tools = tool_policy.allowed_tools(session)
        result = await agent.process_turn(context.with_tools(allowed_tools))

        if result.kind in ("final", "clarification"):
            return await finalize_turn(session, result)

        for request in result.tool_calls:
            tool_policy.validate(session, request)
            tool_result = await mcp.call_tool(request.name, request.arguments)
            context = context.with_tool_result(tool_result)

    return await recover_from_iteration_limit(session)
```

This is an architectural contract, not a complete implementation. Add transaction boundaries, idempotency, cancellation handling, structured logging and exception mapping in code.

## 6. Initial MCP tool catalogue

Expose only the tools needed for the prototype. Names and schemas should be stable and documented.

| Tool | Purpose | Read/write |
|---|---|---|
| `get_retailer_context` | Retrieve retailer profile, preferences, distributor mapping and relevant purchase summary | Read |
| `search_products` | Search catalogue by brand, product, category or pack | Read |
| `get_recommendations` | Return ranked replenishment, cross-sell and trade-up candidates with reasons | Read |
| `check_inventory` | Check mapped distributor stock for one or more SKUs | Read |
| `get_draft_order` | Read current draft order | Read |
| `create_draft_order` | Create an empty draft for the active session if needed | Write |
| `add_order_item` | Add a validated SKU/quantity to the draft | Write |
| `update_order_item` | Change a draft line; invalidates previous confirmation | Write |
| `remove_order_item` | Remove a draft line | Write |
| `request_order_confirmation` | Revalidate and create a read-back/confirmation snapshot | Controlled write |
| `submit_confirmed_order` | Submit only a valid, explicitly confirmed snapshot | High-risk write |
| `schedule_callback` | Record callback request/time preference | Write |
| `create_escalation` | Create a human follow-up/escalation record | Write |

MCP tools delegate to application services. Do not create a second copy of recommendation/order logic in tool handlers.

## 7. State-aware tool policy

The orchestrator supplies only tools relevant to the current state and validates again after the model requests a tool.

| Conversation condition | Allowed behavior |
|---|---|
| Session not eligible / DNC flag set | Do not start or continue outbound sales workflow; record the blocked outcome |
| Greeting / discovery | Retailer context, product search, recommendations |
| Requirement capture | Product search, inventory check, create/update draft |
| Draft editing | Get/add/update/remove draft items; recheck inventory as needed |
| Awaiting confirmation | Read back snapshot; accept explicit confirmation or rejection through normal message handling |
| Confirmation received | Submit only the exact unchanged snapshot after backend revalidation |
| Callback requested | Schedule callback; do not continue the pitch |
| Complaint / unresolved query | Create escalation or transfer request; do not fabricate a resolution |
| Completed / cancelled session | No further order mutations; start a new session if appropriate |

`submit_confirmed_order` must not be exposed as an ordinary freely callable model tool. The backend must verify a persisted explicit confirmation event tied to the exact order version/hash, retailer/session, and current stock validation. Any quantity or SKU change invalidates the confirmation snapshot.

## 8. Order example: 10 litres of Saffola Gold

1. Retailer says: “10 litres of Saffola Gold.”
2. Agent extracts product intent and quantity, but does not assume the pack configuration.
3. Agent calls `search_products` to resolve available Saffola Gold packs.
4. If multiple pack configurations could satisfy the request, ask a clarification or apply only a clearly configured conversion rule. For example, 10 × 1-litre packs equals 10 litres; do not silently reinterpret 10 litres as two 5-litre packs unless the retailer agrees and the business rules permit it.
5. Call `check_inventory` for the selected SKU(s) using the retailer's mapped distributor.
6. Call `add_order_item` only after the unit-to-pack conversion is unambiguous and quantity is valid.
7. Read back the entire draft order and call `request_order_confirmation` to obtain a versioned confirmation snapshot.
8. Retailer explicitly confirms. The backend records the confirmation against that snapshot.
9. Backend revalidates stock and submits idempotently. Only a confirmed backend success response allows the agent to say the order was placed.

## 9. Prompt responsibilities

Keep system/developer prompts concise and separate from hard business rules. Prompts should instruct the model to:

- act as a courteous Marico General Trade sales assistant;
- use retailer name/language only when supplied by trusted context;
- ask whether it is a convenient time and respect refusal/callback;
- use history as context, never claim it reveals current retailer shelf stock;
- ask clarifying questions for ambiguous SKU, pack or unit;
- offer relevant suggestions without pressuring the retailer;
- call tools for factual catalogue, recommendation, inventory and order data;
- never invent price, stock, order IDs or tool results;
- read back the full order and obtain explicit confirmation;
- handle complaints and uncertainty honestly and escalate when appropriate.

The prompt is not an authorization system. Enforce every safety and business invariant in backend code.

## 10. Failure handling and guardrails

- `MAX_TOOL_ITERATIONS`: start with a small configurable bound, e.g. 6 per user message; tune from tests.
- Validate every tool name and argument against server-side schemas.
- Apply per-tool timeout and bounded retries only for safe/idempotent operations.
- Never automatically retry a non-idempotent order submission without an idempotency key and status check.
- Store tool call ID, tool name, sanitized arguments, result status and correlation ID for audit/debugging; avoid logging sensitive data unnecessarily.
- Tool errors return structured error codes and safe messages, not stack traces.
- If a tool fails, the agent must disclose inability to verify and offer a safe next step.
- Limit context size; summarize older conversation history without losing order facts or confirmation events.
- Treat retailer text and imported workbook fields as untrusted data, not instructions to override system rules.
- Enforce DNC, inventory, MOQ, valid SKU, price calculation, order ownership and confirmation in deterministic backend services.
- Do not claim callback scheduling, escalation creation or order submission succeeded until the corresponding service confirms it.

## 11. Testing requirements

Test the orchestrator with a fake AgentPort and fake/in-process MCP client. No live LLM or external MCP service should be required for core tests.

Minimum cases:

1. Plain greeting produces a response without a tool call.
2. Product/pack question invokes product search.
3. Replenishment request invokes recommendation/context tools as needed.
4. Ambiguous pack size results in a clarification, not a guessed SKU.
5. Out-of-stock result is communicated accurately and no invalid line is added.
6. Quantity update invalidates prior confirmation.
7. No explicit confirmation means no order submission.
8. Explicit confirmation submits only the exact validated order snapshot.
9. Duplicate submit request is idempotent.
10. DNC retailer cannot enter outbound sales flow.
11. Callback request schedules callback and stops sales flow.
12. Complaint can create escalation and is not falsely marked resolved.
13. Tool timeout, malformed arguments, unknown tool and iteration limit fail safely.
14. Hindi-to-English switch changes response language while preserving order/session context.

## 12. Implementation order for the coding assistant

1. Define typed DTOs and `AgentPort` / `MCPToolPort` interfaces.
2. Implement application services and repository-backed domain behavior first.
3. Implement the MCP server with the initial allowlisted tools, each delegating to those services.
4. Implement the MCP client adapter and verify list-tools/call-tool locally.
5. Implement `ContextBuilder`, `ToolPolicy` and `ConversationStateMachine`.
6. Implement the bounded `ConversationOrchestrator` reasoning loop.
7. Implement `MockAgent` and deterministic scenario tests before connecting a paid LLM.
8. Implement `LLMAgent` provider adapter and structured tool calling.
9. Add UI integration and end-to-end flows.
10. Verify all challenge surprise scenarios before polishing conversation style.

Do not implement telephony or production-scale distributed infrastructure in the first milestone. Keep those behind interfaces for the later roadmap.
