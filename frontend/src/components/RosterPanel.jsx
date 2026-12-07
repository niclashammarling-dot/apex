import React, { useEffect, useState } from "react";

// Roster state (R176 a's fallback role, built 2026-12-07), from /api/ops/roster. data/tickers.json is the roster's only
// source: when it is unreadable, get_sectors() serves the last good copy (written from each valid read, its age the
// time since the last valid read) and roster edits refuse; with no valid copy either, every cycle raises and nothing
// trades, and this card says so in red. Shows its as-of time; when the backend can't be reached the last good response
// stays on screen, marked stale.
const sthlm = ts => new Date(ts).toLocaleString("sv-SE", { timeZone: "Europe/Stockholm", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });

export default function RosterPanel() {
  const [data, setData]   = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    const load = () => fetch("/api/ops/roster")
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
  const lg = data.last_good || {};
  return (
    <div>
      {banner}
      <div className="t-meta" style={{ marginBottom: 8 }}>AS OF {sthlm(data.as_of)} · {data.path}</div>
      {data.available
        ? <div><span className="t-pos">AVAILABLE</span> <span className="t-meta">· {data.sectors} sectors · cycles and edits use the file</span></div>
        : <div style={{ color: "var(--t-red)" }}>
            <strong>{data.serving === "unavailable" ? "UNAVAILABLE — EVERY CYCLE RAISES, NOTHING TRADES" : "UNREADABLE — CYCLES RUN ON THE LAST GOOD COPY"}</strong>
            <div className="t-meta" style={{ marginTop: 4 }}>
              {data.cause}. Roster edits refuse until the file is restored (git: data/tickers.json is tracked); nothing was written over it.
            </div>
          </div>}
      <div className="t-meta" style={{ marginTop: 6 }}>
        LAST GOOD · {data.last_good_path} · {lg.valid ? `last valid read ${sthlm(lg.last_valid_read)}` : <span style={{ color: "var(--t-red)" }}>{lg.cause}</span>}
      </div>
    </div>
  );
}
