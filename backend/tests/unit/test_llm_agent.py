"""The Gemini adapter, tested without a key, a network call or a cent of spend.

The model is replaced by a fake client that records the request it was given and
returns a scripted response. That is enough to assert the things that actually matter
about this layer, all of which are properties of the *request* and of how the response
is interpreted:

* only policy-allowed tools are declared to the model at all;
* the briefing withholds the account before identity is confirmed;
* a language switch is read from the retailer's words, not the model's;
* tool results are replayed as function responses, so the model cannot re-ask;
* a failed, empty or blocked response degrades to the deterministic agent instead of
  leaving a retailer on a silent line.

What is deliberately not tested here is whether Gemini says good Hindi. That is a
conversation-quality judgement, made by running the scenarios against the live model,
not an assertion.
"""

from __future__ import annotations

import datetime as dt
import time
from typing import Any

import pytest

from app.application.ports.agent_port import AgentContext, ToolResult
from app.domain.entities import ConversationMessage
from app.domain.enums import ConversationStatus, Language, Speaker
from app.domain.exceptions import OutOfQuota
from app.infrastructure.agents.llm_agent import (
    _COOLDOWN_CAP_SECONDS,
    GeminiAgent,
    cooldown_for,
    render_briefing,
    to_function_declarations,
)
from app.infrastructure.mcp.tool_registry import registry

NOW = dt.datetime(2026, 11, 20, 11, 0, tzinfo=dt.timezone.utc)


# --- fake client --------------------------------------------------------------


class _FakePart:
    def __init__(self, text: str | None = None, function_call: Any = None) -> None:
        self.text = text
        self.function_call = function_call
        self.thought = False


class _FakeCall:
    def __init__(self, name: str, args: dict[str, Any], call_id: str | None = None) -> None:
        self.name = name
        self.args = args
        self.id = call_id


class _FakeResponse:
    def __init__(self, parts: list[_FakePart], calls: list[_FakeCall] | None = None) -> None:
        calls = calls or []
        candidate = type("C", (), {})()
        candidate.content = type("Ct", (), {})()
        candidate.content.role = "model"
        # The SDK derives ``response.function_calls`` from the candidate's own parts,
        # and the agent replays that content object rather than rebuilding it, so the
        # fake keeps the two in step.
        candidate.content.parts = [
            *parts, *(_FakePart(function_call=call) for call in calls)
        ]
        candidate.finish_reason = "STOP"
        self.candidates = [candidate]
        self.function_calls = calls


class _FakeModels:
    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)
        self.requests: list[dict[str, Any]] = []

    async def generate_content(self, *, model: str, contents: Any, config: Any) -> Any:
        self.requests.append({"model": model, "contents": contents, "config": config})
        answer = self._responses.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class _FakeClient:
    def __init__(self, *responses: Any) -> None:
        self.aio = type("Aio", (), {})()
        self.aio.models = _FakeModels(list(responses))

    @property
    def requests(self) -> list[dict[str, Any]]:
        return self.aio.models.requests


def agent(*responses: Any, **kwargs: Any) -> tuple[GeminiAgent, _FakeClient]:
    """One model, one attempt, unless a test says otherwise.

    The real agent walks a chain of models before giving up. That is its own subject,
    tested below; everywhere else a single model keeps a test about parsing or
    briefings from quietly depending on how many models are in the chain.
    """
    kwargs.setdefault("fallback_models", ())
    client = _FakeClient(*responses)
    return GeminiAgent(api_key="", client=client, attempts=1, **kwargs), client


# --- contexts -----------------------------------------------------------------


def message(content: str, speaker: Speaker = Speaker.RETAILER) -> ConversationMessage:
    return ConversationMessage(
        message_id=f"m{abs(hash(content)) % 10_000}",
        session_id="s1",
        speaker=speaker,
        content=content,
        created_at=NOW,
        language=Language.HINDI,
    )


