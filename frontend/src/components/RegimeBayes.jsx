import React, { useState, useEffect } from "react";

// A session's result is written the next morning before the open; show that time beside the session date.
const sthlm = iso => new Intl.DateTimeFormat("sv-SE", { timeZone: "Europe/Stockholm", year: "numeric",
  month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }).format(new Date(iso));
import HoverTooltip, { TipRow, TipHeader } from "./HoverTooltip";
import { tint } from "../chartStyle.js";

const EXCLUDED_SECTORS = new Set(["Financials", "ConsumerStaples", "Utilities", "Materials"]);

// Active sectors not yet in the backend leaderboard get placeholder rows (posterior=0)
// so newly added sectors appear immediately rather than waiting for first EOD run.
const ACTIVE_SECTORS = [
  "Technology","Healthcare","Energy","Industrials","ConsumerDisc",
  "Communication","RealEstate","Semiconductors","Defense",
  "Homebuilders","Transportation",
];

// The leader in the accent, the rest in the text colour: rank is already written on the row.
const accent = i => i === 0 ? "var(--t-accent)" : "var(--t-text-2)";

function TraceRow({ label, value, highlight }) {
  return (
    <div style={{ display: "flex", justifyContent: "space-between", padding: "1px 0" }}>
      <span style={{ fontFamily: "var(--mono)", fontSize: 10, color: "var(--t-text-3)" }}>{label}</span>
      <span style={{ fontFamily: "var(--mono)", fontSize: 10, color: highlight ? "var(--t-text-1)" : "var(--t-text-2)", fontWeight: highlight ? 600 : 400 }}>
        {value}
      </span>
    </div>
  );
}

