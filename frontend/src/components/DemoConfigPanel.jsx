import React, { useEffect, useState } from "react";

// Demo config state (M12's demo half, R162 a, built 2026-11-30), from /api/ops/demo-config. data/demo_config.json is
// the only source of the demo levels: when it is missing, unreadable or incomplete, demo entries halt with the cause on
// each gate_cycles row. Demo has no broker legs, so its exits run on the last good config (written from each valid
// read); with no last good copy either, demo exits halt too, and this card says so in red. Shows its as-of time; when
// the backend can't be reached the last good response stays on screen, marked stale.
const sthlm = ts => new Date(ts).toLocaleString("sv-SE", { timeZone: "Europe/Stockholm", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });

export default function DemoConfigPanel() {
  const [data, setData]   = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    const load = () => fetch("/api/ops/demo-config")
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
        ? <div><span className="t-pos">AVAILABLE</span> <span className="t-meta">· {data.keys} keys · demo entries and exits use the file's levels</span></div>
        : <div style={{ color: "var(--t-red)" }}>
            <strong>{data.exits === "halted" ? "UNAVAILABLE — DEMO ENTRIES AND EXITS HALTED" : "UNAVAILABLE — DEMO ENTRIES HALTED"}</strong>
            <div className="t-meta" style={{ marginTop: 4 }}>
              {data.cause}. {data.exits === "halted"
                ? "No valid last good copy either: open demo positions are not managed."
                : "Exits run on the last good config."} Restore the file (git, data/backups or by hand); nothing was written over it.
            </div>
          </div>}
      <div className="t-meta" style={{ marginTop: 6 }}>
        LAST GOOD · {data.last_good_path} · {lg.valid ? `last valid read ${sthlm(lg.last_valid_read)}` : <span style={{ color: "var(--t-red)" }}>{lg.cause}</span>}
      </div>
    </div>
  );
}
