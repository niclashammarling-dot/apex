import React, { useEffect, useState } from "react";

// L3 SHADOW (R088 a, built 2026-12-16): L3's per-sector thresholds calibrated from the 07-07 reset beside the live
// ones, and the tickers the shadow would have added or removed at the candidate filter, from /api/ops/l3-shadow.
// The switch is its own ruling after a week of rows. Last good response stays on screen when the backend is down.
const sthlm = ts => new Date(ts).toLocaleString("sv-SE", { timeZone: "Europe/Stockholm", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
const f3 = v => (v == null ? "fallback" : v.toFixed(3));

export default function L3ShadowPanel() {
  const [data, setData]   = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    const load = () => fetch("/api/ops/l3-shadow?days=7")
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
      <div className="t-meta" style={{ marginBottom: 10 }}>
        AS OF {sthlm(data.as_of)} · WEEK {data.week}
        {!data.shadow_present && <strong style={{ color: "var(--t-red)" }}> · NO SHADOW THRESHOLDS THIS WEEK</strong>}
      </div>
      <table className="t-tbl" style={{ marginBottom: 10 }}>
        <thead><tr><th>Sector</th><th>Current</th><th>From 07-07</th><th>Δ</th></tr></thead>
        <tbody>
          {data.thresholds.map(t => (
            <tr key={t.sector}>
              <td>{t.sector}</td><td>{f3(t.current)}</td><td>{f3(t.shadow)}</td>
              <td>{t.current != null && t.shadow != null ? (t.shadow - t.current >= 0 ? "+" : "") + (t.shadow - t.current).toFixed(3) : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {data.disagreements.length === 0 ? <div className="t-meta">no disagreements recorded in 7 days</div> : (
        <table className="t-tbl">
          <thead><tr><th>Date</th><th>Book</th><th>Sector</th><th>Shadow</th><th>Tickers</th><th>Ticker-cycles</th></tr></thead>
          <tbody>
            {data.disagreements.map((r, i) => (
              <tr key={i}><td>{r.d.slice(5)}</td><td>{r.book}</td><td>{r.sector}</td><td>{r.verdict}</td><td>{r.n}</td><td>{r.cycles}</td></tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