def context(
    *,
    utterance: str = "haan boliye",
    status: ConversationStatus = ConversationStatus.ACTIVE,
    identity_confirmed: bool = True,
    tools: list[str] | None = None,
    tool_results: list[ToolResult] | None = None,
    **overrides: Any,
) -> AgentContext:
    names = tools if tools is not None else ["get_recommendations", "add_order_item"]
    base: dict[str, Any] = {
        "session_id": "s1",
        "retailer_id": "R043",
        "status": status,
        "active_language": Language.HINDI,
        "preferred_language": Language.HINDI,
        "identity_confirmed": identity_confirmed,
        "retailer_profile": {"outlet_name": "Sai Kirana Store", "city": "Delhi"},
        "purchase_summary": [{
            "sku_id": "P001", "product": "Parachute Coconut Oil 500 ml",
            "average_monthly_quantity_units": 24, "last_order_quantity_units": 12,
            "days_since_last_order": 9, "due_ratio": 1.8, "quantity_trend": "rising",
            "available_stock_units": 134, "stock_status": "Available",
            "selling_unit": "piece",
        }],
        "recommendations": [{
            "sku_id": "P001", "product_name": "Parachute Coconut Oil",
            "display_name": "Parachute Coconut Oil 500 ml", "type": "REPLENISHMENT",
            "reason_codes": ["REORDER_DUE"], "explanation": "9 days since last order",
            "available_stock_units": 134, "stock_status": "Available",
            "unit_price_inr": "Rs 176", "selling_unit": "piece",
        }],
        "draft_order": None,
        "pending_clarification": None,
        "messages": [message(utterance)],
        "allowed_tools": registry.schemas(names),
        "tool_results": tool_results or [],
        "turn_hints": {"as_of_date": "2026-11-20"},
    }
    base.update(overrides)
    return AgentContext(**base)


# --- tool declarations --------------------------------------------------------


def test_every_registry_tool_converts_to_a_declaration() -> None:
    declarations = to_function_declarations(registry.schemas())
    assert len(declarations) == 18
    assert all(declaration.name for declaration in declarations)


def test_a_no_argument_tool_is_declared_with_no_parameters() -> None:
    """Gemini rejects a declaration whose parameter object is empty, so such a tool
    has to be declared with none at all rather than with an empty object."""
    schemas = registry.schemas(["get_draft_order"])
    assert not (schemas[0]["parameters"].get("properties") or {})
    assert to_function_declarations(schemas)[0].parameters is None


def test_enum_and_nested_types_survive_conversion() -> None:
    declaration = to_function_declarations(registry.schemas(["create_escalation"]))[0]
    properties = declaration.parameters.properties
    assert "reason" in properties
    assert properties["reason"].enum, "the escalation reason is a closed set"


def test_an_array_argument_keeps_its_item_type() -> None:
    """``check_inventory`` takes a list of SKU ids. Losing the item type would have
    the model send a bare string and the call fail validation on arrival."""
    declaration = to_function_declarations(registry.schemas(["check_inventory"]))[0]
    sku_ids = declaration.parameters.properties["sku_ids"]
    assert str(sku_ids.type).endswith("ARRAY")
    assert str(sku_ids.items.type).endswith("STRING")


@pytest.mark.parametrize("tool", ["update_order_item", "create_escalation", "end_call"])
def test_required_arguments_are_carried_through(tool: str) -> None:
    declaration = to_function_declarations(registry.schemas([tool]))[0]
    expected = registry.schemas([tool])[0]["parameters"].get("required") or []
    assert list(declaration.parameters.required or []) == list(expected)


# --- what the model is allowed to see -----------------------------------------


async def test_only_allowed_tools_are_declared() -> None:
    """The withheld tool is absent from the request, not merely discouraged in it."""
    gemini, client = agent(_FakeResponse([_FakePart(text="ji boliye")]))
    await gemini.process_turn(context(tools=["get_recommendations"]))

    config = client.requests[0]["config"]
    declared = {d.name for d in config.tools[0].function_declarations}
    assert declared == {"get_recommendations"}
    assert "submit_confirmed_order" not in declared


async def test_the_model_is_free_to_speak_rather_than_call_a_tool() -> None:
    """Mode AUTO, not ANY. ANY forces a function call on every turn, which would leave
    the agent unable to answer a question or close a call -- and the API rejects an
    explicit allowed-names list in any other mode, so the declaration list is the
    allowlist."""
    gemini, client = agent(_FakeResponse([_FakePart(text="ji")]))
    await gemini.process_turn(context())

    calling = client.requests[0]["config"].tool_config.function_calling_config
    assert str(calling.mode).endswith("AUTO")
    assert calling.allowed_function_names in (None, [])


async def test_no_tools_means_no_tool_config_at_all() -> None:
    """The closing pass. With nothing callable the model's only move is to speak."""
    gemini, client = agent(_FakeResponse([_FakePart(text="dhanyavaad")]))
    await gemini.process_turn(context(tools=[]))

    config = client.requests[0]["config"]
    assert config.tools is None
    assert config.tool_config is None


async def test_the_sdk_is_forbidden_from_calling_tools_itself() -> None:
    """Dispatch goes through the policy and the audit log. If the SDK called a
    function on its own, both would be bypassed."""
    gemini, client = agent(_FakeResponse([_FakePart(text="ok")]))
    await gemini.process_turn(context())

    automatic = client.requests[0]["config"].automatic_function_calling
    assert automatic.disable is True


