/* Liquidity Intelligence AI — read-only research dashboard.
 *
 * No build step: React (UMD) + htm + Lightweight Charts are vendored in
 * /assets. All data comes from the local API/WebSocket; the browser never sees
 * exchange credentials because the server never sends them.
 */
(function () {
  "use strict";

  const { useState, useEffect, useRef, useCallback, useMemo } = React;
  const html = htm.bind(React.createElement);

  const WS_RETRY_MS = 2500;
  const REST_POLL_MS = 30000;

  // ---------------------------------------------------------------- //
  // Formatting helpers
  // ---------------------------------------------------------------- //
  function decimals(price) {
    const p = Math.abs(Number(price) || 0);
    if (p >= 1000) return 2;
    if (p >= 100) return 2;
    if (p >= 1) return 3;
    if (p >= 0.01) return 5;
    if (p >= 0.0001) return 7;
    return 9;
  }

  function fmtPrice(price) {
    if (price === null || price === undefined || Number.isNaN(Number(price))) return "—";
    return Number(price).toLocaleString(undefined, {
      minimumFractionDigits: decimals(price),
      maximumFractionDigits: decimals(price),
    });
  }

  function fmtNum(value, digits) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
    return Number(value).toLocaleString(undefined, {
      maximumFractionDigits: digits === undefined ? 2 : digits,
    });
  }

  function fmtPct(value, digits) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
    const n = Number(value);
    const sign = n > 0 ? "+" : "";
    return sign + n.toFixed(digits === undefined ? 2 : digits) + "%";
  }

  function fmtRatio(value) {
    if (value === null || value === undefined) return "—";
    return "1:" + Number(value).toFixed(2);
  }

  function fmtQty(value) {
    const n = Number(value) || 0;
    if (n >= 1000) return n.toLocaleString(undefined, { maximumFractionDigits: 0 });
    if (n >= 1) return n.toFixed(3);
    return n.toFixed(5);
  }

  function ago(ms) {
    if (!ms) return "—";
    const delta = Math.max(0, Date.now() - ms);
    if (delta < 5000) return "just now";
    if (delta < 60000) return Math.round(delta / 1000) + "s ago";
    if (delta < 3600000) return Math.round(delta / 60000) + "m ago";
    return Math.round(delta / 3600000) + "h ago";
  }

  function clock(ms) {
    if (!ms) return "—";
    return new Date(ms).toLocaleTimeString([], {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
  }

  function dirClass(direction) {
    return "dir " + (direction || "WAIT");
  }

  function scoreClass(score) {
    if (score === null || score === undefined) return "meter grey";
    if (score >= 65) return "meter";
    if (score >= 50) return "meter amber";
    return "meter grey";
  }

  function trendClass(trend) {
    return "trend " + (trend || "range");
  }

  async function fetchJson(url, options) {
    const response = await fetch(url, options);
    let payload = null;
    try {
      payload = await response.json();
    } catch (err) {
      payload = null;
    }
    if (!response.ok) {
      const message =
        (payload && (payload.detail || payload.message)) ||
        response.statusText ||
        "HTTP " + response.status;
      throw new Error(message);
    }
    return payload;
  }

  // ---------------------------------------------------------------- //
  // Small presentational pieces
  // ---------------------------------------------------------------- //
  function Kpi(props) {
    return html`<div className="kpi">
      <div className="k">${props.label}</div>
      <div className=${"v " + (props.tone || "")}>${props.value}</div>
    </div>`;
  }

  function Pill(props) {
    return html`<span className=${"pill " + (props.tone || "")}>${props.children}</span>`;
  }

  function Card(props) {
    return html`<section className=${"card " + (props.className || "")}>
      <div className="card-head">
        <h2>${props.title}</h2>
        ${props.right ? html`<div className="hint">${props.right}</div>` : null}
      </div>
      ${props.children}
    </section>`;
  }

  // ---------------------------------------------------------------- //
  // Chart adapter
  // ---------------------------------------------------------------- //
  function chartCandle(candle) {
    return {
      time: Math.floor(candle.open_time / 1000),
      open: candle.open,
      high: candle.high,
      low: candle.low,
      close: candle.close,
    };
  }

  function useChart(containerRef) {
    const api = useRef(null);
    const timeSet = useRef(new Set());
    const planLines = useRef([]);
    const zoneLines = useRef([]);

    useEffect(() => {
      if (!containerRef.current || typeof LightweightCharts === "undefined") return;
      const chart = LightweightCharts.createChart(containerRef.current, {
        layout: {
          background: { type: "solid", color: "transparent" },
          textColor: "#8b9bb0",
          fontFamily: "SFMono-Regular, ui-monospace, monospace",
          fontSize: 11,
        },
        grid: {
          vertLines: { color: "rgba(31,43,57,0.55)" },
          horzLines: { color: "rgba(31,43,57,0.55)" },
        },
        rightPriceScale: {
          borderColor: "#1f2b39",
          scaleMargins: { top: 0.12, bottom: 0.12 },
        },
        timeScale: {
          borderColor: "#1f2b39",
          timeVisible: true,
          secondsVisible: false,
          rightOffset: 4,
        },
        crosshair: {
          mode: LightweightCharts.CrosshairMode.Normal,
          vertLine: { color: "#3a4b60", labelBackgroundColor: "#1b2532" },
          horzLine: { color: "#3a4b60", labelBackgroundColor: "#1b2532" },
        },
        handleScroll: { mouseWheel: true, pressedMouseMove: true },
        handleScale: { mouseWheel: true, pinch: true },
      });

      const series = chart.addCandlestickSeries({
        upColor: "#3ddc97",
        downColor: "#ff6b6b",
        borderUpColor: "#3ddc97",
        borderDownColor: "#ff6b6b",
        wickUpColor: "#3ddc97",
        wickDownColor: "#ff6b6b",
        priceLineVisible: true,
        priceLineColor: "#5d6d81",
        lastValueVisible: true,
      });

      var apiObj = {
        chart: chart,
        series: series,
        setCandles: function (candles) {
          const data = candles.map(chartCandle);
          timeSet.current = new Set(data.map((c) => c.time));
          series.setData(data);
          if (data.length) {
            chart.timeScale().fitContent();
          }
        },
        updateCandle: function (candle) {
          const point = chartCandle(candle);
          timeSet.current.add(point.time);
          series.update(point);
        },
        setPlan: function (plan) {
          planLines.current.forEach((line) => {
            try {
              series.removePriceLine(line);
            } catch (err) {
              /* line already removed */
            }
          });
          planLines.current = [];
          if (!plan) return;
          const add = (price, color, style, title) => {
            if (typeof price !== "number") return;
            planLines.current.push(
              series.createPriceLine({
                price: price,
                color: color,
                lineWidth: 1,
                lineStyle: style,
                axisLabelVisible: true,
                title: title,
              })
            );
          };
          add(plan.entry_reference, "#5aa9ff", LightweightCharts.LineStyle.Solid, "ENTRY");
          add(plan.stop_loss, "#ff6b6b", LightweightCharts.LineStyle.Dashed, "STOP");
          (plan.take_profits || []).forEach((tp) => {
            add(
              tp.price,
              "#3ddc97",
              LightweightCharts.LineStyle.Dashed,
              tp.label + " · " + fmtPrice(tp.price)
            );
          });
        },
        setZones: function (analysis, show) {
          zoneLines.current.forEach((line) => {
            try {
              series.removePriceLine(line);
            } catch (err) {
              /* already removed */
            }
          });
          zoneLines.current = [];
          if (!show || !analysis) return;
          const price = analysis.price || 0;
          const zones = []
            .concat(analysis.order_blocks || [])
            .concat(analysis.fvgs || [])
            .filter((z) => !z.invalidated)
            .sort(
              (a, b) =>
                Math.abs((a.top + a.bottom) / 2 - price) -
                Math.abs((b.top + b.bottom) / 2 - price)
            )
            .slice(0, 8);
          zones.forEach((zone) => {
            const mid = (zone.top + zone.bottom) / 2;
            const bullish = zone.direction === "bullish";
            zoneLines.current.push(
              series.createPriceLine({
                price: mid,
                color: bullish ? "rgba(61,220,151,0.55)" : "rgba(255,107,107,0.55)",
                lineWidth: 1,
                lineStyle: LightweightCharts.LineStyle.Dotted,
                axisLabelVisible: false,
                title: zone.kind === "order_block" ? "OB" : "FVG",
              })
            );
          });
        },
        setMarkers: function (events) {
          if (!events || !events.length) {
            series.setMarkers([]);
            return;
          }
          const markers = [];
          events
            .slice(-40)
            .forEach((event) => {
              if (!event || event.kind === "BOS" || event.kind === "CHoCH" || event.kind === "MSS") {
                const time = Math.floor(event.time / 1000);
                if (!timeSet.current.has(time)) return;
                markers.push({
                  time: time,
                  position: event.direction === "bullish" ? "belowBar" : "aboveBar",
                  color: event.kind === "CHoCH" ? "#f5b84a" : "#5aa9ff",
                  shape: event.direction === "bullish" ? "arrowUp" : "arrowDown",
                  text: event.kind,
                });
              }
            });
          markers.sort((a, b) => a.time - b.time);
          series.setMarkers(markers);
        },
      };

      api.current = apiObj;

      const resize = () => {
        if (!containerRef.current) return;
        chart.applyOptions({ width: containerRef.current.clientWidth });
      };
      resize();
      const observer = new ResizeObserver(resize);
      observer.observe(containerRef.current);

      return () => {
        observer.disconnect();
        chart.remove();
        api.current = null;
      };
    }, [containerRef]);

    return api;
  }

  // ---------------------------------------------------------------- //
  // Panels
  // ---------------------------------------------------------------- //
  function SignalCard(props) {
    const signal = props.signal;
    const analysis = props.analysis;
    const quote = props.quote;
    const direction = signal ? signal.direction : "WAIT";
    const score = signal ? signal.score : null;
    const plan = signal && signal.plan;
    const price = analysis ? analysis.price : quote ? quote.last : null;

    return html`<section className="card">
      <div className="hero">
        <div className=${dirClass(direction)}>${direction}</div>
        <div className="hero-meta">
          <div className="symbol">
            ${props.symbol} · ${(analysis && analysis.exchange) || props.exchange} ·
            4H primary
          </div>
          <div className="price">${fmtPrice(price)}</div>
          <div className="explain">
            ${signal
              ? signal.explanation
              : "Waiting for the first closed 4H analysis. No signal is fabricated when data is unavailable."}
          </div>
        </div>
        <div className="score-box">
          <div className="score-num">
            ${score === null || score === undefined ? "—" : score.toFixed(1)}
            <small> / 100</small>
          </div>
          <div className=${scoreClass(score)}>
            <span style=${{ width: Math.max(0, Math.min(100, score || 0)) + "%" }}></span>
          </div>
          <div className="grade">
            GRADE ${(signal && signal.grade) || "—"} · ${plan ? "RULE-BASED" : "NO TRADE"}
          </div>
        </div>
      </div>

      <div className="kpis">
        <${Kpi}
          label="4H Bias"
          value=${analysis ? analysis.structure.trend.toUpperCase() : "—"}
          tone=${analysis && analysis.structure.trend === "bullish" ? "green" : analysis && analysis.structure.trend === "bearish" ? "red" : "amber"}
        />
        <${Kpi} label="ATR (4H)" value=${analysis ? fmtPrice(analysis.indicators.atr) : "—"} />
        <${Kpi} label="R : R" value=${plan ? fmtRatio(plan.risk_reward) : "—"} />
        <${Kpi}
          label="24h"
          value=${quote ? fmtPct(quote.change_pct_24h) : "—"}
          tone=${quote && quote.change_pct_24h > 0 ? "green" : quote && quote.change_pct_24h < 0 ? "red" : ""}
        />
        <${Kpi} label="Rel. volume" value=${analysis ? Number(analysis.indicators.relative_volume || 0).toFixed(2) + "×" : "—"} />
        <${Kpi} label="Closed 4H bars" value=${analysis ? analysis.data_quality.closed_count : "—"} />
      </div>
    </section>`;
  }

  function ChartCard(props) {
    const container = useRef(null);
    const api = useChart(container);
    const [showZones, setShowZones] = useState(true);

    useEffect(() => {
      if (!props.candles) return;
      api.current && api.current.setCandles(props.candles);
      if (props.analysis) {
        api.current && api.current.setMarkers(props.analysis.structure.events);
      }
    }, [props.candles, api]);

    useEffect(() => {
      if (!api.current) return;
      api.current.setPlan(props.signal && props.signal.plan);
    }, [props.signal, api]);

    useEffect(() => {
      if (!api.current) return;
      api.current.setZones(props.analysis, showZones);
    }, [props.analysis, showZones, api]);

    useEffect(() => {
      if (!api.current) return;
      if (props.analysis) api.current.setMarkers(props.analysis.structure.events);
    }, [props.analysis, api]);

    useEffect(() => {
      if (!api.current || !props.latestCandle) return;
      api.current.updateCandle(props.latestCandle);
    }, [props.latestCandle, api]);

    return html`<${Card}
      title="Price action · 4H"
      right=${html`<label className="toggle">
        <input
          type="checkbox"
          checked=${showZones}
          onChange=${(event) => setShowZones(event.target.checked)}
        />
        zones
      </label>`}
    >
      <div className="chart-wrap">
        <div id="chart" ref=${container}></div>
        ${props.status !== "ready"
          ? html`<div className="chart-overlay">
              ${props.status === "error"
                ? "Chart unavailable — see the error above."
                : "Loading closed 4H candles…"}
            </div>`
          : null}
      </div>
      <div className="legend">
        <span><i style=${{ background: "#5aa9ff" }}></i>BOS / MSS</span>
        <span><i style=${{ background: "#f5b84a" }}></i>CHoCH</span>
        <span><i style=${{ background: "#5aa9ff" }}></i>entry</span>
        <span><i style=${{ background: "#ff6b6b" }}></i>stop</span>
        <span><i style=${{ background: "#3ddc97" }}></i>targets</span>
        <span className="faint">Closed candles only for confirmation</span>
      </div>
    </${Card}>`;
  }

  function PlanCard(props) {
    const plan = props.signal && props.signal.plan;
    const analysis = props.analysis;

    if (!plan) {
      return html`<${Card} title="Trade plan" right="no actionable setup">
        <div className="muted" style=${{ fontSize: "12.5px" }}>
          ${props.signal
            ? props.signal.explanation
            : "A plan appears only when structure, confluence, risk and reward all pass. Waiting is a valid output."}
        </div>
        <div className="quality">
          <${Pill} tone="amber">NO TRADE</${Pill}>
          <${Pill}>entry is never market-chased</${Pill}>
          <${Pill}>stop is structural</${Pill}>
        </div>
      </${Card}>`;
    }

    return html`<${Card}
      title=${"Trade plan · " + plan.direction}
      right=${"risk " + (plan.risk_pct * 100).toFixed(2) + "% of equity"}
    >
      <div className="plan-grid">
        <div className="plan-item entry">
          <div className="k">Entry zone</div>
          <div className="v">${fmtPrice(plan.entry_low)} – ${fmtPrice(plan.entry_high)}</div>
        </div>
        <div className="plan-item stop">
          <div className="k">Structural stop</div>
          <div className="v">${fmtPrice(plan.stop_loss)}</div>
        </div>
        <div className="plan-item tp">
          <div className="k">R : R (TP1)</div>
          <div className="v">${fmtRatio(plan.risk_reward)}</div>
        </div>
        <div className="plan-item">
          <div className="k">Position size</div>
          <div className="v">${fmtNum(plan.position_size, 6)}</div>
        </div>
        <div className="plan-item">
          <div className="k">Notional</div>
          <div className="v">${fmtNum(plan.position_notional, 2)}</div>
        </div>
        <div className="plan-item">
          <div className="k">Risk amount</div>
          <div className="v">${fmtNum(plan.risk_amount, 2)}</div>
        </div>
      </div>

      <div className="tps">
        ${(plan.take_profits || []).map(
          (tp) => html`<div className="tp-row" key=${tp.label}>
            <div>
              <b>${tp.label}</b> ${fmtPrice(tp.price)}
              <span className="faint"> · ${(tp.allocation * 100).toFixed(0)}%</span>
              <div className="src">${tp.source}</div>
            </div>
            <${Pill} tone="green">${fmtRatio(tp.rr)}</${Pill}>
          </div>`
        )}
      </div>

      <details>
        <summary>Invalidation &amp; management</summary>
        <ul className="note-list">
          ${(plan.invalidation || []).map((line, index) => html`<li key=${"i" + index}>${line}</li>`)}
        </ul>
        <ul className="note-list">
          ${(plan.management || []).map((line, index) => html`<li key=${"m" + index}>${line}</li>`)}
        </ul>
        ${(plan.notes || []).length
          ? html`<ul className="note-list">
              ${plan.notes.map((line, index) => html`<li key=${"n" + index}>${line}</li>`)}
            </ul>`
          : null}
      </details>

      ${analysis && analysis.dealing_range
        ? html`<div className="quality">
            <${Pill} tone=${analysis.dealing_range.position === "premium" ? "amber" : "blue"}>
              ${analysis.dealing_range.position}
            </${Pill}>
            <${Pill}>range ${fmtPrice(analysis.dealing_range.low)} – ${fmtPrice(analysis.dealing_range.high)}</${Pill}>
          </div>`
        : null}
    </${Card}>`;
  }

  function ChecklistCard(props) {
    const factors = (props.signal && props.signal.factors) || [];
    const sorted = factors
      .slice()
      .sort((a, b) => (b.available ? b.weight : -1) - (a.available ? a.weight : -1));

    return html`<${Card}
      title="Confluence checklist"
      right=${props.coverage !== undefined ? "coverage " + (props.coverage * 100).toFixed(0) + "%" : ""}
    >
      ${sorted.length === 0
        ? html`<div className="muted" style=${{ fontSize: "12.5px" }}>
            The checklist is populated when the 4H context is available. Missing data is
            reported as unavailable, never replaced with a guess.
          </div>`
        : html`<div className="factors">
            ${sorted.map(
              (factor) => html`<div className="factor" key=${factor.key}>
                <div className=${"name" + (factor.available ? "" : " off")} title=${factor.detail}>
                  ${factor.label}
                </div>
                <div className=${"fbar" + (factor.available ? "" : " miss")}>
                  <span style=${{ width: (factor.available ? factor.score * 100 : 0) + "%" }}></span>
                </div>
                <div className="w">${(factor.weight * 100).toFixed(0)}w</div>
                <div className="s">
                  ${factor.available ? (factor.score * 100).toFixed(0) : "n/a"}
                </div>
              </div>`
            )}
          </div>`
      }
      ${props.signal && (props.signal.failed_conditions || []).length
        ? html`<details>
            <summary>Blocking conditions (${props.signal.failed_conditions.length})</summary>
            <ul className="note-list">
              ${props.signal.failed_conditions.map(
                (line, index) => html`<li key=${index}>${line}</li>`
              )}
            </ul>
          </details>`
        : null}
    </${Card}>`;
  }

  function BookCard(props) {
    const data = props.orderbook;
    const book = data && data.book;
    const metrics = data && data.metrics;
    const bids = (data && data.bids) || [];
    const asks = (data && data.asks) || [];

    if (!book) {
      return html`<${Card} title="Order book · L2" right="waiting">
        <div className="muted" style=${{ fontSize: "12.5px" }}>
          No depth snapshot yet. Displayed depth is descriptive liquidity, not executed
          volume.
        </div>
      </${Card}>`;
    }

    const maxQty = Math.max(
      1e-9,
      ...bids.slice(0, 10).map((l) => l.quantity),
      ...asks.slice(0, 10).map((l) => l.quantity)
    );

    const level = (row, side) => html`<div className=${"lvl " + side} key=${row.price}>
      <span
        className="bar"
        style=${{ width: Math.max(2, Math.min(100, (row.quantity / maxQty) * 100)) + "%" }}
      ></span>
      <span className="p">${fmtPrice(row.price)}</span>
      <span className="q">${fmtQty(row.quantity)}</span>
    </div>`;

    return html`<${Card}
      title="Order book · L2"
      right=${(metrics && metrics.status) || book.status}
    >
      <div className="book">
        <div className="side">
          <h3>Bids</h3>
          <div className="levels">${bids.slice(0, 10).map((row) => level(row, "bid"))}</div>
        </div>
        <div className="side">
          <h3>Asks</h3>
          <div className="levels">${asks.slice(0, 10).map((row) => level(row, "ask"))}</div>
        </div>
      </div>
      <div className="book-metrics">
        <span>spread ${metrics && metrics.spread_bps !== null ? metrics.spread_bps.toFixed(2) + " bps" : "—"}</span>
        <span>
          imbalance
          <b className=${metrics && metrics.imbalance > 0 ? "trend bullish" : "trend bearish"}>
            ${metrics ? (metrics.imbalance > 0 ? "+" : "") + metrics.imbalance.toFixed(2) : "—"}
          </b>
        </span>
        <span>${(metrics && metrics.pressure) || "—"}</span>
        <span>${(data.walls || []).length} walls</span>
        <span title="Sequence gaps force a resync instead of corrupting the book.">
          seq ${metrics && metrics.sequence_ok ? "ok" : "check"}
        </span>
      </div>
      <div className="quality">
        <${Pill} tone=${metrics && metrics.status === "live" ? "green" : "amber"}>
          ${metrics && metrics.status ? metrics.status : "unknown"}
        </${Pill}>
        <${Pill}>displayed depth ≠ volume</${Pill}>
      </div>
    </${Card}>`;
  }

  function FlowCard(props) {
    const flow = props.orderflow;
    if (!flow || !flow.available) {
      return html`<${Card} title="Order flow · executed" right="no trade feed">
        <div className="muted" style=${{ fontSize: "12.5px" }}>
          ${(flow && flow.detail) ||
            "Aggressive flow is only reported from executed trades. Nothing is inferred from displayed depth."}
        </div>
      </${Card}>`;
    }
    const buy = Math.max(0, Math.min(1, flow.buy_ratio || 0));
    return html`<${Card} title="Order flow · executed" right=${flow.trades + " trades"}>
      <div className="flow-grid">
        <div className="flow-item">
          <div className="k">Delta</div>
          <div className=${"v " + (flow.delta > 0 ? "trend bullish" : "trend bearish")}>
            ${flow.delta > 0 ? "+" : ""}${fmtQty(flow.delta)}
          </div>
        </div>
        <div className="flow-item">
          <div className="k">CVD (session)</div>
          <div className=${"v " + (flow.cvd > 0 ? "trend bullish" : "trend bearish")}>
            ${flow.cvd > 0 ? "+" : ""}${fmtQty(flow.cvd)}
          </div>
        </div>
        <div className="flow-item">
          <div className="k">Absorption</div>
          <div className="v">${flow.absorption || "none"}</div>
        </div>
        <div className="flow-item">
          <div className="k">Divergence</div>
          <div className="v">${flow.divergence || "none"}</div>
        </div>
      </div>
      <div className="ratio-bar">
        <span className="buy" style=${{ width: buy * 100 + "%" }}></span>
        <span className="sell" style=${{ width: (1 - buy) * 100 + "%" }}></span>
      </div>
      <div className="ratio-labels">
        <span>buy ${(buy * 100).toFixed(0)}%</span>
        <span>${flow.pressure || "balanced"}</span>
        <span>sell ${(100 - buy * 100).toFixed(0)}%</span>
      </div>
    </${Card}>`;
  }

  function MtfCard(props) {
    const views = (props.analysis && props.analysis.multi_timeframe) || [];
    return html`<${Card} title="Multi-timeframe context" right="4H is the decision TF">
      ${views.length === 0
        ? html`<div className="muted" style=${{ fontSize: "12.5px" }}>
            Only the mandatory 4H timeframe is enabled, or lower timeframes are still
            loading. 4H drives every signal.
          </div>`
        : html`<div className="mtf">
            ${views.map(
              (view) => html`<div className="mtf-row" key=${view.timeframe}>
                <span className="tf">${view.timeframe.toUpperCase()}</span>
                <span className="detail" title=${view.detail}>
                  ${view.detail || (view.available ? "available" : "data unavailable")}
                </span>
                <span className=${trendClass(view.trend)}>
                  ${view.available ? view.trend.toUpperCase() : "N/A"}
                </span>
              </div>`
            )}
          </div>`
      }
      ${props.analysis
        ? html`<div className="quality">
            <${Pill} tone=${props.analysis.data_quality.ok ? "green" : "amber"}>
              ${props.analysis.data_quality.ok ? "data quality ok" : "data degraded"}
            </${Pill}>
            <${Pill}>missing bars ${props.analysis.data_quality.missing_bars}</${Pill}>
            <${Pill}>
              ${props.analysis.data_quality.age_ms === null
                ? "age unknown"
                : "last bar " + Math.round(props.analysis.data_quality.age_ms / 1000) + "s old"}
            </${Pill}>
          </div>`
        : null}
    </${Card}>`;
  }

  function AlertsCard(props) {
    return html`<${Card} title="Event feed" right=${props.alerts.length + " recent"}>
      ${props.alerts.length === 0
        ? html`<div className="muted" style=${{ fontSize: "12.5px" }}>
            No events yet. Signals, sweeps, structure changes and risk events appear here.
          </div>`
        : html`<div className="alerts">
            ${props.alerts.slice(0, 40).map(
              (event, index) => html`<div className=${"alert " + (event.severity || "info")} key=${index}>
                <div className="head">
                  <span>${event.kind.replaceAll("_", " ")}</span>
                  <span>${clock(event.timestamp)}</span>
                </div>
                <div className="msg">${event.message}</div>
              </div>`
            )}
          </div>`
      }
    </${Card}>`;
  }

  function BacktestCard(props) {
    const [bars, setBars] = useState(1200);
    const [state, setState] = useState({ status: "idle", report: null, error: "" });

    const run = useCallback(() => {
      setState({ status: "running", report: null, error: "" });
      fetchJson(
        "/api/backtest?symbol=" +
          encodeURIComponent(props.symbol) +
          "&timeframe=4h&bars=" +
          bars +
          "&warmup=220"
      )
        .then((report) => setState({ status: "done", report: report, error: "" }))
        .catch((error) => setState({ status: "error", report: null, error: error.message }));
    }, [props.symbol, bars]);

    const report = state.report;
    const metrics = report && report.metrics;

    const metric = (label, value, tone) =>
      html`<div className="metric" key=${label}>
        <div className="k">${label}</div>
        <div className=${"v " + (tone || "")}>${value}</div>
      </div>`;

    return html`<${Card} title="Backtest · closed candles" right="hypothetical">
      <div className="backtest-controls">
        <select value=${bars} onChange=${(event) => setBars(Number(event.target.value))}>
          <option value=${600}>600 bars</option>
          <option value=${1200}>1,200 bars</option>
          <option value=${2000}>2,000 bars</option>
          <option value=${3000}>3,000 bars</option>
        </select>
        <button className="btn" onClick=${run} disabled=${state.status === "running"}>
          ${state.status === "running" ? "Running…" : "Run backtest"}
        </button>
        <span className="faint" style=${{ fontSize: "11px" }}>
          fees + slippage + stop-first
        </span>
      </div>
      ${state.error ? html`<div className="error-box">${state.error}</div>` : null}
      ${metrics
        ? html`<div>
            <div className="metrics">
              ${metric("net P&L", fmtNum(metrics.net_pnl, 2), metrics.net_pnl >= 0 ? "pos" : "neg")}
              ${metric("return", fmtPct(metrics.total_return * 100), metrics.total_return >= 0 ? "pos" : "neg")}
              ${metric("win rate", (metrics.win_rate * 100).toFixed(1) + "%")}
              ${metric("profit factor", metrics.profit_factor === null ? "—" : metrics.profit_factor.toFixed(2))}
              ${metric("max drawdown", (metrics.max_drawdown * 100).toFixed(2) + "%")}
              ${metric("avg R", metrics.average_r.toFixed(2))}
              ${metric("trades", metrics.trades)}
              ${metric("max losing streak", metrics.max_consecutive_losses)}
            </div>
            <div className="quality">
              <${Pill}>${report.bars} bars</${Pill}>
              <${Pill}>${report.counts.signals_generated} signals</${Pill}>
              <${Pill}>${report.counts.orders_filled} filled</${Pill}>
              <${Pill} tone="amber">small samples are not proof</${Pill}>
            </div>
            <table className="table">
              <thead>
                <tr>
                  <th>dir</th>
                  <th>entry</th>
                  <th>exit</th>
                  <th>R</th>
                  <th>P&L</th>
                  <th>reason</th>
                </tr>
              </thead>
              <tbody>
                ${(report.trades || [])
                  .slice(-10)
                  .reverse()
                  .map(
                    (trade, index) => html`<tr key=${index}>
                      <td className=${trade.direction === "LONG" ? "trend bullish" : "trend bearish"}>
                        ${trade.direction}
                      </td>
                      <td>${fmtPrice(trade.entry)}</td>
                      <td>${clock(trade.exit_time)}</td>
                      <td>${trade.r_multiple.toFixed(2)}</td>
                      <td className=${trade.pnl >= 0 ? "trend bullish" : "trend bearish"}>
                        ${fmtNum(trade.pnl, 2)}
                      </td>
                      <td>${trade.exit_reason}</td>
                    </tr>`
                  )}
              </tbody>
            </table>
            <details>
              <summary>Assumptions and limitations</summary>
              <ul className="note-list">
                <li>Entry: ${report.assumptions.entry}.</li>
                <li>${report.assumptions.fills}.</li>
                <li>${report.assumptions.fees}; slippage ${report.assumptions.slippage_bps} bps.</li>
                <li>${report.assumptions.partials}.</li>
                ${(report.notes || []).map((note, index) => html`<li key=${index}>${note}</li>`)}
                <li>${report.disclaimer}</li>
              </ul>
            </details>
          </div>`
        : null}
    </${Card}>`;
  }

  // ---------------------------------------------------------------- //
  // App
  // ---------------------------------------------------------------- //
  function App() {
    const [symbol, setSymbol] = useState("BTCUSDT");
    const [connection, setConnection] = useState("connecting");
    const [health, setHealth] = useState(null);
    const [config, setConfig] = useState(null);
    const [analysis, setAnalysis] = useState(null);
    const [signal, setSignal] = useState(null);
    const [orderbook, setOrderbook] = useState(null);
    const [orderflow, setOrderflow] = useState(null);
    const [signalsSnapshot, setSignalsSnapshot] = useState(null);
    const [alerts, setAlerts] = useState([]);
    const [quotes, setQuotes] = useState([]);
    const [error, setError] = useState("");
    const [candles, setCandles] = useState(null);
    const [latestCandle, setLatestCandle] = useState(null);
    const [chartStatus, setChartStatus] = useState("loading");
    const [lastUpdate, setLastUpdate] = useState(null);

    const watchlist = useMemo(() => {
      const fromHealth = health && health.watchlist;
      const fromConfig = config && config.settings && config.settings.watchlist;
      const list = (fromHealth && fromHealth.length && fromHealth) || fromConfig || [
        "BTCUSDT",
        "ETHUSDT",
        "SOLUSDT",
      ];
      return list.slice(0, 8);
    }, [health, config]);

    const currentQuote = useMemo(
      () => quotes.find((q) => q.symbol === symbol) || null,
      [quotes, symbol]
    );

    // Config and health bootstrap.
    useEffect(() => {
      let cancelled = false;
      Promise.all([
        fetchJson("/api/config").catch(() => null),
        fetchJson("/api/health").catch(() => null),
        fetchJson("/api/alerts?limit=40").catch(() => ({ alerts: [] })),
      ]).then(([cfg, hlt, alertPayload]) => {
        if (cancelled) return;
        if (cfg) setConfig(cfg);
        if (hlt) setHealth(hlt);
        if (alertPayload && alertPayload.alerts) setAlerts(alertPayload.alerts);
      });
      return () => {
        cancelled = true;
      };
    }, []);

    // Candles for the chart, reloaded on symbol change.
    useEffect(() => {
      let cancelled = false;
      setChartStatus("loading");
      setCandles(null);
      setLatestCandle(null);
      fetchJson(
        "/api/market/candles?symbol=" +
          encodeURIComponent(symbol) +
          "&timeframe=4h&limit=420"
      )
        .then((payload) => {
          if (cancelled) return;
          setCandles(payload.candles || []);
          setChartStatus("ready");
        })
        .catch((err) => {
          if (cancelled) return;
          setChartStatus("error");
          setError(err.message);
        });
      return () => {
        cancelled = true;
      };
    }, [symbol]);

    const handleMessage = useCallback((message) => {
      if (!message || !message.type) return;
      if (message.type === "snapshot") {
        setAnalysis(message.analysis);
        setSignal(message.signal);
        setOrderbook(message.orderbook);
        setOrderflow(message.orderflow);
        setSignalsSnapshot(message.signals);
        if (message.health) setHealth(message.health);
        if (message.quotes) setQuotes(message.quotes);
        setLastUpdate(Date.now());
        setConnection("open");
        setError("");
        return;
      }
      if (message.type === "signal") {
        setSignal(message.signal);
        setLastUpdate(Date.now());
        return;
      }
      if (message.type === "analysis") {
        setAnalysis(message);
        setLastUpdate(Date.now());
        return;
      }
      if (message.type === "candle") {
        setLatestCandle(message.candle);
        setLastUpdate(Date.now());
        return;
      }
      if (message.type === "orderbook") {
        setOrderbook(message.orderbook);
        return;
      }
      if (message.type === "orderflow") {
        setOrderflow(message.orderflow);
        return;
      }
      if (message.type === "alert") {
        setAlerts((current) => [message.alert].concat(current).slice(0, 120));
        return;
      }
      if (message.type === "health") {
        setHealth(message.health);
        return;
      }
      if (message.type === "quotes") {
        setQuotes(message.quotes || []);
        return;
      }
    }, []);

    // WebSocket with bounded reconnects.
    useEffect(() => {
      let socket = null;
      let retryTimer = null;
      let disposed = false;

      const connect = () => {
        const protocol = location.protocol === "https:" ? "wss" : "ws";
        const url =
          protocol + "://" + location.host + "/ws?symbol=" + encodeURIComponent(symbol);
        setConnection("connecting");
        try {
          socket = new WebSocket(url);
        } catch (err) {
          setConnection("closed");
          retryTimer = setTimeout(connect, WS_RETRY_MS);
          return;
        }
        socket.onopen = () => setConnection("open");
        socket.onmessage = (event) => {
          try {
            handleMessage(JSON.parse(event.data));
          } catch (err) {
            /* ignore malformed frame */
          }
        };
        socket.onerror = () => setConnection("closed");
        socket.onclose = () => {
          setConnection("closed");
          if (!disposed) retryTimer = setTimeout(connect, WS_RETRY_MS);
        };
      };

      connect();
      return () => {
        disposed = true;
        clearTimeout(retryTimer);
        if (socket) socket.close();
      };
    }, [symbol, handleMessage]);

    // REST fallback so a blocked WebSocket still shows fresh analysis.
    useEffect(() => {
      if (connection === "open") return undefined;
      let cancelled = false;
      const poll = () => {
        fetchJson("/api/snapshot?symbol=" + encodeURIComponent(symbol))
          .then((payload) => {
            if (cancelled) return;
            handleMessage(payload);
          })
          .catch(() => {});
      };
      poll();
      const timer = setInterval(poll, REST_POLL_MS);
      return () => {
        cancelled = true;
        clearInterval(timer);
      };
    }, [connection, symbol, handleMessage]);

    useEffect(() => {
      if (!error) return;
      const timer = setTimeout(() => setError(""), 20000);
      return () => clearTimeout(timer);
    }, [error]);

    const coverage = useMemo(() => {
      if (!signal || !signal.factors) return undefined;
      const total = signal.factors.reduce((sum, f) => sum + f.weight, 0) || 1;
      const available = signal.factors
        .filter((f) => f.available)
        .reduce((sum, f) => sum + f.weight, 0);
      return available / total;
    }, [signal]);

    const connLabel =
      connection === "open" ? "LIVE" : connection === "connecting" ? "CONNECTING" : "RECONNECTING";

    return html`<div className="shell">
      <header className="topbar">
        <div className="brand">
          <div className="brand-mark">LI</div>
          <div>
            <h1>Liquidity Intelligence AI</h1>
            <p>SMC · liquidity · L2 order flow · 4H primary</p>
          </div>
        </div>

        <div className="symbols">
          ${watchlist.map(
            (item) => html`<button
              key=${item}
              className=${"sym-btn" + (item === symbol ? " active" : "")}
              onClick=${() => {
                setSymbol(item);
                setAnalysis(null);
                setSignal(null);
                setOrderbook(null);
                setOrderflow(null);
                setError("");
              }}
            >
              ${item}
            </button>`
          )}
        </div>

        <div className="status-cluster">
          <div className="conn">
            <span className=${"dot" + (connection === "open" ? " live" : connection === "connecting" ? " wait" : "")}></span>
            ${connLabel}
            <span className="faint">· ${ago(lastUpdate)}</span>
          </div>
          <span className="readonly">read-only · no orders</span>
        </div>
      </header>

      ${error ? html`<div className="error-box">${error}</div>` : null}

      <main className="grid">
        <div className="col">
          <${SignalCard}
            symbol=${symbol}
            exchange=${(analysis && analysis.exchange) || (config && config.settings && config.settings.exchange) || "binance"}
            signal=${signal}
            analysis=${analysis}
            quote=${currentQuote}
          />
          <${ChartCard}
            candles=${candles}
            analysis=${analysis}
            signal=${signal}
            status=${chartStatus}
            latestCandle=${latestCandle}
          />
          <${PlanCard} signal=${signal} analysis=${analysis} />
          <${ChecklistCard} signal=${signal} coverage=${coverage} />
        </div>

        <div className="col">
          <${BookCard} orderbook=${orderbook} />
          <${FlowCard} orderflow=${orderflow} />
          <${MtfCard} analysis=${analysis} />
          <${AlertsCard} alerts=${alerts} />
          <${BacktestCard} symbol=${symbol} />
        </div>
      </main>

      <footer className="footer">
        <div>
          Research tool · weighted scores are rule-based checklists, not probabilities ·
          signals can be wrong · not financial advice.
        </div>
        <div className="mono">
          ${(health && health.exchange) || "binance"} ·
          ${health && health.ws_connected && health.ws_connected[symbol] ? "exchange WS live" : "REST polling"} ·
          ${lastUpdate ? "updated " + clock(lastUpdate) : "waiting"}
        </div>
      </footer>
    </div>`;
  }

  const root = ReactDOM.createRoot(document.getElementById("root"));
  root.render(html`<${App} />`);
})();
