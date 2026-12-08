# Methodology

This document describes what the engine actually computes. It is deliberately
plain: if a rule is not written here, it is not in the score.

## 1. Data

- Primary timeframe: **4H**. Lower timeframes (`1h`, `15m`, `5m`) and `1d` are
  context.
- Only **closed** 4H candles confirm structure, zones, patterns and signals.
  The current forming candle is displayed as provisional and excluded from all
  confirmation logic.
- A context needs at least **50 closed** 4H candles. Below that the decision is
  `WAIT` with an explicit blocker.
- Missing bars, stale data and gaps are reported in `data_quality`. Data quality
  never silently upgrades a signal.

## 2. Market structure

1. **Swing detection** — fractal pivots with a configurable strength. A pivot is
   confirmed only after enough later candles exist, so it cannot repaint.
2. **Labels** — consecutive pivots are classified as HH/HL/LH/LL.
3. **Break of structure (BOS)** — a close beyond the most recent confirmed swing
   high (bullish) or low (bearish) in the direction of the prevailing trend.
4. **Change of character (CHoCH)** — the first close beyond the opposing swing
   that flips the short-term sequence.
5. **Market structure shift (MSS)** — a CHoCH accompanied by displacement
   (body/ATR threshold) and a break of the origin of the move.
6. **Trend** — `bullish`, `bearish` or `range`. Ranging structure is a hard
   blocker for a trade signal.

Events keep the confirming candle index and timestamp so the chart can mark
them without look-ahead.

## 3. Zones

- **Order block (OB)** — the last opposing candle before a displacement leg,
  confirmed by a break of structure. Bullish OB for demand, bearish OB for
  supply. Each OB is tracked for mitigation and invalidation.
- **Fair value gap (FVG)** — a three-candle imbalance where candle 1's high is
  below candle 3's low (bullish) or candle 1's low is above candle 3's high
  (bearish). A gap that is later closed through becomes an **inverse FVG
  (IFVG)** with flipped polarity.
- **Breaker block** — a failed order block that price trades back through,
  treated as a continuation zone in the opposite direction.
- **Mitigation block** — an OB that price returns to and reacts from.
- **Distance** — zones are scored by proximity to price and freshness.

## 4. Liquidity

- **Pools** — equal highs/lows (within an ATR-scaled tolerance), recent swing
  highs/lows, and previous day/week extremes.
- **Buy-side liquidity** sits above price (stops of shorts / breakout orders);
  **sell-side** sits below.
- **Sweep** — a wick beyond a pool that closes back inside it. A sweep is
  stronger when the wick is large relative to ATR and when later closes confirm
  the reversal. Failed breakouts are tracked separately.
- **Premium/discount** — the current dealing range (recent swing high/low) is
  split at equilibrium. Above it is premium, below it is discount. The OTE band
  (62–79% retracement) is reported when a range exists.
- Liquidity levels are **geometric observations**, not proof of intent.

## 5. Candlestick patterns

Deterministic geometry over the last few closed candles:

- bullish/bearish engulfing (body engulf, not merely wick),
- hammer / shooting star / pin bar,
- bullish/bearish rejection,
- inside bar, outside bar, doji, marubozu.

Each hit carries direction, strength (body/wick ratios, ATR-normalised range),
the candle index and a human label. Patterns are confluence, never a standalone
entry.

## 6. Order book

- Snapshots + diffs are synchronised with venue sequence rules. A gap raises
  `SequenceGapError` and forces a resync; no partial book is analysed.
- **Imbalance** — bid vs ask volume across the configured window (20 levels),
  in `[-1, 1]`, with `buyers` / `sellers` / `balanced` pressure labels.
- **Walls** — a level at least `wall_multiplier × median level size` and above a
  notional floor. A wall becomes **persistent** after N consecutive snapshots.
  Vanishing large orders feed the **spoofing heuristic**; this is descriptive,
  not an accusation.
- **Spread** — in basis points. Entries are blocked above `max_spread_bps`.
- **Staleness** — older than `stale_ms` marks the book stale and excludes depth
  factors from scoring.

Displayed depth is **not** treated as traded volume.

