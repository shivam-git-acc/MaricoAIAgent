# 09 — Testing Strategy

## 1. Testing layers

### Unit tests
Test pure domain rules and services with fake repositories:
- reorder due ratio and ranking;
- opportunity type classification;
- DNC eligibility;
- SKU and pack resolution;
- quantity/unit conversion;
- MOQ and stock validation;
- order total calculation;
- order state transitions;
- confirmation requirement.

### Integration tests
Test FastAPI endpoints with a temporary PostgreSQL test database/schema:
- retailer context;
- product search;
- recommendations;
- session creation and message flow;
- add/update/remove draft items;
- final validation and submission;
- callbacks and escalations.

### Scenario tests
Use `Call_Scenarios` sheet as test cases. Do not hardcode one branch per scenario; test reusable capabilities.

## 2. Minimum scenario matrix

| Scenario | Expected behavior |
|---|---|
| Interested retailer | Capture SKU/quantity, validate, read back, confirm and submit |
| Busy retailer | Stop sales pitch and create callback task |
| DNC retailer | Block normal call initiation |
| Out-of-stock SKU | Explain unavailable stock and offer alternatives only if relevant |
| Ambiguous product/pack | Ask clarification; do not guess |
| Quantity changed mid-conversation | Update draft and invalidate previous confirmation |
| Boxes vs pieces | Ask for pack configuration if not defined |
| Language switch | Follow retailer's language preference/current request |
| Previous-order complaint | Acknowledge, retrieve available context and escalate if needed |
| Refusal | Respect refusal; do not keep pushing |
| Callback request | Record requested time and callback task; no order |
| Inventory changes at finalization | Present new availability and ask retailer to revise |

## 3. Critical negative tests

- LLM proposes `submit_order` without confirmation → reject.
- LLM proposes unknown action → reject.
- Retailer asks for quantity greater than stock → reject/ask revision.
- Retailer DNC flag is Yes → normal call creation rejected.
- Product name maps to multiple pack sizes → clarification required.
- Inventory lookup fails → do not claim stock is available.
- Order persistence fails → do not tell retailer order succeeded.
- Duplicate submit request → idempotency prevents duplicate order when implemented.
- Changing a submitted order through draft endpoint → reject.

## 4. Test doubles

- `FakeAgent` / `MockAgent` for deterministic conversation tests.
- In-memory/fake repositories for domain tests.
- Temporary PostgreSQL test database/schema for API integration tests.
- Stub LLM HTTP client for adapter tests. Never require a live paid API in the test suite.