function LeaderboardRow({ entry, i, isOpen, onToggle }) {
  const [tip, setTip] = useState(null);
  const hasAlloc = entry.allocation > 0;
  const col      = accent(i);
  const trace    = entry.signal_trace ?? {};
  const postPct  = Math.round(entry.posterior * 100);
  const allocPct = Math.round(entry.allocation * 100);

  return (
    <div>
      <div
        onMouseMove={e => setTip({ x: e.clientX, y: e.clientY })}
        onMouseLeave={() => setTip(null)}
        onClick={() => onToggle(entry.sector)}
        style={{
          display: "flex", alignItems: "center", gap: 8,
          padding: "8px 14px", borderTop: "1px solid var(--t-border)",
          cursor: "pointer",
          background: isOpen ? "var(--t-bg-3)" : "transparent",
        }}
      >
        <HoverTooltip pos={tip}>
          <TipHeader>{entry.sector}</TipHeader>
          <TipRow label="Rank"       value={`#${entry.rank}`} />
          <TipRow label="Posterior"  value={`${postPct}%`} />
          <TipRow label="Adj Score"  value={entry.adjusted_score.toFixed(3)} />
          <TipRow label="Allocation" value={hasAlloc ? `${allocPct}%` : "—"} />
          {trace.lr_ticker != null && <TipRow label="LR Tickers" value={`×${trace.lr_ticker.toFixed(3)}`} />}
          {trace.lr_etf    != null && <TipRow label="LR ETF"     value={`×${trace.lr_etf.toFixed(3)}`} />}
          {trace.lr_rs     != null && <TipRow label="LR RS"      value={`×${trace.lr_rs.toFixed(3)}`} />}
          {trace.lr_ipo    != null && <TipRow label="LR IPO"     value={`×${trace.lr_ipo.toFixed(3)}`} />}
        </HoverTooltip>

        <span className="t-pill" style={{ color: col, background: tint(col), fontSize: 9, minWidth: 24, textAlign: "center", flexShrink: 0 }}>
          #{entry.rank}
        </span>

        <span style={{ fontFamily: "var(--mono)", fontSize: 12, color: hasAlloc ? "var(--t-text-1)" : "var(--t-text-3)", fontWeight: hasAlloc ? 600 : 400, flex: 1, minWidth: 0 }}>
          {entry.sector}
        </span>

        <span style={{ fontFamily: "var(--mono)", fontSize: 11, color: "var(--t-text-2)", minWidth: 38, textAlign: "right", flexShrink: 0 }}
              title="Score × posterior: what the rank and the allocation go by">
          {entry.adjusted_score.toFixed(3)}
        </span>
        <span style={{ fontFamily: "var(--mono)", fontSize: 11, minWidth: 52, textAlign: "right", flexShrink: 0 }}
              className={entry.delta == null ? "t-meta" : entry.delta >= 0 ? "t-pos" : "t-neg"} title="The posterior's change since the session before">
          {entry.delta == null ? "—" : `${entry.delta >= 0 ? "+" : "−"}${Math.abs(entry.delta).toFixed(3)}`}
        </span>

        {hasAlloc ? (
          <div style={{ display: "flex", alignItems: "center", justifyContent: "flex-end", gap: 6, flexShrink: 0, width: 88 }}>
            <div style={{ background: "var(--t-border)", borderRadius: 2, height: 4, width: 40 }}>
              <div style={{ width: `${allocPct}%`, height: "100%", background: col, borderRadius: 2 }} />
            </div>
            <span style={{ fontFamily: "var(--mono)", fontSize: 12, color: col, fontWeight: 700, minWidth: 32 }}>{allocPct}%</span>
          </div>
        ) : (
          <span style={{ fontFamily: "var(--mono)", fontSize: 10, color: "var(--t-text-3)", width: 88, flexShrink: 0, textAlign: "right" }}>no alloc</span>
        )}

        <span style={{ fontFamily: "var(--mono)", fontSize: 10, color: "var(--t-text-3)" }}>{isOpen ? "▲" : "▼"}</span>
      </div>

      {isOpen && (
        <div style={{
          borderTop: `1px solid var(--t-border)`,
          padding: "8px 14px 10px 42px",
          background: "var(--t-bg)",
          display: "grid", gridTemplateColumns: "1fr 1fr", gap: "2px 24px",
        }}>
          <TraceRow label="recovering tickers"   value={trace.recovering_tickers ?? "—"} />
          <TraceRow label="ETF signed streak"    value={trace.etf_signed_streak ?? "—"} />
          <TraceRow label="leader decline days"  value={trace.leader_decline_days ?? "—"} />
          <TraceRow label="IPO share"            value={trace.ipo_share != null ? `${(trace.ipo_share * 100).toFixed(0)}%` : "—"} />
          <TraceRow label="prior"                value={trace.prior != null ? (trace.prior * 100).toFixed(1) + "%" : "—"} />
          <TraceRow label="after tickers"        value={trace.after_tickers != null ? (trace.after_tickers * 100).toFixed(1) + "%" : "—"} highlight />
          <TraceRow label="after ETF"            value={trace.after_etf != null ? (trace.after_etf * 100).toFixed(1) + "%" : "—"} highlight />
          <TraceRow label="after RS"             value={trace.after_rs != null ? (trace.after_rs * 100).toFixed(1) + "%" : "—"} highlight />
          <TraceRow label="after IPO"            value={trace.after_ipo != null ? (trace.after_ipo * 100).toFixed(1) + "%" : "—"} highlight />
          <TraceRow label="after rank"           value={trace.after_rank != null ? (trace.after_rank * 100).toFixed(1) + "%" : "—"} highlight />
          <TraceRow label="LR ticker"            value={trace.lr_ticker != null ? `×${trace.lr_ticker.toFixed(3)}` : "—"} />
          <TraceRow label="LR ETF"               value={trace.lr_etf != null ? `×${trace.lr_etf.toFixed(3)}` : "—"} />
          <TraceRow label="LR RS"                value={trace.lr_rs != null ? `×${trace.lr_rs.toFixed(3)}` : "—"} />
          <TraceRow label="LR IPO"               value={trace.lr_ipo != null ? `×${trace.lr_ipo.toFixed(3)}` : "—"} />
          <TraceRow label="LR rank"              value={trace.lr_rank != null ? `×${trace.lr_rank.toFixed(3)}` : "—"} />
        </div>
      )}
    </div>
  );
}

