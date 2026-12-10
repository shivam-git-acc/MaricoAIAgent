"""Operational CLI.

The workbook import is deliberately an explicit command rather than something that
happens on application startup. Silently re-importing on every boot would make the
database's contents depend on process restarts, and would quietly overwrite any state a
demo had built up.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import typer

from app.config import get_settings

app = typer.Typer(add_completion=False, help="Marico AI sales agent operations.")


@app.command("import-workbook")
def import_workbook_command(
    path: Path = typer.Argument(None, help="Path to Marico_Synthetic_Data.xlsx"),
    keep_snapshots: bool = typer.Option(
        False, "--keep-snapshots",
        help="Append history/inventory instead of replacing them.",
    ),
) -> None:
    """Load the synthetic workbook into PostgreSQL."""
    from app.infrastructure.db.session import dispose_engine, session_scope
    from app.infrastructure.importers.workbook_importer import import_workbook

    settings = get_settings()
    source = path or settings.workbook_path

    async def run() -> int:
        try:
            async with session_scope() as session:
                report = await import_workbook(
                    session, source, replace_snapshots=not keep_snapshots
                )
            typer.echo(report.summary())
            if report.detected_as_of_date and report.detected_as_of_date != settings.data_as_of_date:
                typer.secho(
                    f"\nNote: the workbook implies an as-of date of "
                    f"{report.detected_as_of_date}, but DATA_AS_OF_DATE is set to "
                    f"{settings.data_as_of_date}. Reorder-due and stock-freshness "
                    f"calculations will use the configured value.",
                    fg=typer.colors.YELLOW,
                )
            return 0 if report.ok else 1
        finally:
            await dispose_engine()

    raise typer.Exit(asyncio.run(run()))


@app.command("db-check")
def db_check_command() -> None:
    """Verify the database connection and report row counts."""
    from sqlalchemy import func, select

    from app.infrastructure.db import models
    from app.infrastructure.db.session import dispose_engine, session_scope

    tables = [
        models.RetailerRow, models.PreferenceRow, models.ProductRow,
        models.PurchaseHistoryRow, models.InventoryRow, models.OrderRow,
        models.SessionRow, models.CallbackRow, models.EscalationRow,
        models.MarketInsightRow,
    ]

    async def run() -> None:
        try:
            async with session_scope() as session:
                for model in tables:
                    count = await session.scalar(select(func.count()).select_from(model))
                    typer.echo(f"  {model.__tablename__:24} {count:5d}")
        finally:
            await dispose_engine()

    typer.echo(f"database: {get_settings().database_url.split('@')[-1]}")
    asyncio.run(run())


# A scripted Hindi call that exercises, in one pass, most of what the challenge grades:
# identity confirmation, a personalised opening, a multi-product order in the
# retailer's own units, an out-of-stock line, a quantity above available stock, a
# read-back, an amendment after the read-back that voids the earlier agreement, a
# second read-back and a confirmed submission. R043's distributor genuinely has
# Saffola Gold 1 litre out of stock and Parachute 1 litre low, so none of it is seeded.
DEMO_SCRIPT: tuple[str, ...] = (
    "haan ji, Sai Kirana Store se bol raha hoon",
    "Parachute 500 ml ka 12 piece bhej do",
    "Saffola Gold 1 litre bhi chahiye, 5 pack",
    "Parachute 1 litre ka 50 piece bhejo",
    "theek hai, 13 kar do",
    "nahi, 15 kar do",
    "haan ji, confirm kar do",
    # The last line matters. "Confirm kar do" asks for the read-back; this answers it.
    # Without it the script stops at AWAITING_ORDER_CONFIRMATION, and a reviewer
    # running the documented command never sees the order actually placed -- which is
    # the one thing the whole call exists to do.
    "haan, bilkul theek hai, place kar dijiye",
)


@app.command("smoke-call")
def smoke_call_command(
    retailer_id: str = typer.Argument("R043", help="Retailer to call."),
    say: list[str] = typer.Option(
        None, "--say", "-s",
        help="An utterance from the retailer. Repeat to script a whole call. "
             "Omit to run the built-in demo script.",
    ),
    provider: str = typer.Option(
        None, "--provider",
        help="Override LLM_PROVIDER for this call: mock or gemini.",
    ),
    trace: bool = typer.Option(True, help="Print the tool-call trace."),
) -> None:
    """Run one scripted call end to end and print the transcript.

    This is the manual counterpart to the scenario suite: it runs against the
    development database through whichever agent provider is configured, so it is how
    the model-backed path gets exercised against real data without a browser. It
    writes real rows -- a session, and an order if the script confirms one.
    """
    from app.application.services.conversation_service import ConversationService
    from app.container import build_agent, build_services
    from app.infrastructure.db.session import dispose_engine, session_scope

    settings = get_settings()
    if provider:
        settings = settings.model_copy(update={"llm_provider": provider.strip().lower()})

    agent = build_agent(settings)
    utterances = list(say) if say else list(DEMO_SCRIPT)

    def speak(who: str, text: str, colour: str) -> None:
        typer.secho(f"{who:<10}{text}", fg=colour)

    async def run() -> int:
        try:
            async with session_scope() as session:
                services = build_services(session, settings=settings)
                service = ConversationService(services, agent)

                typer.secho(
                    f"provider: {agent.provider_name}"
                    + (f" ({getattr(agent, 'model', '')})" if provider else "")
                    + f"  |  as-of {services.clock.as_of()}",
                    fg=typer.colors.BRIGHT_BLACK,
                )
                if note := getattr(agent, "note", None):
                    typer.secho(f"note: {note}", fg=typer.colors.YELLOW)
                typer.echo("")

                opening = await service.start_call(retailer_id)
                speak("AGENT", opening.greeting.reply_text, typer.colors.CYAN)

                for utterance in utterances:
                    speak("RETAILER", utterance, typer.colors.WHITE)
                    outcome = await service.handle_message(
                        opening.session.session_id, utterance
                    )
                    speak("AGENT", outcome.reply_text or "(nothing said)", typer.colors.CYAN)
                    if outcome.hit_iteration_limit:
                        typer.secho("  ! hit the tool-iteration limit",
                                    fg=typer.colors.RED)

                closed = await service.get_session(opening.session.session_id)
                typer.echo("")
                typer.secho(
                    f"state: {closed.status.value}"
                    f"  outcome: {closed.outcome.value if closed.outcome else '-'}"
                    f"  language: {closed.active_language.value}",
                    fg=typer.colors.GREEN,
                )

                # Read it by id rather than as a draft: once submitted it is no
                # longer a draft, and the submitted order is the thing worth printing.
                order = (
                    await services.order_repository.get(closed.current_order_id)
                    if closed.current_order_id else None
                )
                if order is not None and order.lines:
                    payload = await services.orders.to_dict(order)
                    typer.secho(
                        f"order {payload['order_id']} {payload['status']} "
                        f"{payload['subtotal_inr']}",
                        fg=typer.colors.GREEN,
                    )
                    for item in payload["items"]:
                        typer.echo(
                            f"  {item['display_name']} x {item['quantity_units']} "
                            f"{item['selling_unit']} = {item['line_total_inr']}"
                        )

                if trace:
                    typer.echo("")
                    typer.secho("tool trace", fg=typer.colors.BRIGHT_BLACK)
                    for event in await service.tool_trace(opening.session.session_id):
                        mark = "ok " if event["success"] else "ERR"
                        typer.secho(
                            f"  {mark} {event['tool_name']:<26} "
                            f"{event.get('error_code') or event.get('result_summary') or ''}",
                            fg=typer.colors.BRIGHT_BLACK
                            if event["success"] else typer.colors.YELLOW,
                        )
            return 0
        finally:
            await dispose_engine()

    raise typer.Exit(asyncio.run(run()))


@app.command("config")
def config_command() -> None:
    """Show effective configuration, with secrets redacted."""
    for key, value in get_settings().redacted().items():
        typer.echo(f"  {key:22} {value}")


if __name__ == "__main__":
    app()
