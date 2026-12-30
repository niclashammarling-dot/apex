import React, { useState, useEffect } from "react";
import {
  CartesianGrid, LineChart, Line, XAxis, YAxis, Tooltip,
  ResponsiveContainer, ReferenceLine,
} from "recharts";
import RegimeBayes from "./RegimeBayes.jsx";
import { AXIS_LINE, AXIS_TEXT, GRID, TOOLTIP_BOX, dateLabel, dateTicks, evenAxis, tint } from "../chartStyle.js";

// Fifteen sectors on eight colours, each solid or dashed: eight is as many as stay apart on this background (measured
// 2026-12-22 with the dataviz palette check, colour-blind reading included; the fifteen hues before gave Industrials,
// Defense and RealEstate three neighbouring pinks). A dashed sector shares its colour with a solid one beside it.
const SECTOR_COLORS = {
  Technology:      "#338ced",
  Semiconductors:  "#338ced",
  Industrials:     "#e76624",
  Defense:         "#e76624",
  Healthcare:      "#00a888",
  Utilities:       "#00a888",
  Energy:          "#d28e05",
  Materials:       "#d28e05",
  ConsumerDisc:    "#e24d8b",
  ConsumerStaples: "#e24d8b",
  RealEstate:      "#0aac23",
  Homebuilders:    "#0aac23",
  Communication:   "#9887ef",
  Transportation:  "#eb6263",
  Financials:      "#eb6263",
};

const SECTOR_DASH = {
  Semiconductors: "5 3", Defense: "5 3", Utilities: "5 3", Materials: "5 3",
  ConsumerStaples: "5 3", Homebuilders: "5 3", Financials: "5 3",
};

const RANGES = [
  { label: "7D",  days: 7    },
  { label: "30D", days: 30   },
  { label: "90D", days: 90   },
  { label: "1Y",  days: 365  },
  { label: "2Y",  days: 730  },
  { label: "5Y",  days: 1825 },
  { label: "ALL", days: 0    },
];

const DEFAULT_COLOR = "var(--t-text-3)";

// The line as it is drawn, beside its name: the text itself stays in the text colour.
function Key({ sector, off }) {
  return (
    <svg width="16" height="8" style={{ flexShrink: 0, opacity: off ? 0.4 : 1 }} aria-hidden="true">
      <line x1="0" x2="16" y1="4" y2="4" stroke={SECTOR_COLORS[sector] ?? DEFAULT_COLOR} strokeWidth="2"
            strokeDasharray={SECTOR_DASH[sector]} />
    </svg>
  );
}

function ChartTooltip({ active, payload, label, intraday }) {
  if (!active || !payload?.length) return null;
  const time = intraday
    ? new Date(label).toLocaleString("sv-SE", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" })
    : String(label).slice(0, 10);
  const sorted = payload.filter(p => p.value != null).sort((a, b) => b.value - a.value);
  return (
    <div style={TOOLTIP_BOX}>
      <div className="t-meta" style={{ marginBottom: 6 }}>{time}</div>
      {sorted.map(p => (
        <div key={p.dataKey} style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 2 }}>
          <Key sector={p.dataKey} />
          <span style={{ flex: 1, color: "var(--t-text-2)" }}>{p.dataKey}</span>
          <span style={{ marginLeft: 12 }}>{p.value.toFixed(2)}</span>
        </div>
      ))}
    </div>
  );
}