export default function RegimeBayes() {
  const [data,       setData]       = useState(null);
  const [loading,    setLoading]    = useState(true);
  const [error,      setError]      = useState(null);
  const [expanded,   setExpanded]   = useState({});
  const [showIpo,    setShowIpo]    = useState(false);
  const [triggering, setTriggering] = useState(false);
  const [triggerMsg, setTriggerMsg] = useState(null);

  function load() {
    setLoading(true);
    fetch("/api/sectors/regime-bayes")
      .then(r => r.ok ? r.json() : Promise.reject(r.status))
      .then(d => {
        if (d?.leaderboard) {
          const seen = new Set(d.leaderboard.map(e => e.sector));
          ACTIVE_SECTORS.forEach(s => {
            if (!seen.has(s))
              d.leaderboard.push({ sector: s, posterior: 0, adjusted_score: 0,
                                   allocation: 0, rank: 99, signal_trace: {} });
          });
        }
        setData(d); setLoading(false);
      })
      .catch(e => { setError(`Failed to load (${e})`); setLoading(false); });
  }

  useEffect(() => { load(); }, []);

  function toggle(sector) {
    setExpanded(prev => ({ ...prev, [sector]: !prev[sector] }));
  }

  function triggerRun() {
    setTriggering(true);
    setTriggerMsg(null);
    fetch("/api/sectors/regime-bayes/run", { method: "POST" })
      .then(r => r.ok ? r.json() : Promise.reject())
      // The POST without persist is a preview on intraday inputs: it writes nothing, and the card below keeps the
      // last close's persisted result. Show the preview's own answer instead of "Done" (2026-11-30: "Done" beside
      // "as of 2026-11-27" read as a failed update; the response was thrown away).
      .then(d => {
        const q = d?.qualifiers?.length ? d.qualifiers.join(", ") : "none";
        const top = (d?.leaderboard ?? [])[0];
        const best = top ? ` (best ${top.sector} ${top.adjusted_score.toFixed(3)})` : "";
        setTriggerMsg(`Preview, not saved: qualifiers ${q}${best}`);
      })
      .catch(() => setTriggerMsg("Failed"))
      .finally(() => setTriggering(false));
  }

  if (loading) return null;
  if (error) return (
    <div style={{ padding: "10px 14px", fontFamily: "var(--mono)", fontSize: 11, color: "var(--t-red)" }}>{error}</div>
  );

  // Drawn inside the sector card (2026-12-22): the list under the curve it explains.
  return (
    <div style={{ borderTop: "1px solid var(--t-border)" }}>
      <div className="t-card-head">
        <div className="t-card-title">
          ALLOCATION
          {data?.date && <span className="t-meta" style={{ marginLeft: 8, whiteSpace: "nowrap" }}
            title={data.computed_at ? `Computed ${sthlm(data.computed_at)} Stockholm` : undefined}>{String(data.date).slice(5)} CLOSE</span>}
          {data?.date && data.stale !== false && <span className="t-meta" style={{ marginLeft: 8, color: "var(--t-amber)" }}>
            {data.stale ? `STALE · due ${data.expected_date}` : "STALENESS UNKNOWN"}
          </span>}
        </div>
        <div className="t-row" style={{ gap: 8 }}>
          {triggerMsg && (
            <span style={{ fontFamily: "var(--mono)", fontSize: 10, color: triggerMsg === "Failed" ? "var(--t-red)" : "var(--t-accent)" }}>
              {triggerMsg}
            </span>
          )}
          <button className="t-btn" onClick={triggerRun} disabled={triggering} style={{ opacity: triggering ? 0.5 : 1 }}>
            {triggering ? "RUNNING…" : "⟳ RUN"}
          </button>
        </div>
      </div>

      {!data?.available && (
        <div className="t-card-body" style={{ fontFamily: "var(--mono)", fontSize: 11, color: "var(--t-text-3)" }}>
          {data?.reason ?? "Waiting for first EOD regime run."}
          <span style={{ marginLeft: 8, opacity: 0.6 }}>⟳ RUN previews on intraday inputs and saves nothing; the saved result is computed before each open (08:30 ET) from the last close.</span>
        </div>
      )}

      {data?.available && data.leaderboard
        .filter(e => !EXCLUDED_SECTORS.has(e.sector))
        .map((entry, i) => (
          <LeaderboardRow key={entry.sector} entry={entry} i={i} isOpen={!!expanded[entry.sector]} onToggle={toggle} />
        ))}

      {data?.available && data.ipo_context && (
        <div style={{ borderTop: "1px solid var(--t-border)", padding: "8px 14px" }}>
          <button
            onClick={() => setShowIpo(v => !v)}
            className="t-btn"
            style={{ fontSize: 10 }}
          >
            {showIpo ? "▲" : "▼"} IPO SENTIMENT
          </button>
          {showIpo && (
            <pre style={{
              fontFamily: "var(--mono)", fontSize: 10, color: "var(--t-text-2)",
              background: "var(--t-bg)", border: "1px solid var(--t-border)",
              borderRadius: 4, padding: "8px 12px", marginTop: 8,
              whiteSpace: "pre-wrap", lineHeight: 1.6,
            }}>
              {data.ipo_context}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}
