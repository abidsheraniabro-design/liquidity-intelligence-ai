"""Execution safety boundary (analysis-only build)."""

from .guard import assert_execution_allowed, execution_status

__all__ = ["assert_execution_allowed", "execution_status"]
