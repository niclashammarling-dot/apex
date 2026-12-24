import React, { useEffect, useState } from "react";

// Test tab: M4 rule 1 per book and every reset record, read-only, from /api/ops/m4-resets (R174 a, built 2026-12-07).
// The reset itself is in Settings → M4 reset. Shows its as-of time; when the backend can't be reached the last good
// response stays on screen, marked stale.
const sthlm = ts => new Date(ts).toLocaleString("sv-SE", { timeZone: "Europe/Stockholm", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
const pct = v => `${(v * 100).toFixed(2)}%`;

export default function M4ResetPanel() {
  const [data, setData]   = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    const load = () => fetch("/api/ops/m4-resets")
      .then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })
      .then(d => { setData(d); setError(null); })
      .catch(e => setError(e.message || "unreachable"));
    load();
    const iv = setInterval(load, 60_000);
    return () => clearInterval(iv);
  }, []);
  const banner = error && (
    <div className="t-meta" style={{ color: "var(--t-red)", marginBottom: 8 }}>
      BACKEND OFFLINE ({error}){data ? ` — showing data as of ${sthlm(data.as_of)}` : " — no data loaded yet"}
    </div>
  );
  if (!data) return banner || <div className="t-meta">loading…</div>;
  return (
    <div>
      {banner}
      <div className="t-meta" style={{ marginBottom: 8 }}>AS OF {sthlm(data.as_of)}</div>
      {["live", "demo"].map(k => {
        const b = data.books[k];
        if (b.error) return <div key={k} style={{ color: "var(--t-red)" }}>{k.toUpperCase()} · could not read ({b.error})</div>;
        return (
          <div key={k}>
            {k.toUpperCase()} · {b.guard.failed ? <span style={{ color: "var(--t-red)" }}>LAST STOP, SOMEBODY HAS TO LIFT IT</span> : b.failed ? <span style={{ color: "var(--t-red)" }}>RULE 1 FAILED, LIFTS ITSELF {b.lifts_itself_on}</span> : <span className="t-pos">RULE 1 PASSES</span>}
            <span className="t-meta"> · drawdown {pct(b.drawdown.drawdown)} / {pct(b.max)} · last stop {pct(b.guard.drawdown)} / {pct(b.guard.max)}
              {b.reset ? ` · window since ${sthlm(b.reset.reset_at)}` : " · no reset"}</span>
          </div>
        );
      })}
      <div className="t-meta" style={{ marginTop: 8 }}>
        {data.records.length === 0 ? "NO RESET RECORDS" : data.records.map(r => (
          <div key={r.id}>#{r.id} {sthlm(r.reset_at)} {r.book} · equity ${r.equity.toFixed(2)} peak ${r.peak.toFixed(2)} dd {pct(r.drawdown)} · {r.host_commit.slice(0, 7)}{r.host_dirty ? "+dirty" : ""} · {r.reason}</div>
        ))}
      </div>
    </div>
  );
}
