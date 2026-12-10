"""Draft-order tools: the only path by which an order comes into existence.

The sequence is enforced structurally rather than by instruction. ``add_order_item``
can refuse and hand back a question. ``request_order_confirmation`` re-validates before
it will produce a read-back, and returns the snapshot hash of exactly what was read
out. ``submit_confirmed_order`` re-checks that consent exists for *that* hash and that
stock still permits every line, and if either has moved it reports that the order was
not placed. There is no argument anywhere here by which the model can set a price.
"""

from __future__ import annotations

from typing import Any

from app.application.services.order_service import LineChange
from app.domain.enums import CallOutcome, ConversationStatus
from app.domain.exceptions import (
    ConfirmationRequired,
    LineNotInOrder,
    OrderSubmissionFailed,
)
from app.domain.rules.consent_rules import ConsentKind, detect_consent
from app.domain.rules.quantity_parser import (
    HistoryAnchor,
    QuantityParse,
    QuantityParseKind,
    parse_quantity,
    stated_counts,
    states_this_measure,
)
from app.infrastructure.mcp.tool_registry import ToolContext, registry


def _remember_subject(context: ToolContext, change: LineChange) -> None:
    """Record which product the conversation is now about.

    A refusal leaves a question hanging, and the retailer's next words answer *that*
    question. Storing the SKU it was about is what lets "theek hai, 13 kar do" resolve
    to the line that was refused instead of to whatever is in the cart.
    """
    now = context.services.clock.now()
    if change.ok and change.line is not None:
        context.session.set_pending_subject(None, now=now)
    elif change.sku_id:
        context.session.set_pending_subject(change.sku_id, now=now)


def _change_payload(change: LineChange, order_payload: dict[str, Any]) -> dict[str, Any]:
    """Turn a line-edit outcome into something the agent can act on.

    A refusal is not an error here -- it is the interesting case. ``ask_retailer``
    carries the specific question, which is what keeps the ambiguity scenarios from
    being resolved by a guess.
    """
    if change.ok:
        payload = {
            "added": True,
            "line": {
                "sku_id": change.line.sku_id,
                "display_name": change.line.display_name,
                "quantity_units": change.line.quantity_units,
                "selling_unit": change.line.selling_unit,
                "unit_price_inr": change.line.unit_price.to_display(),
                "line_total_inr": change.line.line_total.to_display(),
            },
            "order": order_payload,
        }
        if change.quantity_anchor:
            # The retailer never said a number -- they said "same as last time". The
            # number has to be said back to them, with where it came from, or they are
            # agreeing to a figure they have not heard.
            payload["quantity_anchor"] = change.quantity_anchor
            payload["anchor_base_units"] = change.anchor_base_units
            payload["next_step"] = (
                "The retailer did not state this quantity: it came from their own "
                "purchase history. Say the number and where it came from."
            )
        if change.conversion_note:
            # Say the conversion out loud. "10 litres" becoming 10 one-litre packs is a
            # rule being applied to the retailer's words, and they get to hear it.
            payload["conversion_note"] = change.conversion_note
            payload.setdefault("next_step", (
                "State the conversion you applied when you read this line back."
            ))
        return payload

    payload = {
        "added": False,
        "reason_code": change.error_code,
        "ask_retailer": change.question or change.message,
        "display_name": change.display_name,
        "sku_id": change.sku_id,
        "quantity_anchor": change.quantity_anchor,
        "anchor_base_units": change.anchor_base_units,
        "order": order_payload,
    }
    if change.candidates:
        payload["candidates"] = list(change.candidates)
    if change.available_units is not None:
        payload["available_units"] = change.available_units
        payload["next_step"] = (
            "Tell them the actual number available and ask whether they want that "
            "quantity instead. Do not reduce the quantity on your own."
        )
    return payload


