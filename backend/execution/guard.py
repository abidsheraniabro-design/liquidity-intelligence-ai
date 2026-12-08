"""Read-only execution guard.

The platform never places an order by default. No exchange execution adapter is
bundled: doing so safely requires API-key custody, idempotent client order IDs,
reconciliation and explicit user consent. This module makes that boundary
machine-checkable instead of hiding it in prose.
"""

from __future__ import annotations

from ..config import Settings
from ..core.errors import ConfigurationError


def execution_status(settings: Settings) -> dict:
    return {
        "execution_enabled": False,
        "auto_execution_configured": settings.auto_execution,
        "read_only": settings.exchanges.read_only,
        "message": (
            "Signal generation is read-only. No order will be placed by this build. "
            "Execution requires a dedicated adapter, explicit opt-in and API keys with trade "
            "permission; the safe default is disabled."
        ),
    }


def assert_execution_allowed(settings: Settings) -> None:
    """Always refuse in this build, even if the flag is set."""

    raise ConfigurationError(
        "Order execution is intentionally not implemented. This release is analysis-only; "
        "never enable auto-execution without a reviewed execution adapter."
    )