## 7. Order flow

Computed from public **executed trades** only:

- aggressive buy/sell classification,
- per-window delta and session **CVD**,
- buy ratio,
- absorption (aggressive flow with little price movement),
- simple price/flow divergence.

If no trade feed is available, `available: false` and the factor is excluded.

## 8. Scoring

Weights sum to 100:

| Factor | Weight |
|---|---|
| HTF structure / bias alignment | 22 |
| Order block | 14 |
| Liquidity sweep | 12 |
| CVD / executed delta | 10 |
| Order-book imbalance | 10 |
| Fair value gap | 8 |
| Candlestick pattern | 6 |
| Risk/reward | 6 |
| Volume | 4 |
| Volatility regime | 4 |
| Liquidity wall | 4 |

Rules:

- Each factor yields a score in `[0, 1]` or is **unavailable**.
- The final score is the weighted average of **available** factors, scaled to
  100. Missing factors are not filled with neutral values; they reduce
  **coverage**.
- `coverage = available weight / total weight`.
- A factor can be *available* and still score 0 (evidence against the setup).
- **Confirmations** count the core SMC factors that agree: order block, sweep,
  FVG. At least `min_confirmations` (default 2) are required.
- The score is a **checklist result, not a probability**.

Gates for a `LONG`/`SHORT`:

| Gate | Default |
|---|---|
| Closed 4H candles | ≥ 50 |
| Structure | not ranging |
| Score | ≥ 65 |
| Coverage | ≥ 55% |
| Core confirmations | ≥ 2 |
| HTF alignment | required |
| Plan exists | yes |
| R:R to TP1 | ≥ 2.0 (max of scoring/risk config) |
| Spread (live book) | ≤ 20 bps |
| Risk limits | not breached |

Any failed gate produces `WAIT` with the reason in `failed_conditions`.

## 9. Trade plan

1. **Direction** from 4H structure.
2. **Entry zone** — the nearest fresh zone in the direction of the trade (OB,
   FVG/IFVG, breaker), expressed as a low/high band. Entries are never
   market-chased.
3. **Stop** — structural: beyond the zone/invalidation point, clamped to
   **1.0–3.0 × ATR(4H)**. A plan needing a stop wider than 3 ATR is rejected
   rather than widened.
4. **Targets** — liquidity-based (pools, prior highs/lows, range extremes), with
   a measured-extension fallback. TP1 must satisfy the minimum R:R.
5. **Size** — `risk_amount = equity × risk_per_trade`; size is derived from the
   stop distance and capped by position/leverage limits.
6. **Costs** — maker fee on entry, taker fee + slippage on exits.
7. **Invalidation** — structural stop, opposing CHoCH, or a closed candle
   through the zone.

## 10. Signal lifecycle

- `WAIT` is a first-class outcome and the default when evidence is weak.
- An active directional signal is **deduplicated**: the same symbol, direction,
  timeframe and setup does not re-alert.
- **INVALIDATED** is emitted when an active setup hits its structural stop or
  an opposing CHoCH, and the alert includes the reason.

## 11. Backtesting

- Signals are evaluated on closed bar *i* and can only fill on a later bar.
- Limit entries fill only if price trades through the entry; otherwise the order
  expires.
- If a bar contains both stop and target, **stop is assumed first** (conservative).
- TP1 moves the stop to breakeven; partial allocations are modelled.
- Fees and slippage are charged on every fill.
- Historical L2 depth and CVD are **not** reconstructed; those factors are
  excluded and the report states so.

Metrics: trades, win rate, profit factor, net P&L, total return, max drawdown,
average R, max consecutive losses, exit-reason breakdown. Single-symbol samples
are small and are not evidence of an edge.

## 12. What would make the engine say WAIT

- 4H structure ranging or transitional.
- Fewer than 50 closed candles, stale feed or missing data.
- Score below 65, coverage below 55%, or fewer than 2 core confirmations.
- No structural entry with a logical target.
- Stop wider than 3 ATR or R:R below 1:2.
- Spread too wide, daily/weekly loss limit hit.

That list is intentional. `WAIT` protects capital; it is not a failure.
