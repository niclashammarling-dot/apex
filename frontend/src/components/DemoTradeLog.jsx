import { useState, useMemo } from "react";
import { COMPANY_NAMES } from "../companyNames.js";
import HoverTooltip, { TipRow, TipHeader } from "./HoverTooltip";
import { exitColor, outcomeColor } from "../meaning.js";

function fmtDate(iso) {
  if (!iso) return "—";
  return iso.slice(0, 10);
}

// Closed rows newest exit first, entry time breaking ties (Niclas 2026-11-05: "alla sålda är sorterade efter exit date").
const byExitDesc = (a, b) =>
  (b.exited_at ?? "").localeCompare(a.exited_at ?? "") || (b.timestamp ?? "").localeCompare(a.timestamp ?? "");

function TradeRow({ t }) {
  const [tip, setTip] = useState(null);
  const isOpen = !t.outcome || t.outcome === "OPEN";
  const pnlColor = outcomeColor(t.outcome);
  const pnlPct = t.price_exit && t.price ? (t.price_exit - t.price) / t.price : null;

  return (
    <div
      onMouseMove={e => setTip({ x: e.clientX, y: e.clientY })}
      onMouseLeave={() => setTip(null)}
      style={{ display: "flex", alignItems: "center", gap: 10, borderTop: "1px solid var(--t-border)", padding: "8px 14px" }}
    >
      <HoverTooltip pos={tip}>
        <TipHeader>{t.ticker}{COMPANY_NAMES[t.ticker] ? ` — ${COMPANY_NAMES[t.ticker]}` : ""}</TipHeader>
        <TipRow label="Sector"      value={t.sector ?? "—"} />
        <TipRow label="Entry"       value={fmtDate(t.timestamp)} />
        <TipRow label="Exit"        value={t.exited_at ? fmtDate(t.exited_at) : isOpen ? "open" : "—"} />
        <TipRow label="Entry Price" value={t.price != null ? `$${t.price.toFixed(2)}` : "—"} />
        <TipRow label="Exit Price"  value={t.price_exit != null ? `$${t.price_exit.toFixed(2)}` : "—"} />
        {t.exit_reason && <TipRow label="Exit Reason" value={t.exit_reason} color={exitColor(t.exit_reason)} />}
        <TipRow label="P&L %" value={pnlPct != null ? `${pnlPct >= 0 ? "+" : ""}${(pnlPct * 100).toFixed(2)}%` : isOpen ? "open" : "—"} color={pnlColor} />
        <TipRow label="P&L $" value={t.pnl != null ? `${t.pnl >= 0 ? "+" : "-"}$${Math.abs(t.pnl).toFixed(2)}` : isOpen ? "open" : "—"} color={pnlColor} />
      </HoverTooltip>

      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ fontFamily: "var(--mono)", fontSize: 13, color: "var(--t-text-1)", fontWeight: 700 }}>{t.ticker}</span>
          {COMPANY_NAMES[t.ticker] && (
            <span style={{ fontFamily: "var(--mono)", fontSize: 10, color: "var(--t-text-3)" }}>{COMPANY_NAMES[t.ticker]}</span>
          )}
        </div>
        <div style={{ fontFamily: "var(--mono)", fontSize: 10, color: "var(--t-text-3)", marginTop: 2 }}>
          {fmtDate(t.timestamp)}{!isOpen && t.exited_at && ` → ${fmtDate(t.exited_at)}`}
          {t.sector && <span style={{ marginLeft: 8 }}>{t.sector}</span>}
          {t.exit_reason && <span style={{ marginLeft: 8, color: exitColor(t.exit_reason) }}>{t.exit_reason}</span>}
        </div>
      </div>

      <div style={{ textAlign: "right", flexShrink: 0 }}>
        {isOpen ? (
          <span style={{ fontFamily: "var(--mono)", fontSize: 11, color: "var(--t-text-3)" }}>OPEN</span>
        ) : (
          <>
            <span style={{ fontFamily: "var(--mono)", fontSize: 13, color: pnlColor, fontWeight: 700 }}>
              {pnlPct != null ? `${pnlPct >= 0 ? "+" : ""}${(pnlPct * 100).toFixed(2)}%` : "—"}
            </span>
            {t.pnl != null && (
              <div style={{ fontFamily: "var(--mono)", fontSize: 10, color: pnlColor, marginTop: 1 }}>
                {t.pnl >= 0 ? "+" : "-"}${Math.abs(t.pnl).toFixed(2)}
              </div>
            )}
          </>
        )}
        <div style={{ fontFamily: "var(--mono)", fontSize: 10, color: "var(--t-text-3)", marginTop: 2 }}>
          {t.price != null ? `$${t.price.toFixed(2)}` : "—"}
          {t.price_exit != null && <span> → ${t.price_exit.toFixed(2)}</span>}
        </div>
      </div>
    </div>
  );
}

