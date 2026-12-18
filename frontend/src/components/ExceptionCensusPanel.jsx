import React, { useEffect, useState } from "react";

// HANDLED EXCEPTIONS (2026-12-18, CHECK 108): what the serving process caught inside backend/ in the last 7 New York
// days, per site, beside the register's treatment (audit/exception_register.json). Unregistered and fault rows first.
export default function ExceptionCensusPanel() {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    const load = () => fetch("/api/ops/exceptions?days=7")
      .then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })
      .then(d => { setData(d); setError(null); })
      .catch(e => setError(e.message || "unreachable"));
    load();
    const iv = setInterval(load, 120_000);
    return () => clearInterval(iv);
  }, []);
  if (!data) return <div className="t-meta" style={error ? { color: "var(--t-red)" } : {}}>{error ? `BACKEND OFFLINE (${error})` : "loading…"}</div>;
  const color = t => t === "fault" ? "var(--t-red)" : t === "unregistered" ? "var(--t-amber)" : "var(--t-text-2)";
  return (
    <div>
      {error && <div className="t-meta" style={{ color: "var(--t-red)", marginBottom: 8 }}>BACKEND OFFLINE ({error}), showing the last response</div>}
      <div className="t-meta" style={{ marginBottom: 8 }}>
        SINCE {data.since} · {data.sites.length} SITE(S) · {data.total} CAUGHT
        {data.sites.length === 0 && <strong style={{ color: "var(--t-red)" }}> · NO ROWS: THE CENSUS IS NOT RUNNING</strong>}
      </div>
      <table className="t-tbl">
        <thead><tr><th>Site</th><th>Type</th><th>Count</th><th>Treatment</th></tr></thead>
        <tbody>
          {data.sites.map(s => (
            <tr key={`${s.site}:${s.qualname}:${s.exc_type}`}>
              <td style={{ fontFamily: "var(--mono)" }}>{s.site}:{s.qualname}</td>
              <td>{s.exc_type}</td>
              <td style={{ textAlign: "right" }}>{s.n}</td>
              <td style={{ color: color(s.treatment) }} title={s.why || ""}>{s.treatment}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