# --- the briefing -------------------------------------------------------------


def test_briefing_withholds_the_account_before_identity_is_confirmed() -> None:
    text = render_briefing(context(
        identity_confirmed=False, purchase_summary=[], recommendations=[],
        status=ConversationStatus.IDENTIFYING,
    ))
    assert "Parachute" not in text
    assert "Confirm who you are speaking to first" in text


def test_briefing_states_the_language_and_the_state() -> None:
    text = render_briefing(context(status=ConversationStatus.AWAITING_ORDER_CONFIRMATION))
    assert "speak in: Hindi" in text
    assert "AWAITING_ORDER_CONFIRMATION" in text


def test_briefing_explains_the_due_ratio_it_shows() -> None:
    """A bare 1.8 means nothing to a model. It has to be told which direction is
    overdue, or it will describe a lapsed line as a recent one."""
    text = render_briefing(context())
    assert "1.8" in text
    assert "above\n1.0 means they are past due" in text or "past due" in text


def test_briefing_never_claims_shelf_stock() -> None:
    text = render_briefing(context())
    assert "distributor billings" in text
    assert "never assert it" in text


def test_briefing_marks_an_unconfirmed_order_as_unconfirmed() -> None:
    order = {
        "status": "DRAFT",
        "items": [{
            "sku_id": "P001", "display_name": "Parachute Coconut Oil 500 ml",
            "quantity_units": 12, "selling_unit": "piece",
            "unit_price_inr": "Rs 176", "line_total_inr": "Rs 2,112",
        }],
        "subtotal_inr": "Rs 2,112",
        "snapshot_hash_short": "a1b2c3d4",
        "has_valid_confirmation": False,
        "readback_lines": ["Parachute Coconut Oil 500 ml: 12 pieces"],
    }
    text = render_briefing(context(draft_order=order))
    assert "not yet agreed to by the retailer" in text
    assert "submit_confirmed_order" not in text


def test_briefing_reports_live_consent_when_it_is_live() -> None:
    order = {
        "status": "PENDING_CONFIRMATION",
        "items": [{
            "sku_id": "P001", "display_name": "Parachute Coconut Oil 500 ml",
            "quantity_units": 12, "selling_unit": "piece",
            "unit_price_inr": "Rs 176", "line_total_inr": "Rs 2,112",
        }],
        "subtotal_inr": "Rs 2,112",
        "has_valid_confirmation": True,
        "readback_lines": ["Parachute Coconut Oil 500 ml: 12 pieces"],
    }
    text = render_briefing(context(draft_order=order))
    assert "agreed to this exact version" in text


def test_briefing_surfaces_a_blocking_validation_failure() -> None:
    order = {
        "status": "DRAFT",
        "items": [{
            "sku_id": "P003", "display_name": "Parachute Coconut Oil 1 litre",
            "quantity_units": 50, "selling_unit": "piece",
            "unit_price_inr": "Rs 328", "line_total_inr": "Rs 16,400",
        }],
        "subtotal_inr": "Rs 16,400",
        "has_valid_confirmation": False,
        "validation": {
            "ok": False,
            "blocking_codes": ["INSUFFICIENT_STOCK"],
            "lines": [{
                "sku_id": "P003", "ok": False, "error_code": "INSUFFICIENT_STOCK",
                "message": "only 13 units available", "available_units": 13,
            }],
        },
    }
    text = render_briefing(context(draft_order=order))
    assert "cannot be placed as it stands" in text
    assert "13" in text


def test_briefing_carries_the_outstanding_question_forward() -> None:
    text = render_briefing(context(
        pending_clarification="500 ml ya 1 litre?",
        status=ConversationStatus.AWAITING_CLARIFICATION,
    ))
    assert "500 ml ya 1 litre?" in text
    assert "Do not ask the question again" in text


def test_briefing_names_the_product_a_bare_quantity_belongs_to() -> None:
    """The retailer who hears "only 13 available" and says "theek hai, 13 kar do" is
    answering about that SKU. Left to infer it, a model picks whatever is in the cart
    and silently changes the wrong line."""
    text = render_briefing(context(turn_hints={
        "answering_your_question": "13 likh dun, ya quantity badalni hai?",
        "question_was_about_sku": "P003",
    }))
    assert "P003" in text
    assert "belongs to P003" in text
    assert "not in the order yet" in text


def test_briefing_explains_which_tools_are_withheld_and_why() -> None:
    text = render_briefing(context(turn_hints={
        "withheld_tools": {
            "submit_confirmed_order": "the retailer has not agreed to a read-back yet",
        },
    }))
    assert "submit_confirmed_order" in text
    assert "has not agreed" in text