const isOpenRow = t => !t.outcome || t.outcome === "OPEN";

// The header counts what the wallet's card counts, the trades bought since demo's series began (stats, db.demo_trade_stats), as live's log does.
// The older ones are kept, under their own line (Niclas 2026-12-29: "detta är en soft reset kan man säga … De gamla affärerna arkiveras och
// behålls som data"). Until 2026-12-30 it said "73W 41L SINCE 2026-12-28" of trades that all were older.
export default function DemoTradeLog({ trades = [], stats = null }) {
  const [open, setOpen] = useState(false);
  const since = stats?.since ?? null;

  const [shown, older] = useMemo(() => {
    const closedTrades = trades.filter(t => !isOpenRow(t)).sort(byExitDesc);
    const isOlder = t => since != null && (t.timestamp ?? "") < since;
    return [[...trades.filter(isOpenRow), ...closedTrades.filter(t => !isOlder(t))], closedTrades.filter(isOlder)];
  }, [trades, since]);

  const o      = stats?.overall;
  const before = stats?.before?.overall;
  const openN  = trades.filter(isOpenRow).length;

  return (
    <div className="t-card">
      <div className="t-card-head" style={{ cursor: "pointer", userSelect: "none" }} onClick={() => setOpen(v => !v)}>
        <div className="t-card-title">TRADE HISTORY · DEMO</div>
        <div className="t-row" style={{ gap: 10 }}>
          {trades.length === 0 ? (
            <span className="t-meta">NO TRADES YET</span>
          ) : (
            <>
              {o ? (
                <>
                  <span className="t-pos" style={{ fontFamily: "var(--mono)", fontSize: 11 }}>{o.wins}W</span>
                  <span className="t-neg" style={{ fontFamily: "var(--mono)", fontSize: 11 }}>{o.trades - o.wins}L</span>
                  <span className="t-meta">SINCE {since}</span>
                </>
              ) : (
                <span className="t-meta">STATS UNAVAILABLE</span>
              )}
              {openN > 0 && <span className="t-meta">{openN} OPEN</span>}
            </>
          )}
          <span className="t-meta">{open ? "▲" : "▼"}</span>
        </div>
      </div>

      {open && trades.length === 0 && (
        <div className="t-card-body" style={{ fontFamily: "var(--mono)", fontSize: 11, color: "var(--t-text-3)" }}>
          Trades will appear once the demo gate queues its first position.
        </div>
      )}

      {open && shown.map(t => <TradeRow key={t.id} t={t} />)}
      {open && older.length > 0 && (
        <div className="t-meta" style={{ borderTop: "1px solid var(--t-border)", padding: "8px 14px" }}>
          BOUGHT BEFORE {since}, KEPT AS DATA{before && <> · {before.wins}W {before.trades - before.wins}L</>}
        </div>
      )}
      {open && older.map(t => <TradeRow key={t.id} t={t} />)}
    </div>
  );
}
