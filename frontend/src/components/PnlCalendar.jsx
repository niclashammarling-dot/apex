import React, { useState, useEffect, useMemo } from "react";

const fmt$ = (v) => "$" + Number(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

// Its own file (2026-12-18): the month grid needs a weekday for layout, and ApexTerminal is held free of weekday
// arithmetic (tests/test_regime_staleness_nyse.py: regime staleness is the backend's calendar decision).
// P&L calendar (2026-12-18, merged into the axes row at the 11-28 re-scope): realised P&L per New York exit date, one
// month at a time. The book is chosen by the endpoint, never by a mode ternary over shared data (the live/demo wiring
// class); live is the canonical sample (backend/pnl_calendar.py). Rows that cannot be placed on a day are shown.
export default function PnlCalendar({ mode }) {
  const book = mode;                       // demo, live; REAL books no trades in phase 1 (below)
  const booked = book === "demo" || book === "live";
  const [cal, setCal] = useState(null);
  const [err, setErr] = useState(null);
  const [ym, setYm] = useState(() => new Date().toLocaleDateString("en-CA", { timeZone: "America/New_York" }).slice(0, 7));
  useEffect(() => {
    let alive = true;
    setCal(null); setErr(null);
    if (!booked) return () => { alive = false; };
    fetch(`/api/${book}/pnl_calendar`)
      .then(r => r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`)))
      .then(d => { if (alive) setCal(d); })
      .catch(e => { if (alive) setErr(String(e.message || e)); });
    return () => { alive = false; };
  }, [book]);
  const byDate = useMemo(() => Object.fromEntries((cal?.days || []).map(d => [d.date, d])), [cal]);
  const [Y, M] = ym.split("-").map(Number);
  const first = new Date(Date.UTC(Y, M - 1, 1));
  const nDays = new Date(Date.UTC(Y, M, 0)).getUTCDate();
  const lead = (first.getUTCDay() + 6) % 7;                       // Monday first
  const cells = [...Array(lead).fill(null), ...Array.from({ length: nDays }, (_, i) => i + 1)];
  const monthDays = (cal?.days || []).filter(d => d.date.startsWith(ym));
  const monthPnl = monthDays.reduce((a, d) => a + d.pnl, 0);
  const maxAbs = Math.max(1, ...monthDays.map(d => Math.abs(d.pnl)));
  const shift = k => { const d = new Date(Date.UTC(Y, M - 1 + k, 1)); setYm(d.toISOString().slice(0, 7)); };
  const sign = v => (v >= 0 ? "+" : "−");
  return (
    <div className="t-card">
      <div className="t-card-head">
        <div className="t-card-title">REALISED P&amp;L · {String(book).toUpperCase()}</div>
        <div className="t-row" style={{ gap: 8 }}>
          <button className="t-btn" onClick={() => shift(-1)}>‹</button>
          <span className="t-meta" style={{ fontFamily: "var(--mono)" }}>{ym}</span>
          <button className="t-btn" onClick={() => shift(1)}>›</button>
        </div>
      </div>
      <div className="t-card-body">
        {!booked ? <div className="t-meta" style={{ fontFamily: "var(--mono)", fontSize: 12 }}>No trades booked for {String(book).toUpperCase()} (phase 1 reads the account only)</div>
         : err ? <div className="t-neg" style={{ fontFamily: "var(--mono)", fontSize: 12 }}>Calendar unavailable: {err}</div>
         : !cal ? <div className="t-meta">Loading…</div> : (
          <>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(7, 1fr)", gap: 3, fontFamily: "var(--mono)", fontSize: 10 }}>
              {["M", "T", "W", "T", "F", "S", "S"].map((d, i) => <div key={i} className="t-meta" style={{ textAlign: "center" }}>{d}</div>)}
              {cells.map((day, i) => {
                if (day == null) return <div key={i} />;
                const date = `${ym}-${String(day).padStart(2, "0")}`;
                const c = byDate[date];
                const a = c ? 0.15 + 0.55 * Math.abs(c.pnl) / maxAbs : 0;
                const bg = !c ? "transparent" : c.pnl >= 0 ? `rgba(34,197,94,${a})` : `rgba(239,68,68,${a})`;
                const tip = c ? `${date}: ${sign(c.pnl)}$${Math.abs(c.pnl).toFixed(2)} · ${c.n} closed, ${c.wins} won` : date;
                return (
                  <div key={i} title={tip}
                       style={{ background: bg, border: "1px solid var(--t-grid)", borderRadius: 3, padding: "3px 4px", minHeight: 30 }}>
                    <div className="t-meta">{day}</div>
                    {c && <div className={c.pnl >= 0 ? "t-pos" : "t-neg"}>{sign(c.pnl)}{Math.abs(c.pnl).toFixed(0)}</div>}
                  </div>
                );
              })}
            </div>
            <div className="t-row" style={{ justifyContent: "space-between", marginTop: 8, fontSize: 11 }}>
              <span className="t-meta">
                MONTH · <span className={monthPnl >= 0 ? "t-pos" : "t-neg"}>{sign(monthPnl)}{fmt$(Math.abs(monthPnl))}</span>
                {" · "}{monthDays.reduce((a, d) => a + d.n, 0)} closed
              </span>
              <span className="t-meta">
                NY exit date
                {cal.unplaced ? <> · <span className="t-neg">{cal.unplaced} closed without exit time or P&amp;L</span></> : null}
              </span>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
