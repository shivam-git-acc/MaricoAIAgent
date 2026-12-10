"""Tool handlers.

Importing this package registers every handler against the shared registry. The
registry rejects any name that is not in the declared allowlist, so a handler cannot
quietly add a capability without the schema being declared alongside it.
"""

from __future__ import annotations

from app.infrastructure.mcp.tools import (  # noqa: F401
    catalog_tools,
    order_tools,
    outcome_tools,
    retailer_tools,
    signal_tools,
)

__all__ = [
    "catalog_tools",
    "order_tools",
    "outcome_tools",
    "retailer_tools",
    "signal_tools",
]
