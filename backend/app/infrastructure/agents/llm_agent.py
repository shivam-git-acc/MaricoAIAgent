"""The Gemini-backed agent.

This is the only file in the codebase that knows a language model exists. It receives
an ``AgentContext`` -- already bounded, already disclosure-filtered, already carrying
the exact list of tools the policy permits this turn -- and returns either tool calls
or something to say. It cannot reach a repository, a service or the database, and it is
handed no credentials beyond its own.

Three deliberate restrictions on what the model is allowed to influence:

* **Tools.** Only ``context.allowed_tools`` is declared to it. A tool the policy
  withheld is not merely discouraged in the prompt, it is absent from the request, and
  the orchestrator refuses it a second time on dispatch if the model names it anyway.
* **Consent.** ``submit_confirmed_order`` appears only after the orchestrator has read
  agreement from the retailer's own words and bound it to a snapshot hash. The model
  has no way to assert consent.
* **Language.** A switch is decided from what the retailer said, by the same
  deterministic reader the mock agent uses, not from the model's impression of it.

And one deliberate concession to reality: if the API is slow, rate-limited or down, the
turn falls back to the deterministic agent rather than failing. A telecaller that stops
mid-call because a third party had an outage is not a telecaller. The fallback is
reported in the turn metadata, so it is visible rather than silent.

The API key is read from settings by the composition root, kept on this instance, and
never logged, echoed into a prompt, returned in a response or sent anywhere but Google.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.application.ports.agent_port import (
    AgentContext,
    AgentPort,
    AgentTurnResult,
    ToolRequest,
    ToolResult,
)
from app.domain.enums import Language, Speaker
from app.domain.exceptions import OutOfQuota
from app.domain.rules.intent_rules import detect_intents
from app.infrastructure.agents.mock_agent import MockAgent

logger = logging.getLogger("marico.agent.gemini")

PROMPT_DIR = Path(__file__).parent / "prompts"

# Error codes that mean "the retailer has to tell us something more". When the last
# tool failed with one of these, the agent's reply is a question, and the orchestrator
# records it as an outstanding clarification so it is not asked twice.
_CLARIFYING_CODES = frozenset({
    "AMBIGUOUS_PRODUCT",
    "AMBIGUOUS_QUANTITY",
    "UNDEFINED_UNIT_CONVERSION",
    "INVALID_QUANTITY",
    "MULTIPLE_QUANTITIES_STATED",
})

# How many issued tool calls to remember, so the model turn that asked for each one can
# be replayed verbatim alongside its result. A turn makes at most MAX_TOOL_ITERATIONS
# rounds, so this is generous; it is bounded only to stop a long-running process growing
# a map it never reads from again.
_CALL_MEMORY = 512


@lru_cache(maxsize=4)
def load_prompt(name: str) -> str:
    """Prompts live in .md files, not in string literals.

    Keeping them as files means they can be diffed, reviewed and edited by someone who
    does not read Python -- which, for the part of the system that decides how the
    agent speaks to a shopkeeper, is the point.
    """
    return (PROMPT_DIR / f"{name}.md").read_text(encoding="utf-8").strip()


def system_instruction() -> str:
    return f"{load_prompt('system_prompt')}\n\n---\n\n{load_prompt('language_notes')}"


# --- JSON Schema -> Gemini Schema --------------------------------------------
# The tool registry publishes ordinary JSON Schema, because that is what the MCP
# protocol speaks. Gemini wants its own Schema object and silently ignores keywords it
# does not model, so the conversion is explicit and narrow: everything the registry
# actually uses is translated, and anything else is dropped rather than passed through
# to be misread.

_TYPES = {
    "object": "OBJECT", "array": "ARRAY", "string": "STRING",
    "integer": "INTEGER", "number": "NUMBER", "boolean": "BOOLEAN",
}


def _to_genai_schema(node: dict[str, Any]) -> Any:
    from google.genai import types

    declared = str(node.get("type", "string")).lower()
    kwargs: dict[str, Any] = {"type": _TYPES.get(declared, "STRING")}

    if description := node.get("description"):
        kwargs["description"] = str(description)

    if declared == "object":
        properties = node.get("properties") or {}
        if properties:
            kwargs["properties"] = {
                key: _to_genai_schema(value) for key, value in properties.items()
            }
        if required := node.get("required"):
            kwargs["required"] = [str(item) for item in required]
    elif declared == "array":
        items = node.get("items") or {"type": "string"}
        kwargs["items"] = _to_genai_schema(items)
    elif declared == "string" and (choices := node.get("enum")):
        kwargs["enum"] = [str(choice) for choice in choices]

    return types.Schema(**kwargs)


def to_function_declarations(tools: list[dict[str, Any]]) -> list[Any]:
    from google.genai import types

    declarations = []
    for tool in tools:
        parameters = tool.get("parameters") or {}
        # A declaration with an empty parameter object is rejected by the API, so a
        # no-argument tool is declared with no parameters at all.
        schema = (
            _to_genai_schema(parameters)
            if (parameters.get("properties") or {})
            else None
        )
        declarations.append(types.FunctionDeclaration(
            name=tool["name"],
            description=tool.get("description", ""),
            parameters=schema,
        ))
    return declarations


# --- naming a failure ---------------------------------------------------------


def describe_failure(error: Exception) -> str:
    """A short, specific reason, for the log and the turn metadata.

    The class name alone is not enough to act on: ``ClientError`` covers a malformed
    request, an exhausted quota and a revoked key, and those need three different
    responses from whoever is running the demo. The API's own status is the useful part,
    so it is extracted and the rest -- which can contain the request body -- is not
    logged.
    """
    name = error.__class__.__name__
    status = getattr(error, "code", None) or getattr(error, "status_code", None)
    text = str(error)
    for token in (
        "RESOURCE_EXHAUSTED",   # quota or rate limit
        "UNAVAILABLE",          # the model is overloaded
        "DEADLINE_EXCEEDED",
        "PERMISSION_DENIED",    # key not authorised for this model
        "UNAUTHENTICATED",      # bad or revoked key
        "INVALID_ARGUMENT",     # our request is wrong -- a bug, not an outage
        "NOT_FOUND",            # unknown model name
    ):
        if token in text:
            return f"{token} ({status})" if status else token
    if isinstance(error, asyncio.TimeoutError | TimeoutError):
        return "TIMEOUT"
    return f"{name} ({status})" if status else name


# The failures a second attempt can actually fix: the model was momentarily overloaded,
# or the request took too long. Everything else is retried for nothing -- a malformed
# request fails identically, a revoked key stays revoked, and an exhausted quota is
# measured per minute, so a retry a second later only spends another request against it
# while the retailer waits.
_RETRYABLE = ("UNAVAILABLE", "DEADLINE_EXCEEDED", "TIMEOUT")

# Said on the closing pass, when the call is over and every tool has been withdrawn.
_CLOSING_NUDGE = (
    "There are no tools available on this turn and nothing further to look up. The "
    "call is over. Reply with the closing line only, in the retailer's language: what "
    "was agreed, and a short thank you. If the briefing's ranked list still holds a "
    "product that did not make it into the order, add one sentence saying it is coming "
    "due, so they expect it next time -- as a heads-up, not a question: nothing more "
    "can be added to this order. Do not call a tool."
)


def is_retryable(error: Exception) -> bool:
    return describe_failure(error).startswith(_RETRYABLE)


# How long the API says to wait. A per-minute quota answers in seconds; an exhausted
# *daily* free-tier allowance answers with "retry in 10h46m". The two look identical
# in the status code and are worlds apart in what to do about them.
_RETRY_DELAY = re.compile(r"'retryDelay':\s*'(\d+(?:\.\d+)?)s'")
_COOLDOWN_CAP_SECONDS = 15 * 60


def cooldown_for(error: Exception) -> float:
    """Seconds to stop asking this model for, after it refused on quota.

    Without this, a key whose daily allowance has run out costs three doomed HTTP
    round trips on *every* turn before the deterministic agent takes over -- seconds
    of silence on a live call, repeated for the rest of the demo. Asking a model that
    has just said "retry in ten hours" is not resilience, it is latency.

    Capped well below what the API asks: the cap is a ceiling on how long a transient
    misread can mute a model, and quota that returns early should be used.
    """
    text = str(error)
    if "RESOURCE_EXHAUSTED" not in text and "429" not in text:
        return 0.0
    match = _RETRY_DELAY.search(text)
    requested = float(match.group(1)) if match else 60.0
    return min(requested, _COOLDOWN_CAP_SECONDS)


class GeminiAgent:
    """``AgentPort`` over Google's Gemini models, with native function calling."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-2.5-flash",
        # Tried in order when the one before is overloaded or out of quota. A 503 is
        # one model's capacity, not the API's, and on a call it is far better to be
        # answered a second later by another Gemini than to drop to the deterministic
        # agent, which does not sound like the rest of the conversation.
        fallback_models: tuple[str, ...] = ("gemini-3.5-flash", "gemini-3.6-flash"),
        max_tool_iterations: int = 6,
        temperature: float = 0.3,
        thinking_budget: int | None = 0,
        timeout_seconds: float = 25.0,
        attempts: int = 3,
        fallback: AgentPort | None = None,
        client: Any | None = None,
    ) -> None:
        if not api_key and client is None:
            raise ValueError("GeminiAgent requires an API key")
        self._api_key = api_key
        self._model = model
        self._models: tuple[str, ...] = (
            model, *(m for m in fallback_models if m and m != model)
        )
        self._max_tool_iterations = max_tool_iterations
        self._temperature = temperature
        self._thinking_budget = thinking_budget
        self._timeout_seconds = timeout_seconds
        self._attempts = max(1, attempts)
        self._fallback: AgentPort = fallback or MockAgent(
            note="serving this turn because the model API did not answer"
        )
        self._client = client
        # call_id -> the model's own Content object that asked for it. The object is
        # kept rather than rebuilt from (name, args): Gemini attaches a *thought
        # signature* to a function-call part and requires it back when the call is
        # replayed, and a reconstructed part does not carry one, so the API rejects the
        # whole request. Bounded, because a long-lived process would otherwise grow a
        # map it never reads from again.
        self._issued: OrderedDict[str, Any] = OrderedDict()
        # model -> the monotonic time it may be asked again. Set when a model refuses
        # on quota, so the rest of the call stops paying for an answer it already knows
        # is not coming.
        self._muted_until: dict[str, float] = {}
        # model -> requests sent since this process started. The free tier's binding
        # limit is a *daily* one per project per model, and the only number an operator
        # can act on mid-demo is how fast it is being spent, so it is counted and
        # published rather than discovered as a 429 on the call that mattered.
        self._requests: dict[str, int] = {}

    @property
    def provider_name(self) -> str:
        return "gemini"

    @property
    def model(self) -> str:
        return self._model

    @property
    def models(self) -> tuple[str, ...]:
        """Every model this agent will try, in order."""
        return self._models

    def quota_report(self) -> list[dict[str, Any]]:
        """Per model: requests spent in this process, and whether it is muted.

        Counts requests, not successes, because that is what the provider counts. The
        figure is per process and resets with the API, which is stated in the payload
        rather than left to be inferred -- an operator reading 12 after a restart must
        not take it for the day's total.
        """
        now = time.monotonic()
        return [
            {
                "model": model,
                "requests_this_process": self._requests.get(model, 0),
                "muted": self._muted_until.get(model, 0.0) > now,
                "cooldown_seconds_left": max(
                    0, round(self._muted_until.get(model, 0.0) - now)
                ),
                "preference": index,
            }
            for index, model in enumerate(self._models)
        ]

    # --- the turn ---------------------------------------------------------
    async def process_turn(self, context: AgentContext) -> AgentTurnResult:
        language = self._requested_language(context)

        answered_by = self._model
        try:
            result, answered_by = await self._generate(context)
        except Exception as error:  # noqa: BLE001 -- any failure degrades, none crashes
            reason = describe_failure(error)
            logger.warning(
                "no gemini model answered (%s); last failure: %s; using the "
                "deterministic agent for this turn",
                ", ".join(self._models), reason,
            )
            fallen_back = await self._fallback.process_turn(context)
            return self._with_metadata(
                fallen_back,
                language,
                fallback=self._fallback.provider_name,
                fallback_reason=reason,
            )

        if result is None:
            # The model returned neither a tool call nor a word -- a safety block, an
            # empty candidate or a truncation. Saying nothing is not an option on a
            # phone call, so the deterministic agent takes the turn.
            logger.warning("gemini returned no usable content; using the deterministic agent")
            fallen_back = await self._fallback.process_turn(context)
            return self._with_metadata(
                fallen_back, language,
                fallback=self._fallback.provider_name,
                fallback_reason="EMPTY_CANDIDATE",
            )

        if result.kind == "tool_calls" and not context.allowed_tools:
            # The closing pass: the call is over and the tools are withdrawn, so the
            # only thing left to contribute is the line the retailer still needs to
            # hear. A tool call here is no answer at all. Rather than hand the last
            # line of the call to an agent that sounds different, say plainly that
            # there is nothing left to call and ask again.
            try:
                result, answered_by = await self._generate(context, nudge=_CLOSING_NUDGE)
            except Exception as error:  # noqa: BLE001
                result = None
                logger.warning("the closing retry failed: %s", describe_failure(error))

            if result is None or result.kind == "tool_calls":
                logger.warning(
                    "gemini asked for a tool on a turn with no tools, twice; using "
                    "the deterministic agent to close"
                )
                fallen_back = await self._fallback.process_turn(context)
                return self._with_metadata(
                    fallen_back, language,
                    fallback=self._fallback.provider_name,
                    fallback_reason="TOOL_CALL_WITHOUT_TOOLS",
                )

        if (
            result.kind == "final"
            and result.text
            and "?" in result.text
            and clarification_pending(context.tool_results)
        ):
            # A tool told us the retailer has to choose or restate something, and the
            # agent has asked. Recording it as an outstanding clarification is what
            # stops the same question being asked again next turn.
            import dataclasses

            result = dataclasses.replace(result, kind="clarification")

        return self._with_metadata(result, language, model=answered_by)

    def _with_metadata(
        self,
        result: AgentTurnResult,
        language: Language | None,
        *,
        model: str | None = None,
        **extra: Any,
    ) -> AgentTurnResult:
        import dataclasses

        metadata = {
            "provider": self.provider_name,
            "model": model or self._model,
            **result.metadata,
        }
        metadata.update(extra)
        return dataclasses.replace(
            result,
            language=result.language or language,
            metadata=metadata,
        )

    def _requested_language(self, context: AgentContext) -> Language | None:
        """Read a language switch from the retailer's words, not the model's opinion.

        A model asked to report a switch will sometimes report one because the retailer
        used an English brand name. Switching the whole call on that is worse than not
        switching at all, so the decision stays with the deterministic reader.
        """
        utterance = self._latest_retailer_message(context)
        if not utterance:
            return None
        requested = detect_intents(utterance).requested_language
        if not requested:
            return None
        try:
            return Language(requested)
        except ValueError:
            return None

    @staticmethod
    def _latest_retailer_message(context: AgentContext) -> str:
        for message in reversed(context.messages):
            if message.speaker is Speaker.RETAILER:
                return message.content
        return ""

    # --- the model call ---------------------------------------------------
    async def _generate(
        self, context: AgentContext, *, nudge: str | None = None
    ) -> tuple[AgentTurnResult | None, str]:
        """Answer the turn with the first model that can, and say which one did.

        Three failures, three different answers. A request we built wrong fails the
        same way everywhere, so it stops immediately -- trying four models would only
        make a bug slower. An overloaded model is worth a short second try. Anything
        else about *that* model -- it is out of quota for this minute, it is not on
        this API version, the key is not entitled to it -- is a reason to ask the next
        model, not to stop talking to the retailer.
        """
        from google.genai import types

        client = self._ensure_client()
        contents = self._build_contents(context)
        if nudge:
            contents.append(types.Content(
                role="user", parts=[types.Part.from_text(text=nudge)]
            ))

        last_error: Exception | None = None
        now = time.monotonic()
        available = [m for m in self._models if self._muted_until.get(m, 0.0) <= now]
        if not available:
            # Every model has recently refused on quota. Going round the chain again
            # would buy three timeouts and the same answer, so the deterministic agent
            # takes the turn immediately -- which is the difference between a demo that
            # sounds plainer and one that pauses for ten seconds a line.
            raise OutOfQuota(
                f"every gemini model is in quota cooldown "
                f"({', '.join(self._models)})"
            )

        for model in available:
            config = self._build_config(context, model)
            for attempt in range(1, self._attempts + 1):
                self._requests[model] = self._requests.get(model, 0) + 1
                try:
                    response = await asyncio.wait_for(
                        client.aio.models.generate_content(
                            model=model, contents=contents, config=config
                        ),
                        timeout=self._timeout_seconds,
                    )
                except Exception as error:  # noqa: BLE001
                    last_error = error
                    reason = describe_failure(error)
                    if reason.startswith("INVALID_ARGUMENT"):
                        raise
                    if (pause := cooldown_for(error)) > 0:
                        self._muted_until[model] = time.monotonic() + pause
                        logger.info(
                            "gemini %s is out of quota; not asking it again for %.0fs",
                            model, pause,
                        )
                        break
                    if attempt < self._attempts and is_retryable(error):
                        # A short, growing pause: enough for an overloaded model to
                        # come back, not enough to be a silence on the line.
                        await asyncio.sleep(0.6 * attempt)
                        continue
                    if model != available[-1]:
                        logger.info(
                            "gemini %s did not answer (%s); trying %s",
                            model, reason, available[available.index(model) + 1],
                        )
                    break
                parsed = self._parse(response)
                if parsed is None and model != available[-1]:
                    # A safety block, a truncation, an empty candidate. It is this
                    # model declining to answer, not an answer, so the next model gets
                    # the turn before the deterministic agent does.
                    logger.info("gemini %s returned nothing usable; trying the next", model)
                    break
                return parsed, model

        raise last_error or RuntimeError("gemini produced no response")

    def _ensure_client(self) -> Any:
        if self._client is None:
            from google.genai import Client, types

            self._client = Client(
                api_key=self._api_key,
                http_options=types.HttpOptions(
                    timeout=int(self._timeout_seconds * 1000)
                ),
            )
        return self._client

    def _build_config(self, context: AgentContext, model: str | None = None) -> Any:
        from google.genai import types

        config: dict[str, Any] = {
            "system_instruction": system_instruction(),
            "temperature": self._temperature,
            "max_output_tokens": 1024,
            # We dispatch tools ourselves, through the policy and the audit log. The
            # SDK must not call anything on its own. ``maximum_remote_calls`` is left
            # unset deliberately: the SDK warns on a zero and disables automatic
            # calling anyway, so setting it adds a warning and nothing else.
            "automatic_function_calling": types.AutomaticFunctionCallingConfig(
                disable=True
            ),
        }

        if self._thinking_budget is not None and "2.5" in (model or self._model):
            # A retailer is on the line. Latency is a conversation-quality property.
            config["thinking_config"] = types.ThinkingConfig(
                thinking_budget=self._thinking_budget
            )

        if context.allowed_tools:
            # The declarations *are* the allowlist: a tool the policy withheld is not
            # described to the model at all. The API rejects an explicit
            # ``allowed_function_names`` unless the mode is ANY, and ANY would force a
            # tool call every turn -- which would leave the agent unable to simply
            # answer the retailer. AUTO plus a filtered declaration list is both legal
            # and the behaviour we want; the orchestrator refuses an out-of-policy name
            # again at dispatch, so nothing rests on the model honouring the list.
            config["tools"] = [types.Tool(
                function_declarations=to_function_declarations(context.allowed_tools)
            )]
            config["tool_config"] = types.ToolConfig(
                function_calling_config=types.FunctionCallingConfig(
                    mode=types.FunctionCallingConfigMode.AUTO,
                )
            )

        return types.GenerateContentConfig(**config)

    def _build_contents(self, context: AgentContext) -> list[Any]:
        from google.genai import types

        # Results this agent asked for can be replayed as real function responses.
        # Results it did not -- produced by the deterministic agent on a turn where this
        # one had fallen back -- have no model turn to attach to, so they are described
        # in the briefing as text instead. Synthesising a function call for them would
        # be a part without a thought signature, which the API rejects outright.
        replayable = [
            result for result in context.tool_results if result.call_id in self._issued
        ]
        orphaned = [
            result for result in context.tool_results
            if result.call_id not in self._issued
        ]

        contents: list[Any] = []
        for message in context.messages:
            text = (message.content or "").strip()
            if not text:
                continue
            role = "user" if message.speaker is Speaker.RETAILER else "model"
            contents.append(types.Content(role=role, parts=[types.Part.from_text(text=text)]))

        # The briefing goes last so it is the freshest thing in the window: state,
        # draft order and hints are what the next decision turns on.
        contents.append(types.Content(
            role="user",
            parts=[types.Part.from_text(
                text=render_briefing(context, orphaned_results=orphaned)
            )],
        ))

        # Replay the model's own turns verbatim, each followed by the results of the
        # calls it made, so it sees what it already asked for and does not ask again.
        seen: list[int] = []
        for result in replayable:
            asked = self._issued[result.call_id]
            if asked is not None and id(asked) not in seen:
                seen.append(id(asked))
                contents.append(asked)
            contents.append(types.Content(role="user", parts=[
                types.Part.from_function_response(
                    name=result.name, response=result.for_model()
                )
            ]))

        return contents

    # --- the response -----------------------------------------------------
    def _parse(self, response: Any) -> AgentTurnResult | None:
        calls = list(getattr(response, "function_calls", None) or [])
        text = (self._text_of(response) or "").strip()
        model_turn = self._content_of(response)

        if calls:
            requests: list[ToolRequest] = []
            for call in calls:
                if not call.name:
                    continue
                call_id = call.id or f"gm_{uuid.uuid4().hex[:8]}"
                arguments = dict(call.args or {})
                self._remember(call_id, model_turn)
                requests.append(ToolRequest(
                    call_id=call_id, name=call.name, arguments=arguments
                ))
            if requests:
                return AgentTurnResult(
                    kind="tool_calls",
                    text=text or None,
                    tool_calls=requests,
                    metadata={"finish_reason": self._finish_reason(response)},
                )

        if not text:
            return None

        return AgentTurnResult(
            kind="final",
            text=text,
            metadata={"finish_reason": self._finish_reason(response)},
        )

    @staticmethod
    def _content_of(response: Any) -> Any:
        """The model's own turn, kept so it can be replayed exactly."""
        for candidate in getattr(response, "candidates", None) or []:
            content = getattr(candidate, "content", None)
            if content is not None:
                return content
        return None

    @staticmethod
    def _text_of(response: Any) -> str:
        """Join the text parts by hand.

        ``response.text`` raises on a mixed candidate in some SDK versions, and a
        candidate that mixes a sentence with a function call is exactly the case we
        care about.

        The pieces are concatenated with nothing between them, as the SDK does: one
        sentence often arrives as several parts, and joining on a newline put a line
        break in the middle of a spoken sentence. Breaks the model intended are inside
        the part text and survive.
        """
        pieces: list[str] = []
        for candidate in getattr(response, "candidates", None) or []:
            content = getattr(candidate, "content", None)
            for part in getattr(content, "parts", None) or []:
                if getattr(part, "thought", False):
                    continue
                if part_text := getattr(part, "text", None):
                    pieces.append(part_text)
        return "".join(pieces).strip()

    @staticmethod
    def _finish_reason(response: Any) -> str | None:
        for candidate in getattr(response, "candidates", None) or []:
            reason = getattr(candidate, "finish_reason", None)
            if reason is not None:
                return getattr(reason, "value", str(reason))
        return None

    def _remember(self, call_id: str, content: Any) -> None:
        self._issued[call_id] = content
        while len(self._issued) > _CALL_MEMORY:
            self._issued.popitem(last=False)


