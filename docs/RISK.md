# Risk model

The risk engine exists to make bad trades smaller, not to make them appear.
Nothing here can stop a market from gapping through a stop.

## Defaults

| Control | Default | Hard rule |
|---|---|---|
| Equity | 10,000 (quote currency) | Configurable |
| Risk per trade | 0.5% | Must be ≤ max |
| Max risk per trade | 1% | Cannot exceed |
| Minimum R:R | 2.0 | Cannot be below 1.0 |
| Concurrent positions | 1 | Portfolio guard |
| Daily loss limit | 2% | Blocks new analysis-driven entries |
| Weekly loss limit | 6% | Blocks new analysis-driven entries |
| Max spread | 20 bps | Blocks entries in thin books |
| Max daily trades | 6 | Portfolio guard |
| Leverage | 1× | Must be ≥ 1 |
| Max position notional | 100% of equity | Size cap |
| Fees | 0.02% maker / 0.04% taker | Used in plans and backtests |
| Slippage | 3 bps | Used in plans and backtests |

## Position sizing

```
risk_amount   = equity × risk_per_trade
risk_per_unit = |entry_reference − stop_loss|
position_size = risk_amount / risk_per_unit
notional      = position_size × entry_reference
```

The result is then capped by `max_position_notional_pct`, leverage and any
venue lot-size rule applied by a future execution layer. Sizing uses the
**initial** stop; moving the stop to breakeven does not increase size.

## Structural stop

- Derived from the entry zone/invalidation point, not a fixed percentage.
- Clamped to a **minimum of 1.0 × ATR(4H)** to avoid noise stops.
- Rejected if the structure requires **more than 3.0 × ATR(4H)**. The engine
  does not widen a stop to force a trade.

## Plan gates

A plan is only attached to a directional signal when:

1. A structural entry zone exists in the trade direction.
2. The stop is within the ATR band.
3. **TP1** gives at least the configured minimum R:R.
4. Position size is positive after all caps.
5. Account loss limits and spread limits are not breached.

If any gate fails, the signal is `WAIT` and the plan is `null`.

## Loss limits

The risk guard tracks realised and open P&L supplied by the caller. Because
this build has no execution, the counters are zero unless a user feeds them
through the risk API. The limits are still enforced by the decision engine when
a guard is supplied, and reported in `data_quality.risk`.

## Execution guard

`backend/execution/guard.py`:

```python
def assert_execution_allowed(settings):
    raise ConfigurationError("order execution is not implemented in this build")
```

`execution_status()` always returns `execution_enabled: false`. Setting
`LIQUIDITY_AUTO_EXECUTION=true` only marks `auto_execution_configured: true`; it
does not create an order path. This is tested.

## Backtest conservatism

- Stop-first when a bar contains both stop and target.
- Entries fill only on bars **after** the signal, and only if price trades
  through the limit.
- Fees and slippage are charged on every fill.
- No historical L2/CVD modelling; those factors are excluded.
- Partial exits are modelled, with TP1 moving the stop to breakeven.

## Operator checklist

- Start with `LIQUIDITY_READ_ONLY=true` (default).
- Keep risk per trade ≤ 0.5% until you have a statistically meaningful sample.
- Treat a handful of backtest trades as anecdote, not evidence.
- Restrict CORS before exposing the dashboard beyond localhost.
- Never put trade-enabled exchange keys in this service. It has no use for them.
- If the engine says `WAIT`, that is the risk model working.
