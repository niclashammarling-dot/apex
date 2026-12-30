import React, { useState, useEffect, useMemo } from "react";
import "../apex-dashboard.css";
import BacktestPanel from "./BacktestPanel.jsx";
import Names from "./NameMap.jsx";
import OverviewPyramid from "./OverviewPyramid.jsx";
import TradeLog      from "./TradeLog.jsx";
import MarketWindowPanel from "./MarketWindowPanel.jsx";
import LiveRejectionsPanel from "./LiveRejectionsPanel.jsx";
import SignalFreshnessPanel from "./SignalFreshnessPanel.jsx";
import SentimentPanel from "./SentimentPanel.jsx";
import ReviewPanel from "./ReviewPanel.jsx";
import L3ShadowPanel from "./L3ShadowPanel.jsx";
import ShadowsPanel from "./ShadowsPanel.jsx";
import PnlCalendar from "./PnlCalendar.jsx";
import ExceptionCensusPanel from "./ExceptionCensusPanel.jsx";

// One lookup per book (REAL tab phase 1, 2026-12-18): D.books[mode]. A missing book is an empty object with the
// mode as its label and an offline reason, never another book's data.
export const bookOf = (D, mode) => D?.books?.[mode] ?? { label: String(mode).toUpperCase(), offline: "no data for this book" };

function OfflineCard({ title, book }) {
  return (
    <div className="t-card">
      <div className="t-card-head"><div className="t-card-title">{title} · {book.label}</div><span className="t-meta" style={{ color: "var(--t-red)" }}>OFFLINE</span></div>
      <div className="t-card-body t-meta" style={{ fontFamily: "var(--mono)", fontSize: 12 }}>{book.offline}</div>
    </div>
  );
}
import EntryFillsPanel from "./EntryFillsPanel.jsx";
import CriticalLedgerPanel from "./CriticalLedgerPanel.jsx";
import WeekendBundlePanel from "./WeekendBundlePanel.jsx";
import GateCapacityPanel from "./GateCapacityPanel.jsx";
import ConfigChangesPanel from "./ConfigChangesPanel.jsx";
import LiveConfigPanel from "./LiveConfigPanel.jsx";
import DemoConfigPanel from "./DemoConfigPanel.jsx";
import RosterPanel from "./RosterPanel.jsx";
import M4ResetPanel from "./M4ResetPanel.jsx";
import SectorRotation from "./SectorRotation.jsx";
import RotationForecast from "./RotationForecast.jsx";
import { ChallengerCard, LevelBar, RiskCard, StatusLine, TodayCard, WALK_ENDED, useCockpit } from "./Cockpit.jsx";
import { withLevels } from "../risk.js";
import { stockholm } from "../stockholm.js";
import Watchlist     from "./Watchlist.jsx";
import DemoTradeLog  from "./DemoTradeLog.jsx";
import LiveTradeLog  from "./LiveTradeLog.jsx";
import LiveOrderLog  from "./LiveOrderLog.jsx";
import HoverTooltip, { TipRow, TipHeader } from "./HoverTooltip.jsx";
import { COMPANY_NAMES } from "../companyNames.js";
import { niceTicks } from "../niceTicks.js";
import { signalMeta } from "../meaning.js";

const fmt$ = (n, d = 2) => "$" + Math.abs(n).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
const fmtPct = (n, d = 2) => (n >= 0 ? "+" : "−") + Math.abs(n * 100).toFixed(d) + "%";
// With its sign: fmt$ drops it, and an unrealized loss read "$0.26" (2026-12-22).
const fmtSigned = n => (n < 0 ? "−" : "") + fmt$(n);
const cls = (...a) => a.filter(Boolean).join(" ");