// `allocation`: whether the book has its regime layer on, which is all the list under the curve decides. `floor`: whether it asks for a score.
export default function SectorRotation({ allocation = true, floor = true }) {
  const [days,          setDays]       = useState(30);
  const [rawData,       setRawData]    = useState([]);
  const [loading,       setLoading]    = useState(true);
  const [error,         setError]      = useState(null);
  const [hiddenSectors, setHidden]     = useState(() => {
    try {
      const saved = localStorage.getItem("apex_hidden_sectors");
      return saved ? new Set(JSON.parse(saved)) : new Set();
    } catch { return new Set(); }
  });
  const [focus,         setFocus]      = useState(null);    // the sector under the pointer; the rest step back
  const [normalized,    setNormalized] = useState(false);
  const [thresholds,    setThresholds] = useState({});
  const [fallback,      setFallback]   = useState(null);   // backend sector_regime.TICKER_THRESHOLD_DEFAULT, served

  const [showBackfill, setShowBackfill] = useState(false);
  const [bfStart,      setBfStart]      = useState("2020-01-01");
  const [bfEnd,        setBfEnd]        = useState(new Date().toISOString().slice(0, 10));
  const [bfStatus,     setBfStatus]     = useState(null);
  const [bfInserted,   setBfInserted]   = useState(0);
  const [bfError,      setBfError]      = useState(null);
  const bfPollRef = React.useRef(null);

  useEffect(() => {
    fetch("/api/calibrate/ticker-thresholds")
      .then(r => r.ok ? r.json() : {})
      .then(d => { setThresholds(d.thresholds ?? {}); setFallback(d.default_fallback ?? null); })
      .catch(() => {});
  }, []);

  useEffect(() => {
    setLoading(true);
    setError(null);
    fetch(`/api/sectors/history?days=${days}`)
      .then(r => r.ok ? r.json() : Promise.reject(r.status))
      .then(rows => { setRawData(Array.isArray(rows) ? rows : []); setLoading(false); })
      .catch(e => { setError(`Failed to load sector history (${e})`); setLoading(false); });
  }, [days]);

  const sectors = [...new Set(rawData.map(r => r.sector))].sort();
  const tsMap = {};
  for (const row of rawData) {
    if (!tsMap[row.timestamp]) tsMap[row.timestamp] = { timestamp: row.timestamp };
    const score = row.avg_score;
    if (normalized) {
      const thr = thresholds[row.sector] ?? fallback;
      tsMap[row.timestamp][row.sector] = thr > 0 ? Math.round((score / thr) * 1000) / 1000 : score;
    } else {
      tsMap[row.timestamp][row.sector] = score;
    }
  }
  const chartData = Object.values(tsMap).sort((a, b) => new Date(a.timestamp) - new Date(b.timestamp));
  const stride    = Math.max(1, Math.floor(chartData.length / 120));
  // the newest point is always drawn: it is the value the names above the chart carry
  const thinned   = chartData.filter((_, i) => i % stride === 0 || i === chartData.length - 1);
  const latest    = {};
  for (const row of chartData) for (const s of sectors) if (row[s] != null) latest[s] = row[s];
  const ranked    = [...sectors].sort((a, b) => latest[b] - latest[a]);
  const shown     = sectors.filter(s => !hiddenSectors.has(s));
  const limit     = normalized ? 1.0 : fallback;
  const axis      = evenAxis([...thinned.flatMap(row => shown.map(s => row[s])), limit]);
  const long      = days === 0 || days > 90;
  const label     = ts => dateLabel(ts, long);

  function toggleSector(s) {
    setHidden(prev => {
      const next = new Set(prev);
      next.has(s) ? next.delete(s) : next.add(s);
      try { localStorage.setItem("apex_hidden_sectors", JSON.stringify([...next])); } catch {}
      return next;
    });
  }

  function startBackfill() {
    setBfStatus("running"); setBfError(null); setBfInserted(0);
    fetch("/api/sectors/backfill", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ start_date: bfStart, end_date: bfEnd }),
    })
      .then(r => r.ok ? r.json() : r.json().then(e => Promise.reject(e.detail)))
      .then(({ job_id }) => {
        bfPollRef.current = setInterval(() => {
          fetch(`/api/sectors/backfill/${job_id}`)
            .then(r => r.json())
            .then(job => {
              if (job.status === "done") {
                clearInterval(bfPollRef.current);
                setBfStatus("done"); setBfInserted(job.inserted);
                setLoading(true);
                fetch(`/api/sectors/history?days=${days}`)
                  .then(r => r.json()).then(setRawData).finally(() => setLoading(false));
              } else if (job.status === "error") {
                clearInterval(bfPollRef.current);
                setBfStatus("error"); setBfError(job.error);
              }
            });
        }, 3000);
      })
      .catch(e => { setBfStatus("error"); setBfError(String(e)); });
  }

  return (
    <div className="t-card">
      <div className="t-card-head">
        <div className="t-card-title">SECTORS</div>
        <div className="t-row" style={{ gap: 4 }}>
          <button
            className="t-btn"
            onClick={() => setNormalized(v => !v)}
            title={normalized ? "Show raw scores" : "Normalize by each sector's score threshold — makes sectors comparable"}
            style={normalized ? { color: "var(--t-accent)", borderColor: "var(--t-accent)", marginRight: 8 } : { marginRight: 8 }}
          >NORM</button>
          {RANGES.map(r => (
            <button
              key={r.days}
              className={`t-tab${days === r.days ? " t-tab-on" : ""}`}
              onClick={() => setDays(r.days)}
            >{r.label}</button>
          ))}
          <button
            className="t-btn"
            onClick={() => setShowBackfill(v => !v)}
            style={{ marginLeft: 8, ...(showBackfill ? { color: "var(--t-accent)", borderColor: "var(--t-accent)" } : {}) }}
          >↺</button>
        </div>
      </div>

      <div className="t-card-body">
        {showBackfill && (
          <div style={{
            background: "var(--t-bg-3)", border: "1px solid var(--t-border)", borderRadius: 3,
            padding: "10px 14px", marginBottom: 14,
            display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap",
          }}>
            <span className="t-meta">Backfill from</span>
            <input
              type="date" value={bfStart} onChange={e => setBfStart(e.target.value)}
              disabled={bfStatus === "running"}
              style={{
                fontFamily: "var(--mono)", fontSize: 11, padding: "3px 6px",
                background: "var(--t-bg)", border: "1px solid var(--t-border)", borderRadius: 3,
                color: "var(--t-text-1)", colorScheme: "dark",
              }}
            />
            <span className="t-meta">to</span>
            <input
              type="date" value={bfEnd} onChange={e => setBfEnd(e.target.value)}
              disabled={bfStatus === "running"}
              style={{
                fontFamily: "var(--mono)", fontSize: 11, padding: "3px 6px",
                background: "var(--t-bg)", border: "1px solid var(--t-border)", borderRadius: 3,
                color: "var(--t-text-1)", colorScheme: "dark",
              }}
            />
            <button
              className="t-btn"
              onClick={startBackfill}
              disabled={bfStatus === "running"}
              style={{ color: "var(--t-accent)", borderColor: "var(--t-accent)", opacity: bfStatus === "running" ? 0.6 : 1 }}
            >{bfStatus === "running" ? "RUNNING…" : "RUN"}</button>
            {bfStatus === "running" && <span className="t-meta">Computing scores…</span>}
            {bfStatus === "done"    && <span style={{ fontFamily: "var(--mono)", fontSize: 11, color: "var(--t-accent)" }}>✓ {bfInserted} rows inserted</span>}
            {bfStatus === "error"   && <span style={{ fontFamily: "var(--mono)", fontSize: 11, color: "var(--t-red)" }}>Error: {bfError}</span>}
          </div>
        )}

        <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 12 }}>
          {ranked.map(s => {
            const hidden = hiddenSectors.has(s);
            return (
              <button
                key={s}
                onClick={() => toggleSector(s)}
                onMouseEnter={() => setFocus(s)}
                onMouseLeave={() => setFocus(null)}
                title={hidden ? "Show" : "Hide"}
                style={{
                  display: "inline-flex", alignItems: "center", gap: 6,
                  fontFamily: "var(--mono)", fontSize: 11,
                  padding: "3px 8px", borderRadius: 3, cursor: "pointer",
                  border: `1px solid ${focus === s ? "var(--t-text-2)" : "var(--t-border)"}`,
                  background: focus === s ? tint("var(--t-text-2)") : "transparent",
                  color: hidden ? "var(--t-text-3)" : "var(--t-text-2)",
                }}
              >
                <Key sector={s} off={hidden} />
                <span style={hidden ? { textDecoration: "line-through" } : undefined}>{s}</span>
                <span style={{ color: hidden ? "var(--t-text-3)" : "var(--t-text-1)" }}>{latest[s].toFixed(2)}</span>
              </button>
            );
          })}
        </div>

        {loading && (
          <div className="t-meta" style={{ padding: "24px 0", textAlign: "center" }}>Loading…</div>
        )}
        {error && (
          <div style={{ fontFamily: "var(--mono)", fontSize: 12, color: "var(--t-red)", padding: "12px 0" }}>{error}</div>
        )}
        {!loading && !error && thinned.length === 0 && (
          <div className="t-meta" style={{ padding: "24px 0", textAlign: "center" }}>
            No data yet — builds up after first poll cycle.
          </div>
        )}

        {!loading && !error && thinned.length > 0 && (
          <ResponsiveContainer width="100%" height={280}>
            <LineChart data={thinned} margin={{ top: 8, right: 24, left: 0, bottom: 0 }}>
              <CartesianGrid {...GRID} />
              <XAxis
                dataKey="timestamp" ticks={dateTicks(thinned.map(r => r.timestamp), label)} tickFormatter={label}
                interval={0} tick={AXIS_TEXT} axisLine={AXIS_LINE} tickLine={false}
              />
              {axis && <YAxis
                domain={axis.domain} ticks={axis.ticks} interval={0} width={40}
                tick={AXIS_TEXT} axisLine={AXIS_LINE} tickLine={false}
                tickFormatter={v => `${v.toFixed(axis.decimals)}${normalized ? "×" : ""}`}
              />}
              <Tooltip content={<ChartTooltip intraday={days > 0 && days <= 7} />} cursor={{ stroke: "var(--t-text-3)" }} />
              {limit != null && <ReferenceLine y={limit} stroke="var(--t-text-2)" strokeWidth={1.5} strokeDasharray="6 4" />}
              {shown.map(s => (
                <Line
                  key={s} type="linear" dataKey={s}
                  stroke={SECTOR_COLORS[s] ?? DEFAULT_COLOR}
                  strokeWidth={focus === s ? 3 : 1.75}
                  strokeOpacity={focus && focus !== s ? 0.18 : 1}
                  strokeDasharray={SECTOR_DASH[s]}
                  dot={false} connectNulls isAnimationActive={false}
                />
              ))}
            </LineChart>
          </ResponsiveContainer>
        )}

        <div className="t-meta" style={{ marginTop: 8 }}>
          {normalized
            ? "Normalized: score ÷ the sector's calibrated score threshold (the sector-regime default where a sector has none). 1.0× = at threshold."
            : `Raw scores. Dashed line = ${fallback ?? "—"}, the sector-regime default for a sector without a calibrated threshold; ${floor ? "the score lock tests each sector's calibrated one" : "this book buys without a floor on the score, so the line stops nobody here"}. Newest score beside each name; point at a name to lift its line, click to hide it.`}
        </div>
      </div>
      {allocation && <RegimeBayes />}
    </div>
  );
}
