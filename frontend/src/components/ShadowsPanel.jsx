import React, { useEffect, useState } from "react";

// Everything that runs beside the trading and decides nothing (Niclas 2026-12-12: "Jag har ingen överblick över vad och hur shadow mode fungerar idag"),
// from /api/ops/shadows: what it would do, since when, what it has said, when it last wrote and what its reading waits for.
const sthlm = ts => new Date(ts).toLocaleString("sv-SE", { timeZone: "Europe/Stockholm", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
const wrap = { whiteSpace: "normal", verticalAlign: "top" };
const day = { whiteSpace: "nowrap", verticalAlign: "top" };

export function Shadows({ d }) {
  return (
    <div>
      <div className="t-meta" style={{ marginBottom: 6 }}>{d.shadows.length} RUNNING · COUNTED AS NAMES AND DAYS · AS OF {sthlm(d.as_of)}</div>
      <table className="t-tbl">
        <thead><tr><th>In shadow</th><th>What it would do</th><th>Since</th><th>What it has said</th><th>Last</th><th>What its reading waits for</th><th>Read</th></tr></thead>
        <tbody>
          {d.shadows.map(s => (
            <tr key={s.name}>
              <td style={wrap}><strong>{s.name}</strong></td>
              <td style={wrap}>{s.would}</td>
              <td style={day}>{s.since}</td>
              <td style={wrap}>
                {s.error ? <span style={{ color: "var(--t-red)" }}>could not be read: {s.error}</span> : s.said.map(line => <div key={line}>{line}</div>)}
              </td>
              <td style={day}>{s.last || "—"}</td>
              <td style={wrap}>{s.waits_for}</td>
              <td style={s.due.startsWith("20") ? day : wrap} title={`${s.row} · ${s.runs_in}`}>{s.due}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="t-meta" style={{ margin: "12px 0 6px" }}>SWITCHED OFF IN DEMO, IN FORCE IN LIVE</div>
      {d.off.length === 0 && <div className="t-meta">none</div>}
      {d.off.map(o => (
        <details key={o.key} className="t-meta" style={{ marginBottom: 4 }}>
          <summary><strong>{o.key}</strong> · {o.since} · {o.shadow ? `still written down: ${o.shadow}` : "writes down nothing"}</summary>
          <div style={{ margin: "4px 0 8px" }}>{o.why}</div>
        </details>
      ))}
      {Object.entries(d.resting).map(([name, why]) => <div key={name} className="t-meta" style={{ marginTop: 8 }}>NAMED A SHADOW AND NOT RUNNING: {name}. {why}.</div>)}
    </div>
  );
}

export default function ShadowsPanel() {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    const load = () => fetch("/api/ops/shadows")
      .then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })
      .then(d => { setData(d); setError(null); })
      .catch(e => setError(e.message || "unreachable"));
    load();
    const iv = setInterval(load, 120_000);
    return () => clearInterval(iv);
  }, []);
  if (!data) return <div className="t-meta" style={error ? { color: "var(--t-red)" } : {}}>{error ? `BACKEND OFFLINE (${error})` : "loading…"}</div>;
  return (
    <div>
      {error && <div className="t-meta" style={{ color: "var(--t-red)", marginBottom: 8 }}>BACKEND OFFLINE ({error}), showing data as of {sthlm(data.as_of)}</div>}
      <Shadows d={data} />
    </div>
  );
}
