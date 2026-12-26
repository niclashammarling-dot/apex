import React, { useEffect, useState } from "react";

// What Claude was asked in L6 and which purchases its answer settled, bought or not (2026-12-28, R245 a; Niclas: "notera vilka affärer som godkäns
// eller inte där L6 var den avgörande faktorn"), from /api/ops/review. Each answer opens to its whole question.
const sthlm = ts => new Date(ts).toLocaleString("sv-SE", { timeZone: "Europe/Stockholm", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
const pct = v => (v == null ? "?" : `${v >= 0 ? "+" : ""}${v.toFixed(1)} %`);

export function bookText(b) {
  const others = Object.entries(b.others).map(([rule, n]) => `${rule} ${n}`).join(", ");
  return `${b.asked} ASKED · ${b.bought.n} BOUGHT ON ITS YES${b.bought.n ? ` (since then ${pct(b.bought.change)} on average)` : ""}`
    + ` · ${b.refused.n} NOT BOUGHT ON ITS NO ALONE${b.refused.n ? ` (since then ${pct(b.refused.change)})` : ""}`
    + (others ? ` · ANOTHER RULE DECIDED: ${others}` : "") + (b.silent ? ` · ${b.silent} WITHOUT AN ANSWER` : "");
}

export function ReviewAnswers({ d }) {
  if (!d.asked) return <div className="t-meta">No answer kept yet. The first is kept when the gate next asks Claude about a name.</div>;
  return (
    <div>
      <div className="t-meta" style={{ marginBottom: 6 }}>SINCE {sthlm(d.since)} · {d.asked} QUESTIONS ON {d.names} NAMES · FORM {d.form} · {d.model}</div>
      {["demo", "live"].map(b => <div key={b} className="t-meta" style={{ marginBottom: 6 }}>{b.toUpperCase()}: {bookText(d.books[b])}</div>)}
      <div className="t-meta" style={{ marginBottom: 6 }}>
        CAN THE PRICE RISE AS FAR AS THE BOOK SELLS AT? {["yes", "no", "unknown"].map(a => `${a}: ${d.room[a].yes} bought or approved, ${d.room[a].no} refused`).join(" · ")}
      </div>
      <table className="t-tbl">
        <thead><tr><th>Asked</th><th>Book</th><th>Name</th><th>Can it rise?</th><th>What came of it</th><th>Since then</th><th>Claude's reason, and the question</th></tr></thead>
        <tbody>
          {d.latest.map(r => (
            <tr key={`${r.at}${r.book}${r.ticker}`}>
              <td>{sthlm(r.at)}</td>
              <td>{r.book}</td>
              <td><strong>{r.ticker}</strong></td>
              <td>{r.room || "none"}</td>
              <td style={{ whiteSpace: "normal" }}>{r.outcome}{r.confidence == null ? "" : ` (${r.decision} ${r.confidence.toFixed(2)})`}</td>
              <td>{pct(r.change)}{r.sold ? ` ${r.sold}` : ""}</td>
              <td style={{ whiteSpace: "normal" }}>
                <details>
                  <summary>{r.reasoning || "no reason given"}</summary>
                  <pre style={{ whiteSpace: "pre-wrap", margin: "6px 0" }}>{r.question}</pre>
                </details>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function ReviewPanel() {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    const load = () => fetch("/api/ops/review")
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
      <ReviewAnswers d={data} />
    </div>
  );
}