# --- the request contents -----------------------------------------------------


async def test_transcript_is_mapped_to_user_and_model_turns() -> None:
    gemini, client = agent(_FakeResponse([_FakePart(text="ji")]))
    await gemini.process_turn(context(messages=[
        message("namaste, Marico se", Speaker.AGENT),
        message("haan boliye"),
    ]))

    contents = client.requests[0]["contents"]
    roles = [item.role for item in contents]
    assert roles[0] == "model"
    assert roles[1] == "user"


async def test_tool_results_are_replayed_as_function_responses() -> None:
    """Within one turn the orchestrator calls back with accumulated results. They go
    back to the model as real function responses, so it can see what it already asked
    for rather than asking again."""
    first = _FakeResponse(
        [], calls=[_FakeCall("get_recommendations", {"limit": 2}, "c1")]
    )
    second = _FakeResponse([_FakePart(text="Parachute 500 ml bhej dun?")])
    gemini, client = agent(first, second)

    opening = await gemini.process_turn(context())
    assert opening.kind == "tool_calls"
    assert opening.tool_calls[0].name == "get_recommendations"

    result = ToolResult(
        call_id="c1", name="get_recommendations", success=True,
        data={"recommendations": []},
    )
    await gemini.process_turn(context(tool_results=[result]))

    contents = client.requests[1]["contents"]
    calls = [
        part.function_call
        for item in contents for part in item.parts
        if getattr(part, "function_call", None)
    ]
    responses = [
        part.function_response
        for item in contents for part in item.parts
        if getattr(part, "function_response", None)
    ]
    assert [call.name for call in calls] == ["get_recommendations"]
    assert calls[0].args == {"limit": 2}, "the arguments it actually sent are replayed"
    assert [response.name for response in responses] == ["get_recommendations"]
    assert responses[0].response == {"ok": True, "result": {"recommendations": []}}


async def test_one_sentence_split_across_parts_is_not_broken_by_a_line_break() -> None:
    """A sentence routinely arrives as several text parts. Joined on a newline it came
    out with a break before the comma, which a console shows and a voice reads."""
    gemini, _ = agent(_FakeResponse([
        _FakePart(text="Namaste ji"), _FakePart(text=", Marico se bol raha hoon.")
    ]))
    result = await gemini.process_turn(context())
    assert result.text == "Namaste ji, Marico se bol raha hoon."


async def test_the_model_turn_is_replayed_verbatim() -> None:
    """Gemini attaches a thought signature to the function-call part it returns and
    requires it back when the call is replayed. The only way to honour that is to send
    the model's own content object, not a part rebuilt from the name and arguments."""
    first = _FakeResponse([], calls=[
        _FakeCall("get_recommendations", {"limit": 2}, "c1"),
        _FakeCall("check_inventory", {"sku_ids": ["P003"]}, "c2"),
    ])
    gemini, client = agent(first, _FakeResponse([_FakePart(text="theek hai")]))

    await gemini.process_turn(context())
    await gemini.process_turn(context(tool_results=[
        ToolResult(call_id="c1", name="get_recommendations", success=True, data={}),
        ToolResult(call_id="c2", name="check_inventory", success=True, data={}),
    ]))

    contents = client.requests[1]["contents"]
    turn = first.candidates[0].content
    assert [item for item in contents if item is turn] == [turn], (
        "the model's own content is sent back, exactly once, for both of its calls"
    )
    responses = [
        part.function_response
        for item in contents for part in item.parts
        if getattr(part, "function_response", None)
    ]
    assert [response.name for response in responses] == [
        "get_recommendations", "check_inventory"
    ]


async def test_results_this_agent_never_asked_for_are_stated_as_text() -> None:
    """A result can arrive from a turn the deterministic agent handled, when this one
    had fallen back. There is no model turn to attach it to and no signature to invent,
    so it is stated as a fact in the briefing rather than faked as a function call."""
    gemini, client = agent(_FakeResponse([_FakePart(text="theek hai")]))
    await gemini.process_turn(context(tool_results=[ToolResult(
        call_id="mock_1", name="check_inventory", success=True,
        data={"available_units": 13},
    )]))

    contents = client.requests[0]["contents"]
    assert not any(
        getattr(part, "function_response", None)
        for item in contents for part in item.parts
    ), "nothing is replayed as a call the model did not make"
    briefing = contents[-1].parts[0].text
    assert "check_inventory" in briefing
    assert "13" in briefing