function EquityHero({ D, mode }) {
  const book = bookOf(D, mode);
  if (book.offline) return <OfflineCard title="EQUITY" book={book} />;
  const eq = book.equity;
  if (!eq || eq.length < 2) {
    return (
      <div className="t-card">
        <div className="t-card-head"><div className="t-card-title">EQUITY · {book.label}</div></div>
        <div className="t-card-body" style={{ color: "var(--t-text-2)", fontFamily: "var(--mono)", fontSize: 12 }}>{eq ? "No equity data" : "…"}</div>
      </div>
    );
  }
  const w = 760, h = 200;
  const vals = eq.map(p => p.value);
  const min = Math.min(...vals), max = Math.max(...vals);
  const axis = niceTicks(min, max);        // round values, evenly spaced (Niclas 2026-12-22)
  const yMin = axis.lo, yMax = axis.hi;
  const x = i => (i / (eq.length - 1)) * w;
  const y = v => h - ((v - yMin) / (yMax - yMin)) * h;
  const start = eq[0].value, end = eq[eq.length - 1].value;
  const pnl = end - start, pct = pnl / start;
  const path = eq.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)} ${y(p.value).toFixed(1)}`).join(" ");
  const fillPath = path + ` L${w} ${h} L0 ${h} Z`;
  const peakIdx = eq.reduce((m, p, i) => p.value > eq[m].value ? i : m, 0);
  const peak = eq[peakIdx].value;
  // Axis ticks: y at each round step, top to floor; x at up to 5 evenly spaced points that carry a date.
  const yTicks = axis.ticks.map(v => ({ g: (yMax - v) / (yMax - yMin), v }));
  const nX = Math.min(5, eq.length);
  const oneYear = new Set(eq.map(p => /^\d{4}-/.exec(p.ts ?? "")?.[0]).filter(Boolean)).size <= 1;
  const xTicks = [...new Set(Array.from({ length: nX }, (_, k) => Math.round(k * (eq.length - 1) / (nX - 1))))]
    .map(i => {
      const dated = eq[i].ts && /^\d{4}-\d{2}-\d{2}/.test(eq[i].ts);
      // undated ends: the starting balance and the mark-to-market point (adaptEquity's mtm)
      // the year only when the curve spans more than one: five full dates overlap in the narrow card
      const label = dated ? (oneYear ? eq[i].ts.slice(5, 10) : eq[i].ts.slice(2, 10)) : i === 0 ? "START" : eq[i].mtm ? "NOW" : null;
      return { i, f: i / (eq.length - 1), label };
    })
    .filter(t => t.label);

  // Duration: calendar days from first closed trade to today
  const closedPts = eq.filter(p => p.ts && /^\d{4}-\d{2}-\d{2}/.test(p.ts));
  const firstTs = closedPts[0]?.ts;
  const calDays = firstTs ? Math.round((Date.now() - new Date(firstTs).getTime()) / 86400000) : null;

  // MTD: last closed-trade point before the current month as baseline
  const curYM = new Date().toISOString().slice(0, 7);
  const mtdBase = [...closedPts].reverse().find(p => p.ts.slice(0, 7) < curYM);
  const mtdPct = mtdBase ? (end - mtdBase.value) / mtdBase.value : null;

  return (
    <div className="t-card">
      <div className="t-card-head">
        <div className="t-card-title">EQUITY · {book.label}</div>
        <div className="t-row" style={{ gap: 18 }}>
          {calDays != null && <span className="t-meta">{calDays}D</span>}
          {mtdPct != null && <span className="t-meta">MTD · {fmtPct(mtdPct)}</span>}
        </div>
      </div>
      <div className="t-card-body" style={{ paddingTop: 14 }}>
        <div className="t-row" style={{ justifyContent: "space-between", alignItems: "baseline", marginBottom: 10 }}>
          <div>
            <div className="t-num-xl">{fmt$(end)}</div>
            <div style={{ marginTop: 2, fontSize: 12, fontFamily: "var(--mono)", whiteSpace: "nowrap" }}>
              <span className={pnl >= 0 ? "t-pos" : "t-neg"}>{pnl >= 0 ? "+" : "−"}{fmt$(Math.abs(pnl)).replace("$","")}</span>
              <span className="t-meta" style={{ marginLeft: 6 }}>{fmtPct(pct)}</span>
            </div>
          </div>
          <div style={{ textAlign: "right", whiteSpace: "nowrap" }}>
            <div className="t-meta">START {fmt$(start, 0)}</div>
            <div className="t-meta">PEAK {fmt$(peak, 0)}</div>
            <div className="t-meta">FROM PEAK <span className="t-neg">{((peak - end)/peak * -100).toFixed(2)}%</span></div>
          </div>
        </div>
        {/* Axes as an HTML overlay (INDEX "APEX dashboard: equity curve gets axis lines and numbers", option b,
            2026-12-18): the SVG scales non-uniformly (preserveAspectRatio="none"), which would stretch SVG text, so the
            numbers sit in HTML positioned in % of the same box. y: $ at each gridline, round and evenly spaced (niceTicks);
            x: dates of 5 evenly spaced points (the curve is spaced by point, not by time). */}
        <div style={{ position: "relative", paddingLeft: 64 }}>
        <div style={{ position: "absolute", left: 0, top: 0, width: 58, height: h }}>
          {yTicks.map(t => (
            <div key={t.g} className="t-meta" style={{ position: "absolute", right: 0, top: `${t.g * 100}%`,
              transform: "translateY(-50%)", fontFamily: "var(--mono)", fontSize: 10 }}>
              {fmt$(t.v, axis.step < 1 ? 2 : 0)}
            </div>
          ))}
        </div>
        <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" style={{ width: "100%", height: h, display: "block" }}>
          <defs>
            <linearGradient id="t-eq-fill" x1="0" x2="0" y1="0" y2="1">
              <stop offset="0%" stopColor="var(--t-accent)" stopOpacity="0.28" />
              <stop offset="100%" stopColor="var(--t-accent)" stopOpacity="0" />
            </linearGradient>
          </defs>
          {yTicks.filter(t => t.g < 1).map(t => (
            <line key={t.v} x1="0" x2={w} y1={h * t.g} y2={h * t.g} stroke="var(--t-text-3)" strokeOpacity="0.4" vectorEffect="non-scaling-stroke" />
          ))}
          <line x1="0" x2={w} y1={h - 0.5} y2={h - 0.5} stroke="var(--t-text-3)" vectorEffect="non-scaling-stroke" />
          <line x1="0.5" x2="0.5" y1="0" y2={h} stroke="var(--t-text-3)" vectorEffect="non-scaling-stroke" />
          <path d={fillPath} fill="url(#t-eq-fill)" />
          <path d={path} fill="none" stroke="var(--t-accent)" strokeWidth="1.5" />
          <circle cx={x(eq.length - 1)} cy={y(end)} r="3" fill="var(--t-accent)" />
          <circle cx={x(eq.length - 1)} cy={y(end)} r="6" fill="none" stroke="var(--t-accent)" strokeOpacity="0.4">
            <animate attributeName="r" from="3" to="10" dur="1.6s" repeatCount="indefinite" />
            <animate attributeName="stroke-opacity" from="0.55" to="0" dur="1.6s" repeatCount="indefinite" />
          </circle>
          <circle cx={x(peakIdx)} cy={y(peak)} r="2" fill="var(--t-text-2)" />
        </svg>
        {/* PEAK beside its point, in the plot's box (left 64 to the right edge); on its left past the middle */}
        <div style={{ position: "absolute", left: 64, right: 0, top: 0, height: h, pointerEvents: "none" }}>
          <div className="t-meta" style={{ position: "absolute", left: `${x(peakIdx) / w * 100}%`, top: y(peak),
            transform: `translate(${peakIdx > eq.length / 2 ? "calc(-100% - 6px)" : "6px"}, -50%)`,
            fontFamily: "var(--mono)", fontSize: 10 }}>PEAK</div>
        </div>
        <div style={{ position: "relative", height: 16, marginTop: 4 }}>
          {xTicks.map((t, k) => (
            <div key={t.i} className="t-meta" style={{ position: "absolute", top: 0, left: `${t.f * 100}%`,
              transform: k === 0 ? "none" : k === xTicks.length - 1 ? "translateX(-100%)" : "translateX(-50%)",
              fontFamily: "var(--mono)", fontSize: 10, whiteSpace: "nowrap" }}>
              {t.label}
            </div>
          ))}
        </div>
        </div>
      </div>
    </div>
  );
}

function Wallet({ D, mode }) {
  const book = bookOf(D, mode);
  if (book.offline) return <OfflineCard title="WALLET" book={book} />;
  const w = book.wallet;
  if (!w) return <OfflineCard title="WALLET" book={{ ...book, offline: "no answer from the account yet" }} />;
  // The account's change, so the amount and the percent beside it are one fact; until 2026-12-22 the amount was realized
  // plus unrealized (553.39 beside +5.60 %, which is 560.12). Without a known start the trades' sum is what there is.
  const total = w.starting ? w.balance - w.starting : (w.unrealized ?? 0) + (w.realized ?? 0);
  const known = (v, text) => v == null ? "—" : text(v);      // no statistics is not a record of zero (M12)
  const from = w.statsSince ? ` FROM ${w.statsSince.slice(0, 10)}` : "";            // a rate says which trades it counts (2026-12-29)
  const rate = v => (v * 100).toFixed(0) + "%", part = v => `${v >= 0 ? "+" : "−"}${Math.abs(v * 100).toFixed(1)}%`;
  return (
    <div className="t-card">
      <div className="t-card-head">
        <div className="t-card-title">WALLET</div>
        <div className="t-meta">{book.kind === "paper" ? "ALPACA · PAPER" : book.kind === "real" ? "ALPACA · REAL" : `SIM · ${w.starting != null ? fmt$(w.starting, 0) : "—"}`}</div>
      </div>
      <div className="t-card-body">
        <div className="t-num-lg">{fmt$(w.balance)}</div>
        <div style={{ marginTop: 4, fontSize: 12, fontFamily: "var(--mono)" }} title="The account's change since its start. Realized and unrealized below are the trades alone.">
          <span className={total >= 0 ? "t-pos" : "t-neg"}>{total >= 0 ? "+" : "−"}{fmt$(Math.abs(total)).replace("$","")}</span>
          <span className="t-meta" style={{ marginLeft: 8 }}>{w.starting ? fmtPct((w.balance - w.starting)/w.starting) : "—"}</span>
        </div>
        <div style={{ marginTop: 14, display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10, fontSize: 12 }}>
          <KV k="CASH"       v={fmt$(w.cash ?? 0)} />
          <KV k="INVESTED"   v={fmt$(w.invested ?? 0)} />
          <div title={book.kind !== "sim" ? undefined : "The simulator charges no fees; live shows its broker fees as FEES, not netted into REALIZED"}>
            <KV k={book.kind !== "sim" ? "REALIZED" : "REALIZED · PRE-FEE"} v={known(w.realized, v => <span className={v >= 0 ? "t-pos" : "t-neg"}>{fmtSigned(v)}</span>)} />
          </div>
          <KV k="UNREALIZED" v={<span className={(w.unrealized ?? 0) >= 0 ? "t-pos" : "t-neg"}>{fmtSigned(w.unrealized ?? 0)}</span>} />
          <KV k={`WIN RATE${from}`} v={known(w.winRate, rate)} />
          <KV k={`CLOSED${from}`}   v={known(w.trades, v => v)} />
          <KV k="A TRADE GIVES"     v={known(w.aTrade, part)} />
          {w.tests && (
            <div title={`What a trade of demo's form gave when the tests sold it on real five-minute prices: ${w.tests.trades} purchases, 2017 to 2026`}>
              <KV k="THE TESTS GAVE" v={`${rate(w.tests.win_rate)} · ${part(w.tests.a_trade)}`} />
            </div>
          )}
          {w.before && (
            <div title="Trades bought before demo's new form, kept as data and never added to the ones above" style={{ gridColumn: "1 / -1" }}>
              <KV k={`BOUGHT BEFORE, FROM ${w.before.since}`}
                  v={`${known(w.before.overall.win_rate, rate)} of ${w.before.overall.trades} won · ${known(w.before.overall.a_trade, part)} a trade`} />
            </div>
          )}
          {/* Every book shows the in-session rows (2026-12-21): "—" where the book has no in-session closed trade. */}
          <KV k="IN-SESSION WR" v={w.inSession ? `${((w.inSession.win_rate ?? 0) * 100).toFixed(0)}% · n ${w.inSession.trades}` : "—"} />
          <KV k="IN-SESSION PF" v={w.inSession?.profit_factor != null ? w.inSession.profit_factor.toFixed(2) : "—"} />
          {w.fees && (
            <div title={w.fees.missing ?? `Broker fee activities, ${w.fees.days} days since ${w.fees.since}; not in REALIZED; as of ${w.fees.as_of}`}>
              <KV k="FEES" v={w.fees.total != null ? <span className="t-neg">{w.fees.total < 0 ? "−" : ""}{fmt$(w.fees.total)}</span> : "—"} />
            </div>
          )}
          {w.drawdown > 0 && <KV k="MAX DRAWDOWN" v={<span className="t-neg">{fmtPct(-w.drawdown)}</span>} />}
        </div>
      </div>
    </div>
  );
}

