"""Candle-series container and data-quality guards.

The series keeps every received bar, including the forming bar, but exposes
``closed`` so structural engines cannot accidentally confirm a signal with an
unfinished candle.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..core.errors import DataUnavailableError
from ..core.timeframes import timeframe_ms, normalize_timeframe
from ..core.types import Candle
from ..core.utils import now_ms


@dataclass(slots=True)
class DataQuality:
    """Machine-readable data-quality report attached to every analysis."""

    candle_count: int = 0
    closed_count: int = 0
    missing_bars: int = 0
    duplicates: int = 0
    out_of_order: int = 0
    first_time: int | None = None
    last_closed_time: int | None = None
    forming_time: int | None = None
    age_ms: int | None = None
    issues: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.closed_count >= 50 and self.missing_bars == 0 and self.age_ms is not None

    def to_dict(self) -> dict:
        return {
            "candle_count": self.candle_count,
            "closed_count": self.closed_count,
            "missing_bars": self.missing_bars,
            "duplicates": self.duplicates,
            "out_of_order": self.out_of_order,
            "first_time": self.first_time,
            "last_closed_time": self.last_closed_time,
            "forming_time": self.forming_time,
            "age_ms": self.age_ms,
            "issues": list(self.issues),
            "ok": self.ok,
        }


class CandleSeries:
    """An immutable-ish ordered collection of candles for one symbol/timeframe.

    ``upsert`` is used by the live feed: the forming candle is replaced until it
    closes, at which point it becomes a permanent closed bar.
    """

    __slots__ = ("symbol", "timeframe", "exchange", "_candles", "_by_time")

    def __init__(self, symbol: str, timeframe: str, exchange: str) -> None:
        self.symbol = symbol.upper()
        self.timeframe = normalize_timeframe(timeframe)
        self.exchange = exchange.lower()
        self._candles: list[Candle] = []
        self._by_time: dict[int, int] = {}

    def __len__(self) -> int:
        return len(self._candles)

    @property
    def all(self) -> list[Candle]:
        return list(self._candles)

    @property
    def closed(self) -> list[Candle]:
        return [c for c in self._candles if c.closed]

    @property
    def forming(self) -> Candle | None:
        if self._candles and not self._candles[-1].closed:
            return self._candles[-1]
        return None

    @property
    def last(self) -> Candle | None:
        return self._candles[-1] if self._candles else None

    def replace_all(self, candles: list[Candle]) -> None:
        """Replace the series with a validated, de-duplicated set of candles."""

        seen: dict[int, Candle] = {}
        for candle in sorted(candles, key=lambda c: c.open_time):
            # Exchanges may replay a bar; last write wins for the same open time.
            seen[candle.open_time] = candle
        self._candles = [seen[key] for key in sorted(seen)]
        self._by_time = {c.open_time: i for i, c in enumerate(self._candles)}

    def upsert(self, candle: Candle) -> bool:
        """Insert or replace a candle. Returns ``True`` when the series changed."""

        index = self._by_time.get(candle.open_time)
        if index is None:
            if self._candles and candle.open_time < self._candles[-1].open_time:
                # Out-of-order update: insert in the right place.
                self._candles.append(candle)
                self._candles.sort(key=lambda c: c.open_time)
                self._by_time = {c.open_time: i for i, c in enumerate(self._candles)}
                return True
            self._candles.append(candle)
            self._by_time[candle.open_time] = len(self._candles) - 1
            return True
        if self._candles[index] != candle:
            self._candles[index] = candle
            return True
        return False

    def quality(self, *, max_age_ms: int | None = None) -> DataQuality:
        """Compute gaps and staleness using the timeframe duration."""

        report = DataQuality(candle_count=len(self._candles))
        if not self._candles:
            report.issues.append("no candles available")
            return report

        duration = timeframe_ms(self.timeframe)
        report.first_time = self._candles[0].open_time
        closed = self.closed
        report.closed_count = len(closed)
        report.forming_time = self.forming.open_time if self.forming else None

        if closed:
            last = closed[-1]
            report.last_closed_time = last.close_time or (last.open_time + duration - 1)
            report.age_ms = max(0, now_ms() - report.last_closed_time)
            stale_budget = max_age_ms if max_age_ms is not None else duration * 2
            if report.age_ms > stale_budget:
                report.issues.append(
                    f"last closed candle is {report.age_ms}ms old (budget {stale_budget}ms)"
                )

        for earlier, later in zip(self._candles, self._candles[1:]):
            gap = later.open_time - earlier.open_time
            if gap <= 0:
                report.out_of_order += 1
                report.issues.append("candles are not strictly ordered")
                continue
            expected = duration
            if gap > expected:
                report.missing_bars += int(round(gap / expected)) - 1

        if report.missing_bars:
            report.issues.append(f"{report.missing_bars} missing bar(s) detected")
        if report.closed_count < 50:
            report.issues.append("fewer than 50 closed candles; structure is unreliable")
        return report

    def require(self, minimum: int = 50) -> None:
        """Raise ``DataUnavailableError`` unless enough closed history exists."""

        if len(self.closed) < minimum:
            raise DataUnavailableError(
                f"{self.symbol} {self.timeframe}: need {minimum} closed candles, have {len(self.closed)}"
            )

    def window(self, count: int) -> list[Candle]:
        """Return the last ``count`` closed candles."""

        return self.closed[-count:] if count > 0 else []