async def test_a_tool_failure_is_replayed_without_internals() -> None:
    gemini, client = agent(
        _FakeResponse([], calls=[
            _FakeCall("add_order_item", {"sku_id": "P003", "quantity": 50}, "c9")
        ]),
        _FakeResponse([_FakePart(text="ek minute")]),
    )
    await gemini.process_turn(context())
    await gemini.process_turn(context(tool_results=[ToolResult(
        call_id="c9", name="add_order_item", success=False,
        error_code="INSUFFICIENT_STOCK",
        user_safe_message="only 13 units are available",
    )]))

    responses = [
        part.function_response
        for item in client.requests[1]["contents"] for part in item.parts
        if getattr(part, "function_response", None)
    ]
    assert responses[0].response == {
        "ok": False,
        "error_code": "INSUFFICIENT_STOCK",
        "message": "only 13 units are available",
    }


# --- interpreting the response ------------------------------------------------


async def test_function_calls_become_tool_requests() -> None:
    response = _FakeResponse([], calls=[
        _FakeCall("add_order_item", {"product_text": "Parachute 500 ml", "quantity_text": "12 piece"}),
        _FakeCall("check_inventory", {"sku_id": "P006"}),
    ])
    gemini, _ = agent(response)
    result = await gemini.process_turn(context())

    assert result.kind == "tool_calls"
    assert [call.name for call in result.tool_calls] == [
        "add_order_item", "check_inventory"
    ]
    assert len({call.call_id for call in result.tool_calls}) == 2, "ids are distinct"


async def test_text_becomes_a_final_reply() -> None:
    gemini, _ = agent(_FakeResponse([_FakePart(text="  Parachute 12 piece likh liya.  ")]))
    result = await gemini.process_turn(context())

    assert result.kind == "final"
    assert result.text == "Parachute 12 piece likh liya."
    assert result.metadata["provider"] == "gemini"


async def test_a_thought_part_is_not_spoken_to_the_retailer() -> None:
    thinking = _FakePart(text="The retailer wants Parachute.")
    thinking.thought = True
    gemini, _ = agent(_FakeResponse([thinking, _FakePart(text="ji, likh liya.")]))

    result = await gemini.process_turn(context())
    assert result.text == "ji, likh liya."


async def test_a_question_after_an_ambiguity_is_a_clarification() -> None:
    """So the orchestrator records it as outstanding and the agent does not ask twice."""
    gemini, _ = agent(_FakeResponse([_FakePart(text="500 ml ya 1 litre chahiye?")]))
    result = await gemini.process_turn(context(tool_results=[ToolResult(
        call_id="c1", name="add_order_item", success=False,
        error_code="AMBIGUOUS_PRODUCT",
        user_safe_message="which pack of Parachute Coconut Oil?",
    )]))
    assert result.kind == "clarification"


async def test_a_question_after_a_stock_refusal_is_not_a_clarification() -> None:
    """A stock refusal is a fact about the world, not a question the retailer owes an
    answer to, so it must not leave a clarification hanging over the session."""
    gemini, _ = agent(_FakeResponse([_FakePart(text="13 likh dun?")]))
    result = await gemini.process_turn(context(tool_results=[ToolResult(
        call_id="c1", name="add_order_item", success=False,
        error_code="INSUFFICIENT_STOCK", user_safe_message="only 13 available",
    )]))
    assert result.kind == "final"


async def test_the_agent_never_proposes_a_status_itself() -> None:
    """State changes come from tools -- end_call, submit_confirmed_order -- which the
    state machine then validates. A model that could propose COMPLETED directly could
    end a call that recorded no outcome."""
    gemini, _ = agent(_FakeResponse([_FakePart(text="theek hai")]))
    result = await gemini.process_turn(context())
    assert result.proposed_status is None


# --- language -----------------------------------------------------------------


async def test_a_language_request_is_read_from_the_retailers_words() -> None:
    gemini, _ = agent(_FakeResponse([_FakePart(text="sure, in English")]))
    result = await gemini.process_turn(context(
        messages=[message("can you speak in English please")]
    ))
    assert result.language is Language.ENGLISH


async def test_no_switch_is_invented_from_an_english_brand_name() -> None:
    gemini, _ = agent(_FakeResponse([_FakePart(text="ji")]))
    result = await gemini.process_turn(context(
        messages=[message("Saffola Gold ka rate kya hai")]
    ))
    assert result.language is None


# --- degrading rather than failing --------------------------------------------


async def test_an_api_failure_falls_back_to_the_deterministic_agent() -> None:
    gemini, _ = agent(RuntimeError("the socket closed"))
    result = await gemini.process_turn(context())

    assert result.metadata["fallback"] == "mock"
    assert result.metadata["fallback_reason"] == "RuntimeError"
    assert result.kind in {"final", "tool_calls", "clarification"}


