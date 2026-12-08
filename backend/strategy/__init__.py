"""Rule-based strategy, scoring and trade planning."""

from .context import AnalysisContext, MultiTimeframeView
from .decision_engine import decide, position_size_preview
from .pipeline import build_analysis, describe_multi_timeframe, quick_bias
from .scoring import ScoreResult, aggregate, evaluate_factors, score_setup
from .trade_plan import build_trade_plan, plan_from_context

__all__ = [
    "AnalysisContext",
    "MultiTimeframeView",
    "ScoreResult",
    "aggregate",
    "build_analysis",
    "build_trade_plan",
    "decide",
    "describe_multi_timeframe",
    "evaluate_factors",
    "plan_from_context",
    "position_size_preview",
    "quick_bias",
    "score_setup",
]
