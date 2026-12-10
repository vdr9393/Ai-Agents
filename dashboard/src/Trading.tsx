import { useCallback, useEffect, useRef, useState } from "react";
import { trading, type Metrics, type StrategyResult, type Trade, type TradingRun } from "./api";
import { errText, Feed, OfficeView, useGoal } from "./App";

const RUNNING = ["queued", "fetching_data", "proposing", "backtesting", "risk_review", "deciding"];
const usd = (v: number, sign = false) => {
  const r = Math.round(v * 100) / 100;
  return `${sign && r > 0 ? "+" : r < 0 ? "−" : ""}$${Math.abs(r).toFixed(2)}`;
};
const pct = (v: number) => `${v > 0 ? "+" : ""}${v.toFixed(2)}%`;
const tone = (v: number) => (v >= 0.005 ? "up" : v <= -0.005 ? "down" : "");
const when = (ts: number) => new Date(ts * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });

export default function Trading({ onError }: { onError: (m: string) => void }) {
  const [runs, setRuns] = useState<TradingRun[]>([]);
  const [sel, setSel] = useState<number | null>(null);
  const [run, setRun] = useState<TradingRun | null>(null);

  const loadRuns = useCallback(async () => {
    try { const r = await trading.runs(); setRuns(r); setSel((c) => c ?? r[0]?.id ?? null); }
    catch (e) { onError(errText(e)); }
  }, [onError]);
  useEffect(() => { loadRuns(); const t = setInterval(loadRuns, 5000); return () => clearInterval(t); }, [loadRuns]);

  useEffect(() => {
    setRun(null);
    if (sel == null) return;
    let stop = false;
    const tick = () => trading.run(sel).then((r) => { if (!stop) setRun(r); }).catch(() => {});
    tick();
    const t = setInterval(tick, 2000);
    return () => { stop = true; clearInterval(t); };
  }, [sel]);

  const goal = useGoal(run?.goal_id ?? null);

  return (
    <main className="company trading">
      <section className="left">
        <div className="card disclaimer">
          <b>Practice only.</b> Virtual money, no broker, no real orders. No strategy can promise zero
          losses: stop-losses cap a loss but price can gap past them, and fees eat small accounts. The
          team's "test days" result shows what a strategy would have done on recent days it wasn't chosen on.
          Past results don't predict future ones.
        </div>
        {run ? <RunView run={run} onError={onError} onChange={setRun} /> :
          <NewRun onCreated={(r) => { setSel(r.id); loadRuns(); }} onError={onError} />}
      </section>
      <section className="right">
        <div className="card">
          <h2>Desk runs</h2>
          <select value={sel ?? ""} onChange={(e) => setSel(Number(e.target.value) || null)} style={{ width: "100%" }}>
            {runs.length === 0 && <option value="">No runs yet</option>}
            {runs.map((r) => <option key={r.id} value={r.id}>#{r.id} ${r.starting_cash} · {r.status.replaceAll("_", " ")}</option>)}
          </select>
        </div>
        {run && <OfficeView onEvents={goal.onEvents} deployed={false} goalId={run.goal_id} />}
        <Feed events={goal.events} />
        {run && <NewRun compact onCreated={(r) => { setSel(r.id); loadRuns(); }} onError={onError} />}
      </section>
    </main>
  );
}

function NewRun({ onCreated, onError, compact }: { onCreated: (r: TradingRun) => void; onError: (m: string) => void; compact?: boolean }) {
  const [cash, setCash] = useState(20);
  const [symbols, setSymbols] = useState("SPY, QQQ, AAPL, NVDA, BTC-USD, ETH-USD");
  const [days, setDays] = useState(20);
  const [busy, setBusy] = useState(false);
  const go = async () => {
    setBusy(true);
    try { onCreated(await trading.create(cash, symbols.split(/[\s,]+/).filter(Boolean), days)); }
    catch (e) { onError(errText(e)); } finally { setBusy(false); }
  };
  return (
    <div className="card">
      <h2>{compact ? "New desk run" : "Start the paper-trading desk"}</h2>
      {!compact && <p className="muted">The quant proposes strategies, every one is backtested on older days and then tested on the
        most recent days, the risk officer approves or rejects, and the CEO picks one to paper trade, or stays in cash.</p>}
      <label className="field">Virtual starting cash ($)<input type="number" min={1} value={cash} onChange={(e) => setCash(Number(e.target.value))} /></label>
      <label className="field">Watchlist (stocks, ETFs, crypto as BTC-USD)<input value={symbols} onChange={(e) => setSymbols(e.target.value)} /></label>
      <label className="field">Days of 5-minute history<input type="number" min={5} max={59} value={days} onChange={(e) => setDays(Number(e.target.value))} /></label>
      <button disabled={busy || cash <= 0 || !symbols.trim()} onClick={go}>Open the desk</button>
    </div>
  );
}

function RunView({ run, onError, onChange }: { run: TradingRun; onError: (m: string) => void; onChange: (r: TradingRun) => void }) {
  const synthetic = Object.entries(run.data_sources).filter(([, s]) => s.startsWith("synthetic")).map(([k]) => k);
  const chosen = run.decision?.chosen ?? null;
  const [busy, setBusy] = useState(false);
  const live = async (start: boolean) => {
    setBusy(true);
    try { onChange(await (start ? trading.startLive(run.id) : trading.stopLive(run.id))); }
    catch (e) { onError(errText(e)); } finally { setBusy(false); }
  };
  return (
    <>
      <div className="card goal">
        <div className="row">
          <h2>Desk run #{run.id}: ${run.starting_cash} virtual</h2>
          <span className={`pill ${run.status}`}>{run.status.replaceAll("_", " ")}</span>
          {RUNNING.includes(run.status) && <span className="muted">working…</span>}
        </div>
        {run.periods.train && <p>Chosen on {run.periods.train_days} days ({run.periods.train[0]} → {run.periods.train[1]}),
          tested on the {run.periods.test_days} most recent days ({run.periods.test![0]} → {run.periods.test![1]}).</p>}
        {synthetic.length > 0 && <p className="warn">Synthetic (made-up) prices for {synthetic.join(", ")}: the live data
          source was unreachable or MARKET_DATA=synthetic. Treat these results as a demo of the process, not of the market.</p>}
        {run.error && <p className="err">{run.error}</p>}
      </div>

      {run.decision && (
        <div className={`card ${chosen ? "attention" : ""}`}>
          <h2>{chosen ? `CEO pick: ${chosen.name} on ${chosen.symbol}` : "CEO decision: stay in cash"}</h2>
          <p>{run.decision.message_to_owner}</p>
          <p className="muted">{run.decision.rationale}</p>
          {chosen && <>
            <Tiles m={chosen.test} label="On the test days" />
            {chosen.test_equity && <EquityChart points={chosen.test_equity} start={run.starting_cash}
              title={`Virtual account value on the test days, ${chosen.symbol}, ${chosen.name}`} />}
            <p className="muted">Buy-and-hold {chosen.symbol} on the same days: {usd(chosen.baseline_test.pnl, true)} ({pct(chosen.baseline_test.return_pct)}).</p>
          </>}
        </div>
      )}

      {chosen && (
        <div className="card">
          <div className="row">
            <h2>Live paper trading</h2>
            <div className="spacer" />
            {run.live?.running
              ? <button className="reject" disabled={busy} onClick={() => live(false)}>Stop</button>
              : <button className="approve" disabled={busy} onClick={() => live(true)}>{run.live ? "Resume" : "Start"} with ${run.starting_cash} virtual</button>}
          </div>
          {!run.live && <p className="muted">Runs the CEO's pick on new 5-minute bars as they arrive (delayed public data), with the
            same risk rules. Still virtual money.</p>}
          {run.live && <>
            <p className="muted">{run.live.symbol} · data: {run.live.source}{run.live.source.startsWith("synthetic") ? " (fast-forward: one made-up bar every few seconds)" : ""}
              {run.live.error && <span className="err"> · last poll failed: {run.live.error}</span>}</p>
            <Tiles m={run.live.metrics} label="Live paper account" />
            {run.live.metrics.open_position && <p>Holding {run.live.metrics.open_position.qty.toFixed(6)} @ {run.live.metrics.open_position.entry.toFixed(4)},
              stop {run.live.metrics.open_position.stop.toFixed(4)}{run.live.metrics.open_position.target ? `, target ${run.live.metrics.open_position.target.toFixed(4)}` : ""}</p>}
            {run.live.equity && run.live.equity.length > 1 &&
              <EquityChart points={run.live.equity} start={run.starting_cash} title="Live virtual account value" />}
            {run.live.trades && <Trades trades={run.live.trades} />}
          </>}
        </div>
      )}

      {(run.rounds ?? []).slice().reverse().map((rd) => <RoundView key={rd.round} rd={rd} chosenId={rd.round === (run.rounds?.length ?? 0) ? run.decision?.strategy_id : undefined} />)}
      {chosen?.test_trades && chosen.test_trades.length > 0 && (
        <div className="card"><h2>Trades on the test days ({chosen.name})</h2><Trades trades={chosen.test_trades} /></div>)}
    </>
  );
}

function Tiles({ m, label }: { m: Metrics; label: string }) {
  return (
    <div className="tiles" aria-label={label}>
      <div><small>Account</small><b>{usd(m.equity)}</b></div>
      <div><small>Profit / loss</small><b className={tone(m.pnl)}>{usd(m.pnl, true)}</b><small>{pct(m.return_pct)}</small></div>
      <div><small>Worst drop</small><b>{m.max_drawdown_pct.toFixed(2)}%</b></div>
      <div><small>Trades</small><b>{m.trades}</b><small>{m.win_rate_pct.toFixed(0)}% winners</small></div>
      <div><small>Fees paid</small><b>{usd(m.fees_paid)}</b></div>
    </div>
  );
}

function RoundView({ rd, chosenId }: { rd: { round: number; market_view: string; results: StrategyResult[]; review: { summary: string; warnings_for_owner: string[]; verdicts: { strategy_id: number; approved: boolean; concerns: string[] }[] } }; chosenId?: number }) {
  const v = Object.fromEntries(rd.review.verdicts.map((x) => [x.strategy_id, x]));
  return (
    <div className="card">
      <h2>Round {rd.round}: strategies the team tested</h2>
      <p className="muted">Quant: {rd.market_view}</p>
      <div className="tablewrap">
        <table className="strats">
          <thead><tr><th>#</th><th>Strategy</th><th>Symbol</th><th title="Return on the days used to choose it">Train</th>
            <th title="Return on the recent days it never saw">Test</th><th>Test $</th><th>Trades</th><th>Win</th><th>Worst drop</th>
            <th title="Buy at the open, sell at the close, each test day">Hold $</th><th>Risk officer</th></tr></thead>
          <tbody>
            {rd.results.map((r) => {
              const verdict = v[r.strategy_id];
              return (
                <tr key={r.strategy_id} className={r.strategy_id === chosenId ? "chosen" : ""}>
                  <td>{r.strategy_id}</td>
                  <td title={`${r.kind} ${JSON.stringify(r.params)}\nstop ${r.risk.stop_loss_pct}% · take-profit ${r.risk.take_profit_pct}% · ${r.rationale}`}>{r.name}<small> {r.kind}</small></td>
                  <td>{r.symbol}</td>
                  <td className={tone(r.train.return_pct)}>{pct(r.train.return_pct)}</td>
                  <td className={tone(r.test.return_pct)}>{pct(r.test.return_pct)}</td>
                  <td className={tone(r.test.pnl)}>{usd(r.test.pnl, true)}</td>
                  <td>{r.test.trades}</td>
                  <td>{r.test.win_rate_pct.toFixed(0)}%</td>
                  <td>{r.test.max_drawdown_pct.toFixed(1)}%</td>
                  <td className={tone(r.baseline_test.pnl)}>{usd(r.baseline_test.pnl, true)}</td>
                  <td>{verdict?.approved ? "✓ approved" : "✗ " + (verdict?.concerns.join("; ") || "rejected")}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p>{rd.review.summary}</p>
      {rd.review.warnings_for_owner.length > 0 && <ul className="muted">{rd.review.warnings_for_owner.map((w, i) => <li key={i}>{w}</li>)}</ul>}
    </div>
  );
}

function Trades({ trades }: { trades: Trade[] }) {
  const rows = trades.slice(-20).reverse();
  return (
    <div className="tablewrap">
      <table className="strats">
        <thead><tr><th>Time</th><th>Side</th><th>Price</th><th>Value</th><th>P&amp;L</th><th>Why</th></tr></thead>
        <tbody>{rows.map((t, i) => (
          <tr key={i}><td>{when(t.ts)}</td><td>{t.side}</td><td>{t.price.toFixed(4)}</td><td>{usd(t.value)}</td>
            <td className={t.pnl != null ? tone(t.pnl) : ""}>{t.pnl != null ? usd(t.pnl, true) : ""}</td><td>{t.why}</td></tr>))}</tbody>
      </table>
    </div>
  );
}

/** One series (account value) with a dashed starting-cash reference and a hover crosshair. */
function EquityChart({ points, start, title }: { points: [number, number][]; start: number; title: string }) {
  const W = 720, H = 200, P = { l: 52, r: 12, t: 12, b: 22 };
  const [hover, setHover] = useState<number | null>(null);
  const ref = useRef<SVGSVGElement>(null);
  if (points.length < 2) return null;
  const vals = points.map((p) => p[1]);
  const lo = Math.min(start, ...vals), hi = Math.max(start, ...vals);
  const pad = (hi - lo || 1) * 0.1;
  const y0 = lo - pad, y1 = hi + pad;
  const x = (i: number) => P.l + (i / (points.length - 1)) * (W - P.l - P.r);
  const y = (v: number) => P.t + (1 - (v - y0) / (y1 - y0)) * (H - P.t - P.b);
  const path = points.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p[1]).toFixed(1)}`).join("");
  const ticks = [y0 + pad, (y0 + y1) / 2, y1 - pad];
  const last = vals[vals.length - 1];
  const move = (e: React.MouseEvent) => {
    const r = ref.current!.getBoundingClientRect();
    const px = ((e.clientX - r.left) / r.width) * W;
    setHover(Math.max(0, Math.min(points.length - 1, Math.round(((px - P.l) / (W - P.l - P.r)) * (points.length - 1)))));
  };
  return (
    <figure className="equity">
      <figcaption>{title}</figcaption>
      <svg ref={ref} viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`${title}: from ${usd(start)} to ${usd(last)}`}
        onMouseMove={move} onMouseLeave={() => setHover(null)}>
        {ticks.map((t, i) => <g key={i}>
          <line x1={P.l} x2={W - P.r} y1={y(t)} y2={y(t)} className="grid" />
          <text x={P.l - 6} y={y(t) + 4} textAnchor="end" className="axis">${t.toFixed(2)}</text></g>)}
        <line x1={P.l} x2={W - P.r} y1={y(start)} y2={y(start)} className="ref" />
        <text x={W - P.r} y={y(start) - 4} textAnchor="end" className="axis">start {usd(start)}</text>
        <path d={path} className="line" />
        <text x={P.l} y={H - 6} className="axis">{when(points[0][0])}</text>
        <text x={W - P.r} y={H - 6} textAnchor="end" className="axis">{when(points[points.length - 1][0])}</text>
        {hover != null && <g>
          <line x1={x(hover)} x2={x(hover)} y1={P.t} y2={H - P.b} className="cross" />
          <circle cx={x(hover)} cy={y(points[hover][1])} r={4} className="dot" />
        </g>}
      </svg>
      {hover != null && <div className="tip" style={{ left: `${(x(hover) / W) * 100}%` }}>
        <b>{usd(points[hover][1])}</b> <span className={tone(points[hover][1] - start)}>{usd(points[hover][1] - start, true)}</span><br />
        <small>{when(points[hover][0])}</small></div>}
    </figure>
  );
}