@pytest.mark.parametrize(("message", "expected"), [
    ("429 RESOURCE_EXHAUSTED. quota exceeded", "RESOURCE_EXHAUSTED"),
    ("503 UNAVAILABLE. high demand", "UNAVAILABLE"),
    ("400 INVALID_ARGUMENT. bad schema", "INVALID_ARGUMENT"),
    ("403 PERMISSION_DENIED.", "PERMISSION_DENIED"),
    ("404 NOT_FOUND. unknown model", "NOT_FOUND"),
])
async def test_the_reason_for_a_fallback_is_specific(message: str, expected: str) -> None:
    """"ClientError" covers an exhausted quota, a revoked key and a malformed request,
    and those need three different responses from whoever is running the demo. The API's
    own status is what goes in the metadata."""
    gemini, _ = agent(RuntimeError(message))
    result = await gemini.process_turn(context())

    assert result.metadata["fallback_reason"] == expected


async def test_a_timeout_is_named_as_one() -> None:
    gemini, _ = agent(TimeoutError())
    result = await gemini.process_turn(context())
    assert result.metadata["fallback_reason"] == "TIMEOUT"


async def test_an_empty_candidate_falls_back_rather_than_saying_nothing() -> None:
    """A safety block or a truncated candidate leaves a retailer listening to silence.
    Something true and deterministic is better than nothing."""
    gemini, _ = agent(_FakeResponse([]))
    result = await gemini.process_turn(context())

    assert result.metadata["fallback_reason"] == "EMPTY_CANDIDATE"
    assert result.text


async def test_a_retry_recovers_a_single_blip() -> None:
    client = _FakeClient(TimeoutError("read timeout"), _FakeResponse([_FakePart(text="ji")]))
    gemini = GeminiAgent(api_key="", client=client, attempts=2, fallback_models=())

    result = await gemini.process_turn(context())
    assert result.text == "ji"
    assert "fallback" not in result.metadata


async def test_an_overloaded_model_is_retried() -> None:
    """503 UNAVAILABLE is the one that actually happens mid-demo: the model is busy for
    a second. Falling straight back loses the turn to the terse agent for no reason."""
    client = _FakeClient(
        RuntimeError("503 UNAVAILABLE. {'error': {'code': 503}}"),
        _FakeResponse([_FakePart(text="ji, bataiye")]),
    )
    gemini = GeminiAgent(api_key="", client=client, attempts=3, fallback_models=())

    result = await gemini.process_turn(context())
    assert result.text == "ji, bataiye"
    assert "fallback" not in result.metadata


@pytest.mark.parametrize("message", [
    "400 INVALID_ARGUMENT. {'error': {'code': 400}}",
    "403 PERMISSION_DENIED. {'error': {'code': 403}}",
    "429 RESOURCE_EXHAUSTED. {'error': {'code': 429}}",
])
async def test_a_failure_a_retry_cannot_fix_is_not_retried(message: str) -> None:
    """A malformed request fails identically, a revoked key stays revoked, and quota is
    counted per minute. Retrying any of them spends the retailer's patience and, for
    quota, another request against the limit that caused it."""
    client = _FakeClient(
        RuntimeError(message), _FakeResponse([_FakePart(text="never reached")]),
    )
    gemini = GeminiAgent(api_key="", client=client, attempts=3, fallback_models=())

    result = await gemini.process_turn(context())
    assert result.metadata["fallback"] == "mock"
    assert len(client.requests) == 1, "one attempt, not three"


async def test_the_api_key_is_never_put_in_the_request() -> None:
    """Keys go in the client's auth header, never into a prompt or a tool argument."""
    gemini = GeminiAgent(api_key="AIza-secret-key", fallback_models=(), client=_FakeClient(
        _FakeResponse([_FakePart(text="ji")])
    ), attempts=1)
    await gemini.process_turn(context())

    request = gemini._client.requests[0]  # noqa: SLF001 -- asserting on the wire format
    rendered = repr(request["contents"]) + repr(request["config"])
    assert "AIza-secret-key" not in rendered


def test_an_agent_cannot_be_built_without_a_key() -> None:
    with pytest.raises(ValueError, match="API key"):
        GeminiAgent(api_key="")


# --- the model chain ----------------------------------------------------------


def chained(*responses: Any, **kwargs: Any) -> tuple[GeminiAgent, _FakeClient]:
    client = _FakeClient(*responses)
    kwargs.setdefault("fallback_models", ("second-model", "third-model"))
    return GeminiAgent(
        api_key="", client=client, model="first-model", attempts=1, **kwargs
    ), client


