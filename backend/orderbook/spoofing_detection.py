"""Spoofing-risk heuristics.

This is deliberately conservative. A huge order that disappears is *consistent
with* spoofing, but the same pattern can be a legitimate market maker refreshing
quotes. The output is a 0..1 heuristic with an explanation, never an accusation.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..config import OrderBookConfig
from ..core.utils import clamp, safe_div


@dataclass(slots=True)
class SpoofAssessment:
    score: float
    label: str
    explanation: str

    def to_dict(self) -> dict:
        return {"score": self.score, "label": self.label, "explanation": self.explanation}


def spoof_score(
    *,
    lifetime_ms: int,
    fill_ratio: float,
    vanished_at_touch: bool,
    config: OrderBookConfig,
) -> float:
    """Score how spoof-like a removed wall is.

    Inputs are observable facts:

    * how long the wall existed,
    * what fraction of its displayed size actually executed,
    * whether it vanished while price was at/near the level.

    A persistent wall that absorbs volume scores low. A short-lived, unfilled
    wall at the touch scores high.
    """

    time_factor = clamp(1.0 - safe_div(lifetime_ms, max(config.spoof_window_ms, 1), 0.0), 0.0, 1.0)
    fill_factor = 1.0 - clamp(
        safe_div(fill_ratio, max(config.spoof_max_fill_ratio, 1e-9), 0.0), 0.0, 1.0
    )
    touch_factor = 1.0 if vanished_at_touch else 0.5
    return round(clamp(time_factor * fill_factor * touch_factor, 0.0, 1.0), 3)


def assess_wall(
    *,
    lifetime_ms: int,
    fill_ratio: float,
    vanished_at_touch: bool,
    config: OrderBookConfig | None = None,
) -> SpoofAssessment:
    cfg = config or OrderBookConfig()
    score = spoof_score(
        lifetime_ms=lifetime_ms,
        fill_ratio=fill_ratio,
        vanished_at_touch=vanished_at_touch,
        config=cfg,
    )
    if score >= 0.6:
        label = "possible_spoof_pattern"
        explanation = (
            "The displayed size disappeared quickly with little executed volume at the level. "
            "This is consistent with a pulled/spoof order but is not proof of intent."
        )
    elif score >= 0.3:
        label = "watch"
        explanation = (
            "Some signs of a fast, lightly-filled pull. Treat the wall as unreliable displayed liquidity."
        )
    else:
        label = "normal"
        explanation = (
            "The wall persisted long enough and/or absorbed enough volume that the pattern is not spoof-like."
        )
    return SpoofAssessment(score=score, label=label, explanation=explanation)
