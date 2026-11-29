import React, { useEffect, useState } from "react";

// The CRITICAL ledger on the NIGHTLY AUDIT card (2026-11-29, the ledger remainder; R119, R160 a), from
// /api/ops/critical-ledger: the open items (red when past the bundle they reached, CHECK 104), the newest
// dispositions with their action and reference, and how many runtime alerts wait for tonight's fold.
// Shows its as-of night and says so when the backend can't be reached instead of an empty card.
const short = s => (s || "").length > 90 ? `${s.slice(0, 90)}…` : (s || "");

export default function CriticalLedgerPanel() {
  const [data, setData]   = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    const load = () => fetch("/api/ops/critical-ledger")
      .then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })
      .then(d => { setData(d); setError(null); })
      .catch(e => setError(e.message || "unreachable"));
    load();
    const iv = setInterval(load, 300_000);
    return () => clearInterval(iv);
  }, []);

  const banner = error && (
    <div className="t-meta" style={{ color: "var(--t-red)", marginBottom: 8 }}>
      LEDGER UNREAD ({error}){data ? ` — showing the ledger of ${data.updated}` : " — no data loaded yet"}
    </div>
  );
  if (!data) return banner || <div className="t-meta">loading…</div>;
  const late = new Set(data.past_bundle || []);

  return (
    <div style={{ marginBottom: 12 }}>
      {banner}
      <div className="t-meta" style={{ marginBottom: 6 }}>
        CRITICAL LEDGER · NIGHT {data.updated}
        {" · "}OPEN <strong style={{ color: data.open.length ? "var(--t-red)" : "var(--t-text-1)" }}>{data.open.length}</strong>
        {" · "}PAST BUNDLE <strong style={{ color: late.size ? "var(--t-red)" : "var(--t-text-1)" }}>{late.size}</strong>
        {" · "}DISPOSED {data.disposed_total}
        {" · "}RUNTIME LINES {data.runtime_lines}
      </div>
      {data.open.map(it => (
        <div key={it.key} className="t-meta" style={{ color: late.has(it.key) ? "var(--t-red)" : "var(--t-text-1)" }}>
          OPEN {it.check} · {short(it.name)} · since {it.first_seen} · {it.cleared ? `cleared ${it.cleared}` : "standing"}
        </div>
      ))}
      {data.disposed.slice(0, 5).map(it => (
        <div key={it.key} className="t-meta">
          {it.disposition.action.toUpperCase()} {it.check} · {short(it.name)} · {short(it.disposition.ref)}
          {it.disposition.date ? ` · ${it.disposition.date}` : ""}
        </div>
      ))}
    </div>
  );
}