async def test_an_overloaded_model_hands_the_turn_to_the_next_model() -> None:
    """503 is one model's capacity, not the API's. On a live call another Gemini a
    second later is far better than the deterministic agent, which does not sound like
    the rest of the conversation."""
    gemini, client = chained(
        RuntimeError("503 UNAVAILABLE. {'error': {'code': 503}}"),
        _FakeResponse([_FakePart(text="ji, bataiye")]),
    )
    result = await gemini.process_turn(context())

    assert result.text == "ji, bataiye"
    assert "fallback" not in result.metadata
    assert [request["model"] for request in client.requests] == [
        "first-model", "second-model"
    ]


async def test_the_metadata_names_the_model_that_actually_answered() -> None:
    gemini, _ = chained(
        RuntimeError("429 RESOURCE_EXHAUSTED. {'error': {'code': 429}}"),
        _FakeResponse([_FakePart(text="ji")]),
    )
    result = await gemini.process_turn(context())

    assert result.metadata["model"] == "second-model"


async def test_a_model_that_says_nothing_usable_hands_on_too() -> None:
    """An empty candidate is this model declining, not an answer."""
    gemini, _ = chained(
        _FakeResponse([]), _FakeResponse([_FakePart(text="ji, boliye")]),
    )
    result = await gemini.process_turn(context())

    assert result.text == "ji, boliye"
    assert "fallback" not in result.metadata


async def test_a_request_we_built_wrong_stops_at_the_first_model() -> None:
    """INVALID_ARGUMENT means our own request is malformed. It fails identically
    everywhere, so walking the chain would only make a bug three times slower."""
    gemini, client = chained(
        RuntimeError("400 INVALID_ARGUMENT. {'error': {'code': 400}}"),
        _FakeResponse([_FakePart(text="never reached")]),
    )
    result = await gemini.process_turn(context())

    assert result.metadata["fallback_reason"].startswith("INVALID_ARGUMENT")
    assert len(client.requests) == 1


async def test_the_deterministic_agent_speaks_only_once_every_model_has_failed() -> None:
    gemini, client = chained(*[
        RuntimeError("503 UNAVAILABLE. {'error': {'code': 503}}") for _ in range(3)
    ])
    result = await gemini.process_turn(context())

    assert result.metadata["fallback"] == "mock"
    assert len(client.requests) == 3, "every model was asked"


async def test_the_closing_line_is_asked_for_again_before_handing_over() -> None:
    """On the closing pass the tools are withdrawn, so a tool call is no answer. The
    last line of a call is worth one plain re-ask rather than a change of voice."""
    gemini, client = chained(
        _FakeResponse([], calls=[_FakeCall("end_call", {}, "c1")]),
        _FakeResponse([_FakePart(text="Order lag gaya ji, dhanyawad.")]),
    )
    result = await gemini.process_turn(context(tools=[]))

    assert result.kind == "final"
    assert result.text == "Order lag gaya ji, dhanyawad."
    assert "fallback" not in result.metadata
    assert "no tools available" in client.requests[1]["contents"][-1].parts[0].text


class TestQuotaCooldown:
    """What a key that has run out of free-tier allowance costs the call.

    A live run exhausted the daily quota mid-session. Every turn afterwards made three
    doomed HTTP round trips -- one per model in the chain -- before the deterministic
    agent took over. On a phone call that is seconds of silence per line, repeated,
    and it buys nothing: the API had already said "retry in 10h46m".
    """

    def test_a_daily_exhaustion_mutes_the_model(self) -> None:
        error = Exception(
            "429 RESOURCE_EXHAUSTED ... {'retryDelay': '38767s'} ..."
        )
        assert cooldown_for(error) > 0

    def test_the_cooldown_is_capped(self) -> None:
        """The API asked for ten hours. A ceiling keeps a misread from muting a model
        for the rest of the process, and quota that returns early gets used."""
        error = Exception("429 RESOURCE_EXHAUSTED {'retryDelay': '38767s'}")
        assert cooldown_for(error) == _COOLDOWN_CAP_SECONDS

    def test_a_per_minute_quota_is_a_short_pause(self) -> None:
        error = Exception("429 RESOURCE_EXHAUSTED {'retryDelay': '21s'}")
        assert 0 < cooldown_for(error) <= 30

    @pytest.mark.parametrize(
        "message",
        ["503 UNAVAILABLE model is overloaded", "DEADLINE_EXCEEDED", "some other error"],
    )
    def test_other_failures_do_not_mute_anything(self, message: str) -> None:
        """Only quota. An overloaded model is worth asking again in a second."""
        assert cooldown_for(Exception(message)) == 0.0

    async def test_the_turn_degrades_at_once_once_every_model_is_muted(self) -> None:
        """No HTTP call at all: the chain is known to be exhausted, so the
        deterministic agent takes the turn immediately."""
        gemini, _ = agent()
        now = time.monotonic()
        for model in gemini.models:
            gemini._muted_until[model] = now + 600

        with pytest.raises(OutOfQuota):
            await gemini._generate(context())