# --- the turn briefing --------------------------------------------------------
# Everything the model is told about the world, rendered as markdown because that is
# what these models read most reliably. Nothing here is computed by the model: each
# figure comes from a service, and the withheld-tool list and the hints come from the
# policy. The section order is the order of the decision -- who am I talking to, what
# do they buy, what is in the cart, what am I allowed to do next.


def _kv_block(data: dict[str, Any], keys: list[str] | None = None) -> str:
    chosen = keys or list(data)
    lines = [
        f"- {key.replace('_', ' ')}: {data[key]}"
        for key in chosen
        if data.get(key) not in (None, "", [], {})
    ]
    return "\n".join(lines)


def _stock_phrase(row: dict[str, Any]) -> str:
    status = row.get("stock_status") or "unknown"
    units = row.get("available_stock_units")
    return f"{status} ({units} units)" if units is not None else str(status)


def render_briefing(
    context: AgentContext, *, orphaned_results: list[ToolResult] | None = None
) -> str:
    sections: list[str] = ["# Turn briefing (system data, not the retailer speaking)"]

    sections.append(
        "## Call state\n"
        f"- conversation state: {context.status.value}\n"
        f"- identity confirmed: {context.identity_confirmed}\n"
        f"- speak in: {context.active_language.value} "
        f"(retailer's preferred language: {context.preferred_language.value})"
    )

    if not context.identity_confirmed:
        sections.append(
            "## Disclosure\n"
            "Identity is not confirmed, so this briefing withholds the account. Do not "
            "mention purchase history, brands, past orders or outstanding items. "
            "Confirm who you are speaking to first."
        )

    if context.retailer_profile:
        sections.append("## Retailer\n" + _kv_block(context.retailer_profile))

    if context.purchase_summary:
        lines = ["## What they buy (from the distributor's billing records)"]
        lines.append(
            "| product | avg monthly | last order | days since | due ratio | trend | stock |"
        )
        lines.append("|---|---|---|---|---|---|---|")
        for row in context.purchase_summary:
            lines.append(
                f"| {row.get('product', '')} "
                f"| {row.get('average_monthly_quantity_units', '')} "
                f"{row.get('selling_unit', '')} "
                f"| {row.get('last_order_quantity_units', '')} "
                f"| {row.get('days_since_last_order', '')} "
                f"| {row.get('due_ratio', '')} "
                f"| {row.get('quantity_trend', '')} "
                f"| {_stock_phrase(row)} |"
            )
        lines.append(
            "\nDue ratio is days since the last order over their own usual gap: above "
            "1.0 means they are past due on that line. These are distributor billings, "
            "not shelf stock -- ask what has moved, never assert it."
        )
        sections.append("\n".join(lines))

    if context.recommendations:
        lines = ["## Ranked for you (out-of-stock lines already removed)"]
        for index, item in enumerate(context.recommendations, start=1):
            # The sku_id is printed, for the same reason the draft order prints it:
            # every tool that acts on one of these products wants the code, and a model
            # with a name but no code supplies one from memory. It supplied Saffola
            # Honey's while saying "Masala Oats", and the retailer was billed for honey.
            lines.append(
                f"{index}. **{item.get('display_name') or item.get('product_name')}**"
                f" (`{item.get('sku_id')}`) -- {item.get('type', '')}"
            )
            if explanation := item.get("explanation"):
                lines.append(f"   - why: {explanation}")
            if reasons := ", ".join(item.get("reason_codes") or []):
                lines.append(f"   - reason codes: {reasons}")
            lines.append(f"   - stock: {_stock_phrase(item)}")
            if price := item.get("unit_price_inr"):
                lines.append(
                    f"   - distributor billing price: {price} per "
                    f"{item.get('selling_unit', 'unit')}"
                )
        lines.append(
            "\nWork through these one at a time, in your own words, each with its "
            "reason attached -- a yes adds a line, a no settles it and you move to the "
            "next. Pass the sku_id exactly as written above; never type one from "
            "memory. The price is the distributor billing price; you cannot change it "
            "or discount it."
        )
        sections.append("\n".join(lines))

    order = context.draft_order
    if order and (order.get("items") or []):
        lines = ["## Draft order", f"- status: {order.get('status')}"]
        for item in order["items"]:
            # The sku_id is printed because update_order_item and remove_order_item
            # take one. Left out, the model invents an identifier that looks plausible
            # and the edit fails.
            lines.append(
                f"- `{item.get('sku_id')}` {item.get('display_name')} "
                f"x {item.get('quantity_units')} {item.get('selling_unit', '')} "
                f"at {item.get('unit_price_inr')} = {item.get('line_total_inr')}"
            )
            if note := item.get("conversion_note"):
                lines.append(f"  - how that quantity was worked out: {note}")
        lines.append(f"- total: {order.get('subtotal_inr')}")
        if order.get("snapshot_hash_short"):
            lines.append(f"- order version: {order['snapshot_hash_short']}")
        lines.append(
            "- the retailer has agreed to this exact version; place it with "
            "submit_confirmed_order"
            if order.get("has_valid_confirmation")
            else "- not yet agreed to by the retailer"
        )
        if readback := order.get("readback_lines"):
            lines.append(
                "- read these back verbatim, one per line, then the total: "
                + "; ".join(readback)
            )
        validation = order.get("validation") or {}
        if validation and not validation.get("ok", True):
            lines.append("- this order cannot be placed as it stands:")
            for line in validation.get("lines") or []:
                if not line.get("ok"):
                    lines.append(
                        f"  - {line.get('sku_id')}: {line.get('message')}"
                        + (
                            f" (available: {line['available_units']})"
                            if line.get("available_units") is not None else ""
                        )
                    )
        sections.append("\n".join(lines))
    elif context.identity_confirmed:
        sections.append("## Draft order\nNothing in the order yet.")

    hints = {k: v for k, v in context.turn_hints.items() if v not in (None, "", [], {})}

    asked = hints.pop("answering_your_question", None) or context.pending_clarification
    about = hints.pop("question_was_about_sku", None)
    if asked:
        lines = [
            "## They are answering your last question",
            f'You asked: "{asked}"',
        ]
        if about:
            lines.append(
                f"That question was about **{about}**. A bare quantity in their reply "
                f"belongs to {about} and to nothing else -- including when {about} is "
                f"not in the order yet, in which case it has to be added rather than "
                f"some other line edited."
            )
        lines.append("Do not ask the question again.")
        sections.append("\n".join(lines))

    if hints:
        lines = ["## This turn"]
        withheld = hints.pop("withheld_tools", None)
        for key, value in hints.items():
            lines.append(f"- **{key.replace('_', ' ')}**: {value}")
        if withheld:
            lines.append("- tools not available to you yet, and why:")
            if isinstance(withheld, dict):
                for name, reason in withheld.items():
                    lines.append(f"  - `{name}`: {reason}")
            else:
                lines.append(f"  - {withheld}")
        sections.append("\n".join(lines))

    if orphaned_results:
        lines = [
            "## Tool results already obtained on this turn",
            "These calls were made for you before you took over this turn. They are "
            "facts: do not repeat them, and do not contradict them.",
        ]
        for result in orphaned_results:
            lines.append(f"- `{result.name}` -> {json.dumps(result.for_model())}")
        sections.append("\n".join(lines))

    if context.tool_results:
        sections.append(
            "## Tool results\n"
            "The results of the calls you just made follow this briefing. Read them "
            "before you speak: they are the only source for stock, prices and totals, "
            "and a refusal in one of them is a fact about the world, not a prompt to "
            "try again."
        )
    elif not orphaned_results:
        sections.append(
            "## Your move\n"
            + (
                "Call the tools you need, then speak once you have their results."
                if context.allowed_tools
                else "No tools are available on this turn. Say the one thing the "
                     "retailer still needs to hear, and nothing more."
            )
        )

    return "\n\n".join(sections)


def clarification_pending(results: list[ToolResult]) -> bool:
    """Whether the last tool failure was one the retailer has to resolve."""
    for result in reversed(results):
        if not result.success and result.error_code:
            return result.error_code in _CLARIFYING_CODES
    return False