function KV({ k, v }) {
  return (
    <div>
      <div className="t-meta" style={{ fontSize: 10 }}>{k}</div>
      <div style={{ fontFamily: "var(--mono)", color: "var(--t-text-1)" }}>{v}</div>
    </div>
  );
}

// Every stop since the book began, by lock (today's reasons are the card's first view).
function Funnel({ funnel }) {
  if (!funnel?.length) return <div className="t-meta">No candidates on record</div>;
  const total = funnel[0].count || 1;
  return (
    <div className="t-funnel">
      {funnel.map(f => {
        const pct = f.count / total;
        return (
          <div key={f.stage} className="t-funnel-row">
            <div className="t-funnel-label">{f.label}</div>
            <div className="t-funnel-track">
              <div className="t-funnel-fill" style={{
                width: (pct * 100) + "%",
                background: f.stage === "TRADE_EXECUTED" ? "var(--t-accent)"
                  : f.stage.startsWith("SKIPPED") ? "var(--t-text-3)"
                  : "var(--t-amber)",
                opacity: f.stage === "TRADE_EXECUTED" ? 1 : 0.55,
              }} />
            </div>
            <div className="t-funnel-count">{f.count.toLocaleString("en-US")}</div>
            <div className="t-funnel-pct">{f.count > 0 && pct < 0.01 ? "<1" : (pct * 100).toFixed(0)}%</div>
          </div>
        );
      })}
    </div>
  );
}

// Past its places a book asks a higher score of each new name (the overflow rule), so it can hold more than its places.
export const overPlaces = (names, places) => (places != null && names > places ? ` · ${names - places} PAST THE ${places} PLACES, ON A HIGHER SCORE` : "");