class TestQuotaVisibility:
    """What an operator can see about quota before it runs out mid-call.

    The free tier's binding limit is a daily one, scoped per project per model -- so
    issuing a fresh key changes nothing, and the first sign of trouble is a 429 on the
    call that mattered. The agent therefore counts what it spends and publishes it, so
    the burn rate is readable on /health while a demo is still safe.
    """

    async def test_it_counts_every_request_it_sends(self) -> None:
        gemini, _ = agent(_FakeResponse([_FakePart(text="Haan ji.")]))
        await gemini._generate(context())
        report = {row["model"]: row for row in gemini.quota_report()}
        assert report["gemini-2.5-flash"]["requests_this_process"] == 1

    async def test_it_counts_requests_not_successes(self) -> None:
        """A failed call is spent quota too. Counting answers would under-report the
        thing the provider is actually metering."""
        gemini = GeminiAgent(
            api_key="",
            client=_FakeClient(Exception("503 UNAVAILABLE model is overloaded")),
            attempts=2,
            fallback_models=(),
        )
        with pytest.raises(Exception):  # noqa: B017, PT011
            await gemini._generate(context())
        spent = sum(row["requests_this_process"] for row in gemini.quota_report())
        assert spent == 2

    def test_it_reports_every_model_in_the_chain_before_any_call(self) -> None:
        """Zeroes, not an empty list: the chain is a fact about configuration, and an
        operator needs to see all three names before the first call of a demo."""
        gemini = GeminiAgent(api_key="", client=_FakeClient())
        report = gemini.quota_report()
        assert [row["model"] for row in report] == list(gemini.models)
        assert all(row["requests_this_process"] == 0 for row in report)
        assert [row["preference"] for row in report] == [0, 1, 2]

    def test_a_muted_model_shows_its_remaining_cooldown(self) -> None:
        gemini, _ = agent()
        gemini._muted_until["gemini-2.5-flash"] = time.monotonic() + 600
        row = gemini.quota_report()[0]
        assert row["muted"] is True
        assert 590 <= row["cooldown_seconds_left"] <= 600

    def test_an_expired_cooldown_reads_as_available(self) -> None:
        gemini, _ = agent()
        gemini._muted_until["gemini-2.5-flash"] = time.monotonic() - 1
        row = gemini.quota_report()[0]
        assert row["muted"] is False
        assert row["cooldown_seconds_left"] == 0


class TestTheRankedListCarriesItsCodes:
    """A product the agent can name but cannot identify.

    The ranked list printed display names and no sku_id, while every tool that acts on
    one of those products takes a sku_id. The model filled the gap from memory: it said
    "Saffola Masala Oats", passed P019, and the retailer's order carried Saffola Honey.
    The sentence was right, the line was wrong, and nothing downstream could see it.
    """

    def test_each_ranked_product_shows_its_sku(self) -> None:
        briefing = render_briefing(context(recommendations=[{
            "sku_id": "P011",
            "display_name": "Saffola Masala Oats 40 g",
            "type": "REPLENISHMENT",
            "explanation": "38 days since the last order.",
            "stock_status": "Available",
            "available_stock_units": 115,
        }]))
        assert "P011" in briefing
        assert "Saffola Masala Oats 40 g" in briefing

    def test_the_code_sits_with_the_name_it_belongs_to(self) -> None:
        """Two products, two codes: the pairing has to survive being read."""
        briefing = render_briefing(context(recommendations=[
            {
                "sku_id": "P011", "display_name": "Saffola Masala Oats 40 g",
                "type": "REPLENISHMENT", "stock_status": "Available",
                "available_stock_units": 115,
            },
            {
                "sku_id": "P019", "display_name": "Saffola Honey 500 g",
                "type": "CROSS_SELL", "stock_status": "Available",
                "available_stock_units": 40,
            },
        ]))
        oats = briefing.index("Saffola Masala Oats 40 g")
        honey = briefing.index("Saffola Honey 500 g")
        assert oats < briefing.index("P011") < honey
        assert honey < briefing.index("P019")

    def test_it_says_not_to_type_a_code_from_memory(self) -> None:
        briefing = render_briefing(context(recommendations=[{
            "sku_id": "P011", "display_name": "Saffola Masala Oats 40 g",
            "type": "REPLENISHMENT", "stock_status": "Available",
            "available_stock_units": 115,
        }]))
        assert "never type one from memory" in briefing