@registry.register("get_draft_order")
async def get_draft_order(
    context: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    order = await context.draft_order()
    return await context.services.orders.to_dict(order, include_validation=True)


# Words that carry no product. A retailer answering "ji 5 qty aur 6 qty" has named
# nothing, so neither number is attached to anything.
_FILLER = frozenset({
    "ji", "haan", "han", "haa", "yes", "ok", "okay", "theek", "thik", "aur", "and",
    "ka", "ki", "ke", "qty", "quantity", "piece", "pieces", "pcs", "unit", "units",
    "pack", "packs", "respectively", "dono", "donon", "both", "each", "bhej", "bhejo",
    "bhejna", "do", "dijiye", "kar", "karo", "kardo", "add", "likh", "lo", "le", "len",
})


def _retailer_named_the_product(arguments: dict[str, Any], utterance: str) -> bool:
    """Whether the retailer's own words name the product this call is about.

    When they do, a number beside it is theirs to give. When they do not -- the agent
    supplied the product from the question it just asked -- a number in their reply is
    attached to nothing by them, and more than one number is a choice only they can
    make.
    """
    said = {token.strip(".,!?-") for token in (utterance or "").lower().split()}
    named = str(arguments.get("product_text") or arguments.get("sku_id") or "").lower()
    return any(
        len(word) >= 3 and word not in _FILLER and word in said
        for word in named.replace("-", " ").split()
    )


def _unassigned_counts(context: ToolContext, arguments: dict[str, Any]) -> tuple[int, ...]:
    """The several numbers a retailer gave for one product, or ().

    "5 qty aur 6 qty respectively" answers a question about one product with two
    amounts. Whichever an agent picks, it is picking -- the model chose the first, the
    quantity parser would have taken the last, and the retailer was never asked. The
    only honest reading is that no amount was stated.
    """
    quantity = arguments.get("quantity")
    if not isinstance(quantity, int) or isinstance(quantity, bool):
        return ()
    counts = stated_counts(context.utterance)
    if len(set(counts)) < 2 or quantity not in counts:
        return ()
    if _retailer_named_the_product(arguments, context.utterance):
        return ()
    return counts


def _ambiguous_quantity_payload(
    arguments: dict[str, Any], counts: tuple[int, ...], order_payload: dict[str, Any]
) -> dict[str, Any]:
    display = arguments.get("product_text") or arguments.get("sku_id") or "that product"
    spoken = " and ".join(str(count) for count in counts)
    return {
        "added": False,
        "reason_code": "MULTIPLE_QUANTITIES_STATED",
        "stated_counts": list(counts),
        "display_name": display,
        "sku_id": arguments.get("sku_id"),
        "ask_retailer": (
            f"You said {spoken}. How many units of {display} would you like?"
        ),
        "order": order_payload,
        "next_step": (
            f"They gave {len(set(counts))} numbers and named one product, so neither "
            f"number is theirs to assign. Ask which amount applies before writing "
            f"anything. Do not pick one."
        ),
    }


async def _answered_a_different_product(
    context: ToolContext, arguments: dict[str, Any]
) -> str | None:
    """The product on the table, when a yes is being billed to something else.

    A live call offered Parachute Advansed Aloe Vera, heard "haan 10 bhej do", and added
    ten units of Saffola Honey -- then told the retailer, correctly, that it had added
    Aloe Vera. The sentence was right and the line was wrong, which is the worst way for
    this to fail: nothing in the transcript shows it, and the retailer confirms an order
    they never asked for.

    The guard is structural. One offer was open when the turn began, the retailer
    agreed, and the id being written is a different product: that is not a new request,
    it is a slip. Deliberately narrow --

    * only when exactly one offer was open at the start of the turn, so a call juggling
      several products is never second-guessed;
    * only on ``sku_id``. A retailer who names something else is served by passing their
      own words as ``product_text``, which is the right call there anyway and is left
      untouched;
    * only on a bare agreement. If the retailer's own words resolve to a product, they
      named something and this stands aside -- "haan, Saffola Honey bhi bhej do" is a
      request, not a slip, and the resolver is what tells the two apart. A refusal is
      left alone too.
    """
    sku_id = str(arguments.get("sku_id") or "").strip()
    if not sku_id or arguments.get("product_text"):
        return None
    # The question on the table is one that was open before this turn and has not been
    # answered. Offers made during this turn are the agent's own declarations, which the
    # retailer has not heard yet; a product already in the order was answered when they
    # bought it, and leaving it in here made the guard refuse the *next* product in a
    # perfectly ordinary two-line call.
    order = await context.draft_order()
    in_order = {line.sku_id for line in (order.lines if order else [])}
    open_before = [
        sku for sku in context.session.open_offers
        if sku not in context.raised_skus and sku not in in_order
    ]
    if len(open_before) != 1 or sku_id == open_before[0]:
        return None
    if detect_consent(context.utterance).kind is ConsentKind.REFUSED:
        return None
    # Did they name a product? The catalogue resolver answers that for the retailer's
    # own words -- not a pattern written here, and the same component the rest of the
    # call uses to turn speech into SKUs. If it finds one, the subject genuinely moved.
    named = await context.services.catalog.resolve(context.utterance)
    if named.resolved is not None or named.candidates:
        return None
    return open_before[0]


def _quantity_nobody_stated(
    context: ToolContext, arguments: dict[str, Any], parse: Any
) -> bool:
    """Whether the amount being written is one the retailer never gave.

    "Parachute 500 ml bhej dijiye" carries no number. A live call turned that into a
    line for *one* piece -- one bottle of coconut oil to a kirana store -- and then said
    "note kar liya ji" without reading the figure back, so there was nothing for the
    retailer to catch. The quantity was the model's, start to finish.

    Every other fact in an order line is already guarded: a SKU must resolve, stock must
    be looked up, the price comes from the catalogue, consent is read from the
    retailer's own words. The amount was the last one a model could simply supply.

    Three things make an amount legitimate, and this returns False for all of them:

    * The retailer said a number. ``stated_counts`` finds it in their words, pack sizes
      excluded, so "200 ml bhej do" does not read as an order for two hundred.
    * They referred to their own history -- "pichhli baar jitna" -- which the anchor
      resolves to a real figure from a real record.
    * There is no amount in the call at all, which is a different problem and already
      has its own answer.
    * They stated a *measure* rather than a count -- "Saffola Gold 10 litre" -- which
      the unit resolver turns into ten one-litre packs by the workbook's own rule. The
      ten is theirs even though it is not a count, so the pair the agent reported,
      number and unit together, is checked against what they actually said.

    What is left is a number that appeared from nowhere, and the honest response is to
    fall back to the retailer's own last order and say so out loud.
    """
    quantity = arguments.get("quantity")
    if not isinstance(quantity, int) or isinstance(quantity, bool):
        return False
    if not context.utterance:
        # No turn, so no retailer words to judge against -- the standalone MCP server
        # and any direct caller. Treating silence as "they stated nothing" would turn
        # every such call into a history lookup, which is not this guard's business.
        return False
    if parse is not None and parse.history_anchor is not None:
        return False
    # The retailer's own words for the amount count as much as a bare numeral. "dus
    # sachet" and "do dozen" are stated quantities written in Hindi rather than in
    # digits, and the quantity parser is what reads them -- stated_counts only finds
    # numerals, so on its own it would overwrite a figure the retailer plainly gave.
    if parse is not None and parse.is_actionable:
        return False
    if stated_counts(context.utterance):
        return False
    if (text := arguments.get("quantity_text")) and stated_counts(str(text)):
        return False
    unit = arguments.get("unit")
    if states_this_measure(context.utterance, quantity, unit if isinstance(unit, str) else None):
        return False
    return True


@registry.register("add_order_item")
async def add_order_item(
    context: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    order = await context.draft_order()

    if on_the_table := await _answered_a_different_product(context, arguments):
        product = (await context.services.catalog.get_many([on_the_table])).get(
            on_the_table
        )
        return {
            "added": False,
            "reason_code": "ANSWERED_A_DIFFERENT_PRODUCT",
            "sku_id_given": arguments.get("sku_id"),
            "product_on_the_table": on_the_table,
            "display_name": product.display_name if product else on_the_table,
            "order": await context.services.orders.to_dict(order),
            "next_step": (
                f"They were answering about {product.display_name if product else on_the_table} "
                f"({on_the_table}) -- that is the offer they said yes to, and this call "
                f"has it open. Add that, with the quantity they gave. If they really did "
                f"name a different product, pass their own words as product_text instead "
                f"of a sku_id."
            ),
        }

    if counts := _unassigned_counts(context, arguments):
        return _ambiguous_quantity_payload(
            arguments, counts, await context.services.orders.to_dict(order)
        )

    quantity_text = arguments.get("quantity_text")
    parse = parse_quantity(quantity_text) if quantity_text else None

    # Past quantities are account data, so they are supplied only once identity is
    # confirmed. Before that an anchored quantity simply cannot be resolved, and the
    # retailer is asked for a number -- which is the correct outcome, not a limitation.
    history = await context.retailer_context() if context.may_disclose else None

    quantity = arguments.get("quantity")
    if _quantity_nobody_stated(context, arguments, parse):
        # Hand it to the same machinery that answers "pichhli baar jitna": their last
        # order for this SKU, reported back as an anchor so the agent has to say the
        # number and where it came from. With no history to anchor on, nothing resolves
        # and the retailer is asked -- which is the right end to this, not a failure.
        quantity = None
        parse = QuantityParse(
            kind=QuantityParseKind.HISTORY_REFERENCE,
            raw=context.utterance,
            history_anchor=HistoryAnchor.SAME_AS_LAST,
        )

    change = await context.services.orders.add_item(
        order,
        sku_id=arguments.get("sku_id"),
        product_text=arguments.get("product_text"),
        quantity=quantity,
        unit=arguments.get("unit"),
        quantity_parse=parse,
        history=history,
    )
    resulting = change.order or order
    context.set_draft_order(resulting)
    _remember_subject(context, change)
    payload = await context.services.orders.to_dict(resulting)
    return _change_payload(change, payload)


@registry.register("update_order_item")
async def update_order_item(
    context: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    order = await context.draft_order()
    had_confirmation = order.has_valid_confirmation

    if counts := _unassigned_counts(context, arguments):
        return _ambiguous_quantity_payload(
            arguments, counts, await context.services.orders.to_dict(order)
        )

    try:
        change = await context.services.orders.update_item(
            order,
            arguments["sku_id"],
            arguments["quantity"],
            unit=arguments.get("unit"),
        )
    except LineNotInOrder as error:
        # There is nothing to edit. Returned rather than raised, because the agent
        # needs the two facts that let it recover in the same turn: which lines the
        # order actually holds, and that the way forward is to add the product.
        return {
            "updated": False,
            "reason_code": error.code,
            "sku_id": arguments["sku_id"],
            "order_sku_ids": error.details.get("order_sku_ids", []),
            "order": await context.services.orders.to_dict(order),
            "next_step": (
                f"{arguments['sku_id']} is not in this order, so there is no line to "
                f"change. If the retailer means that product, call add_order_item with "
                f"the quantity they asked for. Do not tell them it was changed."
            ),
        }
    resulting = change.order or order
    context.set_draft_order(resulting)
    _remember_subject(context, change)
    payload = await context.services.orders.to_dict(resulting)
    result = _change_payload(change, payload)

    if change.ok and had_confirmation and not resulting.has_valid_confirmation:
        result["confirmation_invalidated"] = True
        result["next_step"] = (
            "The order changed after they confirmed it, so that confirmation no longer "
            "applies. Read the whole revised order back and take confirmation again."
        )
    return result


@registry.register("remove_order_item")
async def remove_order_item(
    context: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    order = await context.draft_order()
    had_confirmation = order.has_valid_confirmation
    updated = await context.services.orders.remove_item(order, arguments["sku_id"])
    context.set_draft_order(updated)
    payload = await context.services.orders.to_dict(updated)
    return {
        "removed": True,
        "sku_id": arguments["sku_id"],
        "order": payload,
        "confirmation_invalidated": had_confirmation and not updated.has_valid_confirmation,
    }


@registry.register("request_order_confirmation")
async def request_order_confirmation(
    context: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    order = await context.draft_order()
    try:
        request = await context.services.orders.request_confirmation(order)
    except ConfirmationRequired as error:
        # A line stopped being fulfillable between adding it and reading it back. The
        # retailer must never be asked to confirm something that cannot be supplied.
        validation = await context.services.orders.validate(order)
        raise ConfirmationRequired(
            str(error),
            order_id=order.order_id,
            blocking_codes=list(validation.blocking_codes),
            failed_lines=[
                {
                    "sku_id": line.sku_id,
                    "error_code": line.error_code,
                    "message": line.message,
                    "available_units": line.available_units,
                }
                for line in validation.failed_lines
            ],
        ) from error

    context.set_draft_order(request.order)
    context.session.status = ConversationStatus.AWAITING_ORDER_CONFIRMATION
    context.session.current_order_id = request.order.order_id
    await context.services.conversations.save_session(context.session)

    payload = request.to_dict()
    payload["next_step"] = (
        "Read every line and the total back in the retailer's language, then ask for a "
        "clear yes. Do not place the order until they give it."
    )
    return payload


@registry.register("submit_confirmed_order")
async def submit_confirmed_order(
    context: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    order = await context.draft_order()
    try:
        submitted, result = await context.services.orders.submit(order)
    except OrderSubmissionFailed as error:
        context.set_draft_order(await context.services.orders.get(order.order_id))
        raise error

    context.set_draft_order(submitted)
    context.session.current_order_id = submitted.order_id

    # The order is placed, so the call has achieved its purpose and is over. Recorded
    # here, by the tool that did it, rather than left to the agent to assert -- a
    # session left open forever makes every report of call outcomes wrong.
    now = context.services.clock.now()
    context.session.outcome = CallOutcome.ORDER_SUBMITTED
    context.session.status = ConversationStatus.COMPLETED
    context.session.ended_at = now
    context.session.updated_at = now
    await context.services.conversations.save_session(context.session)

    return {
        "placed": True,
        "order_id": submitted.order_id,
        "external_order_id": result.external_order_id,
        "status": submitted.status.value,
        "subtotal_inr": submitted.subtotal.to_display(),
        "total_units": submitted.total_units,
        "line_count": len(submitted.lines),
        "oms_record": context.services.orders.oms_payload(submitted),
        "next_step": (
            "The order is persisted. Confirm the order number and expected delivery "
            "through the distributor, then close the call."
        ),
    }