export function Positions({ D, mode, cockpit }) {
  const book = bookOf(D, mode);
  if (book.offline) return <OfflineCard title="POSITIONS" book={book} />;
  const positions = withLevels(book.positions || [], cockpit?.books?.[mode]?.risk?.positions);
  // One value per fact (M12, 2026-11-21): the config's own values, or "—"; no numeric fallback.
  const maxPos = D.settings?.[mode]?.l2_risk_max_positions_count ?? null;
  const capBase = D.settings?.[mode]?.l2_risk_sector_cap_max;
  const names = new Set(positions.map(p => p.sym)).size;          // places are names: demo may hold two trades in one (S23)
  return (
    <div className="t-card">
      <div className="t-card-head">
        <div className="t-card-title">OPEN POSITIONS · {names}/{maxPos ?? "—"}{positions.length > names && ` · ${positions.length} TRADES`}{overPlaces(names, maxPos)}</div>
        <div className="t-meta">{capBase != null ? `${Math.round(capBase * 100)}% SECTOR CAP BASE` : "SECTOR CAP —"}</div>
      </div>
      <div className="t-card-body" style={{ padding: 0 }}>
        {positions.length === 0 ? (
          <div style={{ padding: "16px 14px", fontFamily: "var(--mono)", fontSize: 11, color: "var(--t-text-2)" }}>
            No open positions
          </div>
        ) : (
          <table className="t-tbl t-tbl-pad">
            <thead>
              <tr><th>SYM</th><th>QTY</th><th>ENTRY</th><th>MKT</th><th title="The price between the stop (left) and the target (right); the marks are the entry and where the profit lock starts">STOP TO TARGET</th><th>P&L</th><th title="From the fill (the broker's average entry). The profit lock measures from the signal price, so the two differ by the slippage.">% FILL</th><th>HOLD</th></tr>
            </thead>
            <tbody>
              {positions.map(p => (
                <tr key={p.id ?? p.sym}>
                  <td><strong>{p.sym}</strong> <span className="t-meta">{p.sector}</span></td>
                  <td>{Number(p.qty).toLocaleString("en-US", { maximumFractionDigits: 3 })}</td>
                  <td>{(p.entry ?? 0).toFixed(2)}</td>
                  <td>{(p.mkt ?? 0).toFixed(2)}</td>
                  <td><LevelBar level={p.level} /></td>
                  <td className={(p.pnl ?? 0) >= 0 ? "t-pos" : "t-neg"}>{(p.pnl ?? 0) >= 0 ? "+" : ""}{(p.pnl ?? 0).toFixed(2)}</td>
                  <td className={p.pct == null ? "t-meta" : p.pct >= 0 ? "t-pos" : "t-neg"}>{p.pct == null ? "—" : `${p.pct >= 0 ? "+" : ""}${p.pct.toFixed(2)}%`}</td>
                  <td title={p.level ? `Sold at the latest in ${p.level.sessions_left} sessions` : undefined}>{p.held != null ? `${p.held}d` : "—"}{p.level && <span className="t-meta"> of {p.held + p.level.sessions_left}</span>}
                    {p.level?.held_to && <div className="t-meta" title={`It stood open at its company's report: the stop loss alone until then (R241)${p.level.exit_due_at ? `; its own exit came ${p.level.exit_due_at.slice(0, 10)}` : ""}`}>held to {p.level.held_to.slice(5)}{p.level.exit_due ? `, ${p.level.exit_due} due` : ""}</div>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}

const TIP_GREEN  = "var(--t-accent)";
const TIP_AMBER  = "var(--t-amber)";
const TIP_RED    = "var(--t-red)";
const TIP_DIM    = "var(--t-text-2)";

const scoreColor = s => s >= 0.7 ? TIP_GREEN : s >= 0.55 ? TIP_AMBER : TIP_DIM;

function TickerTooltip({ t }) {
  const { color: sigColor, label: sigLabel } = signalMeta(t.signal);
  const streak     = t.streak_days >= 5 ? `${Math.round(t.streak_days / 5)}W` : t.streak_days > 0 ? `${t.streak_days}D` : null;
  const trendColor = t.trendDir === "up" ? TIP_GREEN : t.trendDir === "down" ? TIP_RED : TIP_DIM;
  return (
    <>
      <TipHeader>{t.sym}{COMPANY_NAMES[t.sym] ? ` — ${COMPANY_NAMES[t.sym]}` : ""}</TipHeader>
      <TipRow label="Signal" value={streak ? `${sigLabel} · ${streak}` : sigLabel} color={sigColor} />
      <TipRow label="Score"  value={t.score.toFixed(4)} color={scoreColor(t.score)} />
      <TipRow label="Trend"  value={t.trendDir} color={trendColor} />
      <TipRow label="Price"  value={t.price ? `$${t.price.toFixed(2)}` : "—"} />
      <TipRow label="Chg"    value={`${t.chg >= 0 ? "+" : ""}${t.chg.toFixed(2)}%`} color={t.chg >= 0 ? TIP_GREEN : TIP_RED} />
      <TipRow label="VOL"    value={t.volume != null ? t.volume.toFixed(3) : "—"} color={t.volume >= 0.6 ? TIP_GREEN : t.volume >= 0.35 ? TIP_AMBER : TIP_DIM} />
      <TipRow label="RSI"    value={t.rsi != null ? Math.round(t.rsi).toString() : "—"} color={t.rsi >= 80 ? TIP_AMBER : t.rsi >= 60 ? TIP_GREEN : TIP_DIM} />
      <TipRow label="MOM"    value={t.momentum != null ? t.momentum.toFixed(3) : "—"} color={t.momentum >= 0.55 ? TIP_GREEN : t.momentum >= 0.40 ? TIP_AMBER : TIP_RED} />
    </>
  );
}

function Tile({ t }) {
  const [tip, setTip] = useState(null);
  const c    = t.score >= 0.7 ? "t-accent" : t.score >= 0.55 ? "t-amber" : "t-text-3";
  const volC = t.volume >= 0.6 ? "var(--t-accent)" : t.volume >= 0.35 ? "var(--t-amber)" : "var(--t-text-3)";
  const rsiC = t.rsi >= 80 ? "var(--t-amber)" : t.rsi >= 60 ? "var(--t-accent)" : "var(--t-text-3)";
  const momC = t.momentum >= 0.55 ? "var(--t-accent)" : t.momentum >= 0.40 ? "var(--t-amber)" : "var(--t-neg)";
  return (
    <div
      className={cls("t-tile", t.watchlist && "t-tile-watch")}
      onMouseMove={e => setTip({ x: e.clientX, y: e.clientY })}
      onMouseLeave={() => setTip(null)}
    >
      <HoverTooltip pos={tip}><TickerTooltip t={t} /></HoverTooltip>
      <div className="t-tile-sym">{t.sym}</div>
      <div className="t-tile-score" style={{ color: `var(--${c})` }}>{t.score.toFixed(2)}</div>
      <div className={cls("t-tile-chg", Math.abs(t.chg ?? 0) < 0.005 ? "t-meta" : t.chg > 0 ? "t-pos" : "t-neg")}>
        {(t.chg ?? 0) >= 0.005 ? "+" : ""}{(t.chg ?? 0).toFixed(2)}%
      </div>
      <div className="t-tile-spark">
        {[
          { label: "V", value: t.volume,   color: volC, max: 1   },
          { label: "R", value: t.rsi,      color: rsiC, max: 100 },
          { label: "M", value: t.momentum, color: momC, max: 1   },
        ].map(({ label, value, color, max }) => {
          const pct = value != null ? Math.max(2, Math.min(100, (value / max) * 100)) : 2;
          return (
            <div key={label} className="t-tile-spark-col">
              <div className="t-tile-spark-track">
                <div style={{ height: `${pct}%`, background: color, borderRadius: "1px 1px 0 0" }} />
              </div>
              <span className="t-tile-spark-label" style={{ color }}>{label}</span>
            </div>
          );
        })}
      </div>
      <div className="t-tile-signal" style={{ color: signalMeta(t.signal).color }}>
        {signalMeta(t.signal).short}{sigStreak(t.streak_days)}
      </div>
    </div>
  );
}

function sigStreak(days) {
  if (days <= 0) return "";
  return days < 5 ? ` ${days}D` : ` ${Math.round(days / 5)}W`;
}

function SectorGrid({ D }) {
  const bySector = useMemo(() => {
    const m = {};
    (D.tickers || []).forEach(t => (m[t.sector] = m[t.sector] || []).push(t));
    return m;
  }, [D.tickers]);

  const sectors = D.SECTORS || [];
  const excluded = D.EXCLUDED || new Set();

  return (
    <div className="t-card">
      <div className="t-card-head">
        <div className="t-card-title">SIGNAL GRID · {(D.tickers || []).length} TICKERS</div>
        <div className="t-row" style={{ gap: 16, fontSize: 10 }}>
          <Legend swatch="var(--t-accent)" label="≥ 0.70" />
          <Legend swatch="var(--t-amber)"  label="0.55–0.70" />
          <Legend swatch="var(--t-text-3)" label="< 0.55" />
        </div>
      </div>
      <div className="t-card-body">
        <div className="t-sectors">
          {sectors.map(s => (
            <div key={s.code} className={cls("t-sec", excluded.has(s.code) && "t-sec-excluded")}>
              <div className="t-sec-head">
                <div className="t-sec-code">{s.code}</div>
                <div className="t-sec-name">{s.name}</div>
                {s.avgSignal != null && (() => {
                  const sc = s.avgSignal >= 0.55 ? "var(--t-accent)" : s.avgSignal >= 0.40 ? "var(--t-amber)" : "var(--t-text-3)";
                  const arrow = s.trend === "up" ? "↑" : s.trend === "down" ? "↓" : null;
                  return (
                    <span className="t-sec-score" style={{ color: sc }}>
                      {s.avgSignal.toFixed(3)}{arrow && <span style={{ fontSize: 9, marginLeft: 2 }}>{arrow}</span>}
                    </span>
                  );
                })()}
                <div className="t-sec-etf">{s.etf}</div>
              </div>
              <div className="t-sec-tiles">
                {(bySector[s.code] || []).map(t => <Tile key={t.sym} t={t} />)}
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

function Legend({ swatch, label, border }) {
  return (
    <div style={{ display: "inline-flex", alignItems: "center", gap: 6, fontFamily: "var(--mono)", color: "var(--t-text-3)" }}>
      <span style={{ width: 10, height: 10, background: swatch, border: border ? `1px solid ${border}` : "none", display: "inline-block" }} />
      {label}
    </div>
  );
}

// Badges, lock columns and per-row marks come from the backend lock table (D.gateLocks and the row's badge and
// lock_states, from backend/gate/lock_codes.py; lock labels phase 2). Only the styling is decided here.
function gateOutcomeMeta(r) {
  if (r.badge_kind === "executed" && r.overflow_slot) {
    // Executed into an overflow slot — green, but distinct from an L2 overflow stop.
    return { label: "EXECUTED · OVERFLOW", cls: "t-gate-x" };
  }
  const cls = r.badge_kind === "executed" ? "t-gate-x"
    : r.badge_kind === "skip" ? "t-gate-skip"
    : r.badge_kind === "unknown" ? "t-sev-high"      // FILTERED_UNKNOWN: no rule covers it, mailed when written
    : "t-gate-filt";
  return { label: r.badge ?? r.outcome, cls };
}

const GATE_LEADING_LABELS = {
  relative_strength:   "RS",
  put_call_ratio:      "PC",
  unusual_calls:       "UC",
  volume_accumulation: "VA",
};

// Per-row marks from the backend (lock_codes.lock_marks: "pass", "fail", "n/a", "partial", or null where no rule
// of the lock ran); a row without them is shown as not known, never as passed.
function getGateLockStates(r, locks) {
  return r.lock_states ?? (locks?.columns ?? []).map(() => null);
}

// A day without a row still has its card: a full book asks nobody, and nobody is asked before the open. It says why the gate last stopped, where the
// book keeps that, and holds the rows of the last day somebody was asked.
function GateFeed({ D, mode, cockpit }) {
  const [open, setOpen] = useState(false);
  const [expanded, setExpanded] = useState({});
  const book = bookOf(D, mode);
  const rows = book.gateRows || [];
  const cols = D.gateLocks?.columns ?? [];
  if (!book.gateRows) return null;                 // a book without a gate (REAL, phase 1)
  const quiet = rows.length === 0 || !!book.gateDay;
  const ended = quiet && mode === "demo" ? cockpit?.challenger?.asks?.ended : null;
  if (rows.length === 0 || (quiet && book.gateBlocked)) {
    return (
      <div className="t-card">
        <div className="t-card-head">
          <div className="t-card-title">GATE ACTIVITY</div>
          <span className="t-meta">{book.label} · {book.gateBlocked ? "BLOCKED" : book.gateRead ? "NOBODY ASKED TODAY" : "NOT READ YET"}</span>
        </div>
        {(book.gateBlocked || ended) && (
          <div className="t-card-body" style={{ padding: "10px 14px" }}>
            {book.gateBlocked ? <span className="t-meta" style={{ color: "var(--t-red)" }}>{book.gateBlocked}</span>
              : <span className="t-meta">Last stop: {WALK_ENDED[ended] || ended}.</span>}
          </div>
        )}
      </div>
    );
  }

  const grouped = rows.reduce((acc, r) => {
    const prev = acc[acc.length - 1];
    if (prev && prev.sym === r.sym && prev.outcome === r.outcome && prev.stop_code === r.stop_code
        && !!prev.overflow_slot === !!r.overflow_slot
        && JSON.stringify(prev.lock_states) === JSON.stringify(r.lock_states)) {
      prev._count = (prev._count || 1) + 1;
      prev._lastTs = r.ts;
    } else {
      acc.push({ ...r, _count: 1, _lastTs: r.ts });
    }
    return acc;
  }, []);

  const fmtTs = ts => new Date(ts).toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit", hour12: false });
  const marks     = D.gateLocks?.marks ?? {};
  const lockColor = m => m === "pass" ? "var(--t-accent)" : m === "fail" ? "var(--t-red)"
    : m === "n/a" ? "var(--t-amber)" : m === "partial" ? "var(--t-text-2)" : "var(--t-text-3)";
  const lockIcon  = m => marks[m ?? "none"] ?? "·";

  return (
    <div className="t-card">
      <div className="t-card-head" style={{ cursor: "pointer", userSelect: "none" }} onClick={() => setOpen(v => !v)}>
        <div className="t-card-title">GATE ACTIVITY</div>
        <div className="t-row" style={{ gap: 10 }}>
          <span className="t-meta">{quiet ? `NOBODY ASKED TODAY${ended ? `: ${(WALK_ENDED[ended] || ended).toUpperCase()}` : ""} · LAST ASKED ${book.gateDay}` : "TODAY"} · {grouped.length} · {book.label}</span>
          <span className="t-meta">{open ? "▲" : "▼"}</span>
        </div>
      </div>
      {open && (
        <div className="t-card-body" style={{ padding: 0, maxHeight: 400, overflow: "auto" }}>
          <table className="t-tbl t-tbl-pad t-tbl-feed">
            <thead>
              <tr>
                <th>TIME</th>
                <th>SYM</th>
                <th>SCORE</th>
                {cols.map(c => (
                  <th key={c.lock} style={{ textAlign: "center" }} title={c.label}>{c.head}</th>
                ))}
                <th>OUTCOME</th>
              </tr>
            </thead>
            <tbody>
              {grouped.map((r, i) => {
                const outcome   = gateOutcomeMeta(r);
                const isSkipped = r.badge_kind === "skip";
                const locks     = getGateLockStates(r, D.gateLocks);
                const hasDetail = !isSkipped && !!(r.decision_reason || r.l5_positioning_checks || r.l4_sentiment_summary || r.l1_eligibility_reason);
                const isExpanded = expanded[i];
                const time = r._count > 1 ? `${fmtTs(r.ts)}–${fmtTs(r._lastTs)}` : fmtTs(r.ts);
                const scoreColor = r.l3_score_threshold_min == null ? "inherit"
                  : r.score >= r.l3_score_threshold_min + 0.05 ? "var(--t-accent)"
                  : r.score >= r.l3_score_threshold_min          ? "var(--t-amber)"
                  : "var(--t-red)";
                return [
                  <tr
                    key={i}
                    style={{ cursor: hasDetail ? "pointer" : "default" }}
                    onClick={() => hasDetail && setExpanded(e => ({ ...e, [i]: !e[i] }))}
                  >
                    <td className="t-meta" style={{ whiteSpace: "nowrap" }}>{time}</td>
                    <td>
                      <strong>{r.sym}</strong>
                      {r._count > 1 && <span className="t-meta" style={{ marginLeft: 4 }}>×{r._count}</span>}
                      {hasDetail && <span className="t-meta" style={{ marginLeft: 4 }}>{isExpanded ? "▲" : "▼"}</span>}
                    </td>
                    <td style={{ fontFamily: "var(--mono)" }}>
                      <span style={{ color: scoreColor, fontWeight: 600 }}>{r.score.toFixed(3)}</span>
                      {r.l3_score_threshold_min != null && (
                        <div style={{ fontSize: 9, color: "var(--t-text-3)" }}>/{r.l3_score_threshold_min.toFixed(3)}</div>
                      )}
                    </td>
                    {locks.map((s, li) => (
                      <td key={li} style={{ textAlign: "center", fontWeight: 700, fontSize: 13, color: isSkipped ? "var(--t-text-3)" : lockColor(s) }}>
                        {isSkipped ? "·" : lockIcon(s)}
                      </td>
                    ))}
                    <td>
                      <span className={cls("t-pill", outcome.cls)}>{outcome.label}</span>
                    </td>
                  </tr>,
                  isExpanded && hasDetail && (
                    <tr key={`${i}-d`}>
                      <td colSpan={4 + cols.length} style={{
                        padding: "8px 16px 12px",
                        background: "var(--t-bg)",
                        borderTop: "1px solid var(--t-border)",
                        fontSize: 12,
                        lineHeight: 1.7,
                        fontFamily: "var(--mono)",
                      }}>
                        {r.l1_eligibility_reason && (
                          <div style={{ marginBottom: 6 }}>
                            <span style={{ color: "var(--t-text-3)", marginRight: 8 }}>{D.gateLocks?.detail_labels?.l1_eligibility_reason}:</span>
                            <span style={{ color: "var(--t-text-2)" }}>{r.l1_eligibility_reason}</span>
                          </div>
                        )}
                        {r.l4_sentiment_summary && (
                          <div style={{ marginBottom: 6 }}>
                            <span style={{ color: "var(--t-text-3)", marginRight: 8 }}>{D.gateLocks?.detail_labels?.l4_sentiment_summary}:</span>
                            <span style={{ color: "var(--t-text-2)" }}>{r.l4_sentiment_summary}</span>
                          </div>
                        )}
                        {r.l5_positioning_checks && (
                          <div style={{ marginBottom: 6 }}>
                            <span style={{ color: "var(--t-text-3)", marginRight: 8 }}>{D.gateLocks?.detail_labels?.l5_positioning_checks}:</span>
                            {Object.entries(GATE_LEADING_LABELS).map(([key, lbl]) => {
                              const c = r.l5_positioning_checks[key];
                              if (!c) return null;
                              return (
                                <span key={key} style={{ marginRight: 12 }}>
                                  <span style={{ color: c.recorded_only ? "var(--t-text-3)" : c.pass ? "var(--t-accent)" : "var(--t-red)", fontWeight: 600 }}
                                        title={c.recorded_only ? "Written down; it judges nothing in this book" : undefined}>
                                    {c.pass ? "✓" : "✗"} {lbl}{c.recorded_only && " (judges nothing)"}
                                  </span>
                                  {c.reason && <span style={{ color: "var(--t-text-3)", marginLeft: 4 }}>{c.reason}</span>}
                                </span>
                              );
                            })}
                          </div>
                        )}
                        {r.decision_reason && (
                          <div>
                            <span style={{ color: "var(--t-text-3)", marginRight: 8 }}>{r.reason_label ?? "Reason"}:</span>
                            <span style={{ color: "var(--t-text-2)" }}>{r.decision_reason}</span>
                          </div>
                        )}
                      </td>
                    </tr>
                  ),
                ];
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

// The Test tab by layer (Inkommet 5 of 2026-12-12, riktning, Niclas: sub-tabs by layer now; non-OK on top). Every
// card names its layer (QUESTIONS.md § Layers, bottom up) and the CHECKs it shows; /api/ops/layers places each nightly
// finding on its check's layer. A card whose checks are not OK moves to the top of its tab, and each tab opens with
// its layer's WARNING/CRITICAL lines. The tab opens on the lowest layer that is not OK.
const TEST_CARDS = [
  { layer: "Q-OPS", title: "WEEKEND BUNDLE", meta: "DECIDE AT MAINTENANCE · CHECK 88", checks: [88], body: () => <WeekendBundlePanel /> },
  { layer: "Q-OPS", title: "MARKET WINDOW", meta: "SESSION COVERAGE · LAUNCHER · CHECK 82, 96", checks: [82, 96], body: () => <MarketWindowPanel /> },
  { layer: "Q-OPS", title: "NIGHTLY AUDIT", meta: "CRITICAL LEDGER · EACH LAYER'S FINDINGS STAND ON ITS TAB", checks: [], body: () => <CriticalLedgerPanel /> },
  { layer: "Q-OPS", title: "LIVE CONFIG", meta: "THE ONLY SOURCE OF LIVE LEVELS · MISSING OR UNREADABLE HALTS ENTRIES (R090)", checks: [], body: () => <LiveConfigPanel /> },
  { layer: "Q-OPS", title: "DEMO CONFIG", meta: "THE ONLY SOURCE OF DEMO LEVELS · A BAD FILE HALTS ENTRIES, EXITS RUN ON THE LAST GOOD (R162)", checks: [], body: () => <DemoConfigPanel /> },
  { layer: "Q-OPS", title: "HANDLED EXCEPTIONS", meta: "CAUGHT IN BACKEND/ · 7 DAYS · REGISTER · CHECK 108", checks: [108], body: () => <ExceptionCensusPanel /> },
  { layer: "Q-OPS", title: "CONFIG CHANGES", meta: "RUNTIME WRITES · ONE ROW PER KEY · SETTINGS / PROMOTE / RESET", checks: [], body: () => <ConfigChangesPanel /> },
  { layer: "Q-OPS", title: "SIGNAL FRESHNESS", meta: "SESSION BOUND · CHECK 87", checks: [87], body: () => <SignalFreshnessPanel /> },
  { layer: "Q-OPS", title: "SENTIMENT'S QUESTION", meta: "WHAT GROK WAS GIVEN AND ANSWERED · CHECK 17", checks: [17], body: () => <SentimentPanel /> },
  { layer: "Q-OPS", title: "ROSTER", meta: "DATA/TICKERS.JSON IS THE ONLY SOURCE · UNREADABLE RUNS ON THE LAST GOOD COPY, NEITHER RAISES (R176)", checks: [], body: () => <RosterPanel /> },
  { layer: "Q-SIG", title: "CLAUDE'S ANSWERS", meta: "WHICH PURCHASES CLAUDE SETTLED, BOUGHT OR NOT · CHECK 90", checks: [90], body: () => <ReviewPanel /> },
  { layer: "Q-SIG", title: "IN SHADOW", meta: "RUNS BESIDE THE TRADING AND DECIDES NOTHING · WHAT IT HAS SAID AND WHEN IT IS READ", checks: [], body: () => <ShadowsPanel /> },
  { layer: "Q-SIG", title: "SCORE SHADOW", meta: "SCORE THRESHOLDS FROM 07-07 · R088 A", checks: [], body: () => <L3ShadowPanel /> },
  { layer: "Q-SIG", title: "ROTATION FORECAST", meta: "NOT MEASURED YET · MOST TICKERS SHARE ONE SCORE", checks: [], body: () => <RotationForecast /> },
  { layer: "Q-SIG", title: "BACKTEST ENGINE", meta: "SECTOR-FILTERED · KELLY SIZING", checks: [], backtest: true },
  { layer: "Q-EXE", title: "REFUSALS", meta: "LIVE AND DEMO · REASONS · LIVE SECTOR CAP TESTS", checks: [], body: () => <LiveRejectionsPanel /> },
  { layer: "Q-OPS", title: "ENTRY FILLS", meta: "FILL VS QUOTE · CHECK 89", checks: [89], body: () => <EntryFillsPanel /> },
  { layer: "Q-EXE", title: "GATE CAPACITY", meta: "HELD VS CAP · SERIAL ORDER · STORED BY THE GATE", checks: [], body: () => <GateCapacityPanel /> },
  { layer: "Q-EXE", title: "M4 RESETS", meta: "RULE 1 PER BOOK · APPEND-ONLY RECORDS · RESET IN SETTINGS (R174)", checks: [], body: () => <M4ResetPanel /> },
];
const LEVEL_RANK = { OK: 0, INFO: 0, WARNING: 1, CRITICAL: 2 };
const LEVEL_COLOR = { CRITICAL: "var(--t-neg)", WARNING: "var(--t-amber)", UNKNOWN: "var(--t-amber)" };

function cardLevel(card, checks) {
  return card.checks.reduce((w, n) => {
    const l = (checks[String(n)] || {}).level || "OK";
    return LEVEL_RANK[l] > LEVEL_RANK[w] ? l : w;
  }, "OK");
}

function TestView({ D }) {
  const [backtestResult, setBacktestResult] = useState(null);
  const [layers, setLayers] = useState(null);
  const [tab, setTab] = useState(new URLSearchParams(window.location.search).get("layer"));
  useEffect(() => {
    fetch("/api/ops/layers").then(r => r.json()).then(setLayers)
      .catch(e => setLayers({ error: `endpoint unreachable: ${e}`, tabs: [], checks: {} }));
  }, []);
  const tabs = (layers && layers.tabs && layers.tabs.length) ? layers.tabs
    : [["Q-OPS", "OPERATIONS"], ["Q-SIG", "SIGNAL & PARAMETERS"], ["Q-EXE", "EXECUTION & VERIFICATION"]]
        .map(([id, label]) => ({ id, label, worst: "UNKNOWN", findings: [] }));
  const unknown = !layers || layers.error;
  const firstBad = tabs.find(t => t.worst === "CRITICAL" || t.worst === "WARNING");
  const active = tab || (firstBad ? firstBad.id : "Q-OPS");
  const checks = (layers && layers.checks) || {};
  const current = tabs.find(t => t.id === active) || tabs[0];
  const cards = TEST_CARDS.map((c, i) => ({ ...c, i, level: cardLevel(c, checks) }))
    .filter(c => c.layer === active)
    .sort((a, b) => (LEVEL_RANK[b.level] - LEVEL_RANK[a.level]) || (a.i - b.i));
  return (
    <div style={{ padding: "0 24px 24px", display: "flex", flexDirection: "column", gap: 18 }}>
      <div className="t-subtabs" style={{ display: "flex", gap: 8, marginTop: 18 }}>
        {tabs.map(t => (
          <button key={t.id} className={cls("t-btn", active === t.id && "t-tab-on")} onClick={() => setTab(t.id)}
                  style={{ borderColor: LEVEL_COLOR[t.worst] }}>
            {t.label}{t.worst !== "OK" && <span style={{ color: LEVEL_COLOR[t.worst], marginLeft: 6 }}>
              {t.worst === "UNKNOWN" ? "?" : `${t.findings.length} ${t.worst}`}</span>}
          </button>
        ))}
      </div>
      {unknown && (
        <div className="t-card" style={{ borderColor: LEVEL_COLOR.UNKNOWN }}>
          <div className="t-card-body">LAYER STATE UNKNOWN: {layers ? layers.error : "loading /api/ops/layers"}. Cards keep their order.</div>
        </div>
      )}
      {current && current.findings.length > 0 && (
        <div className="t-card" style={{ borderColor: LEVEL_COLOR[current.worst] }}>
          <div className="t-card-head">
            <div className="t-card-title">NOT OK IN {current.label}</div>
            <div className="t-meta">NEWEST AUDIT · {stockholm(layers?.generated_at)}</div>
          </div>
          <div className="t-card-body">
            {current.findings.map((f, k) => (
              <div key={k} style={{ marginBottom: 6, fontFamily: "var(--mono)", fontSize: 12, lineHeight: 1.5, color: "var(--t-text-2)" }}>
                <span style={{ color: LEVEL_COLOR[f.level] }}>{f.level}</span> CHECK {f.check} {f.title}: {f.text}
              </div>
            ))}
          </div>
        </div>
      )}
      {cards.map(c => (
        <div className="t-card" key={c.title} style={c.level !== "OK" ? { borderColor: LEVEL_COLOR[c.level] } : undefined}>
          <div className="t-card-head">
            <div className="t-card-title">{c.title}{c.level !== "OK" && <span style={{ color: LEVEL_COLOR[c.level], marginLeft: 8 }}>{c.level}</span>}</div>
            <div className="t-meta">{c.meta}</div>
          </div>
          <div className="t-card-body">
            {c.backtest ? <>
              <BacktestPanel onResult={setBacktestResult} />
              {backtestResult && <TradeLog result={backtestResult} />}
            </> : c.body(D)}
          </div>
        </div>
      ))}
    </div>
  );
}

function JobCountdown({ jobId, label }) {
  const [secsLeft, setSecsLeft] = useState(null);

  useEffect(() => {
    let ticker = null;

    function startTick(targetMs) {
      if (ticker) clearInterval(ticker);
      ticker = setInterval(() => {
        const diff = Math.max(0, Math.round((targetMs - Date.now()) / 1000));
        setSecsLeft(diff);
        if (diff <= 0) {
          clearInterval(ticker);
          ticker = null;
          fetchNext();
        }
      }, 1000);
    }

    function fetchNext() {
      fetch("/health")
        .then(r => r.json())
        .then(d => {
          const job = (d.scheduler_jobs || []).find(j => j.id === jobId);
          if (!job?.next_run) return;
          const targetMs = new Date(job.next_run).getTime();
          const diff = Math.max(0, Math.round((targetMs - Date.now()) / 1000));
          setSecsLeft(diff);
          startTick(targetMs);
        })
        .catch(() => {});
    }

    fetchNext();
    return () => { if (ticker) clearInterval(ticker); };
  }, [jobId]);

  if (secsLeft === null) return null;
  const mm = String(Math.floor(secsLeft / 60)).padStart(2, "0");
  const ss = String(secsLeft % 60).padStart(2, "0");
  const urgent = secsLeft < 60;
  return (
    <div style={{ display: "flex", flexDirection: "column", alignItems: "center", lineHeight: 1 }}>
      <span style={{ fontFamily: "var(--mono)", fontSize: 9, letterSpacing: "0.1em", color: "var(--t-text-3)", marginBottom: 2 }}>{label}</span>
      <span style={{ fontFamily: "var(--mono)", fontSize: 22, fontWeight: 700, color: urgent ? "var(--t-amber)" : "var(--t-accent)" }}>
        {mm}:{ss}
      </span>
    </div>
  );
}

function Header({ mode, setMode, onSettings, onPromote, marketOpen, realOffline }) {
  const now = new Date();
  const timeStr = now.toLocaleTimeString("en-US", { timeZone: "America/New_York", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
  return (
    <header className="t-header">
      <div className="t-row" style={{ gap: 18 }}>
        <div className="t-logo">APEX<span style={{ color: "var(--t-text-3)", marginLeft: 6, fontSize: 11 }}>v0.7</span></div>
        <div className="t-marketdot">
          <span className={cls("t-dot", marketOpen && "t-dot-open")} />
          <span style={{ color: marketOpen ? "var(--t-accent)" : "var(--t-text-2)" }}>
            {marketOpen ? "MARKET OPEN" : "MARKET CLOSED"}
          </span>
          <span className="t-meta" style={{ marginLeft: 8 }}>{timeStr} ET</span>
        </div>
        <div className="t-tabs">
          <button className={cls("t-tab", mode === "demo" && "t-tab-on")} onClick={() => setMode("demo")}>DEMO</button>
          <button className={cls("t-tab", mode === "live" && "t-tab-on")} onClick={() => setMode("live")}>
            <span className="t-dot t-dot-open" style={{ marginRight: 6, width: 6, height: 6 }} />
            LIVE
            <span className="t-pill t-pill-paper" style={{ marginLeft: 8 }}>PAPER</span>
          </button>
          <button className={cls("t-tab", mode === "real" && "t-tab-on")} onClick={() => setMode("real")}>
            REAL
            {realOffline && <span className="t-pill" style={{ marginLeft: 8, color: "var(--t-red)" }}>OFFLINE</span>}
          </button>
        </div>
        <JobCountdown jobId="poll_sectors" label="POLL" />
        <JobCountdown jobId="run_gate" label="GATE" />
      </div>
      <div className="t-row" style={{ gap: 12 }}>
        <button className={cls("t-btn", mode === "test" && "t-tab-on")} onClick={() => setMode("test")}>TEST</button>
        <button className={cls("t-btn", mode === "pyramid" && "t-tab-on")} onClick={() => setMode("pyramid")}>PYRAMID</button>
        {onSettings && <button className="t-btn" onClick={onSettings}>⚙ SETTINGS</button>}
        {onPromote  && <button className="t-btn t-btn-promote" onClick={onPromote}>↑ PROMOTE</button>}
      </div>
    </header>
  );
}

// The demo and live tabs in the order of the questions (R221 a, Niclas 2026-12-22: "Vi vill ha en informativ dashboard först
// och främst"): does it work; how is it going and what can be lost; what is held; does the challenger win; what happened
// today and why; what is the market doing; the record. The two tabs hold the same cards in the same places (Niclas 2026-12-30: "det behöver se
// samma ut"); the allocation by sector is drawn only for a book whose regime layer is on ("Det som eventuellt ska bort från demo är regimen").
export default function ApexTerminal({ tweaks = {}, data: D, onSettings, onPromote, marketOpen }) {
  // ?tab=test|pyramid|live opens that view (deep link; also how the pyramid sketch was screenshotted 2026-10-19).
  const urlTab = new URLSearchParams(window.location.search).get("tab");
  const [mode, setMode] = useState(["demo", "live", "real", "test", "pyramid"].includes(urlTab) ? urlTab : (tweaks.mode || "demo"));
  useEffect(() => { if (tweaks.mode) setMode(tweaks.mode); }, [tweaks.mode]);

  const cockpit = useCockpit();

  if (!D) return null;

  return (
    <div className="t-root" data-density={tweaks.density || "comfortable"} data-theme={tweaks.theme || "dark"} data-palette={tweaks.palette || "neon"} data-font={tweaks.font || "mono"}>
      <Header mode={mode} setMode={setMode} onSettings={onSettings} onPromote={onPromote} marketOpen={marketOpen}
              realOffline={bookOf(D, "real").offline} />
      {mode === "test" ? (
        <TestView D={D} />
      ) : mode === "pyramid" ? (
        <OverviewPyramid />
      ) : (
        <>
          <StatusLine cockpit={cockpit} onOpen={() => setMode("test")} />
          <div className="t-grid">
            <div className="t-col-main">
              <EquityHero D={D} mode={mode} />
              <Positions D={D} mode={mode} cockpit={cockpit} />
              <TodayCard cockpit={cockpit} mode={mode} funnel={<Funnel funnel={bookOf(D, mode).funnel} />} />
              {mode === "real" ? <SectorGrid D={D} />
                : <Names book={mode} meta={D.sectorMeta} fallback={<SectorGrid D={D} />}
                         tiles={(s, names) => <div className="t-sec-tiles">{names.map(n => <Tile key={n.t} t={D.tickerOf(n)} />)}</div>} />}
              <SectorRotation allocation={D.settings?.[mode]?.l1_eligibility_regime_on !== false} floor={D.settings?.[mode]?.l3_score_threshold_on !== false} />
              <GateFeed D={D} mode={mode} cockpit={cockpit} />
              <Watchlist />
              {(() => {
                const book = bookOf(D, mode);
                if (book.kind === "paper") return <LiveTradeLog trades={book.trades || []} stats={book.stats} />;
                if (book.kind === "sim") return <DemoTradeLog trades={book.trades || []} stats={book.stats} />;
                return null;            // REAL phase 1 books no trades
              })()}
              {bookOf(D, mode).orders && <LiveOrderLog orders={bookOf(D, mode).orders} label={bookOf(D, mode).label} />}
            </div>
            <div className="t-col-side">
              <Wallet D={D} mode={mode} />
              <RiskCard cockpit={cockpit} mode={mode} positions={bookOf(D, mode).positions} balance={bookOf(D, mode).wallet?.balance} />
              {mode !== "real" && <ChallengerCard cockpit={cockpit} />}
              <PnlCalendar mode={mode} />
            </div>
          </div>
        </>
      )}
    </div>
  );
}
