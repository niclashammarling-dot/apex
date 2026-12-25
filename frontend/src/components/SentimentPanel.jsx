import React, { useEffect, useState } from "react";

// What L4 asked Grok and what each source gave the question (2026-12-25, CHECK 17), from /api/ops/sentiment. Each answer opens to its whole
// question: until that day nobody had read one, and it asked for a search that was never made.
const sthlm = ts => new Date(ts).toLocaleString("sv-SE", { timeZone: "Europe/Stockholm", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });

export function sourcesText(d) {
  return Object.entries(d.given).map(([name, g]) => `${name} ${g.answered} of ${d.questions}${g.titles == null ? "" : ` (${g.titles} titles)`}`).join(" · ");
}

export function SentimentAnswers({ d }) {
  if (!d.questions) return <div className="t-meta">No question kept yet. The first is kept when the gate next asks Grok about a name.</div>;
  const sure = ["high", "medium", "low"].map(c => `${d.certainty[c] || 0} ${c}`).join(", ");
  return (
    <div>
      <div className="t-meta" style={{ marginBottom: 6 }}>
        SINCE {sthlm(d.since)} · {d.questions} QUESTIONS ON {d.names} NAMES · MIDDLE SCORE {d.score == null ? "none" : d.score.toFixed(2)} · CERTAINTY {sure}
        {d.no_answer ? ` · ${d.no_answer} WITHOUT AN ANSWER` : ""} · FORM {d.form} · {d.model}
      </div>
      <div className="t-meta" style={{ marginBottom: 6 }}>GAVE THE QUESTION SOMETHING: {sourcesText(d)}</div>
      {d.faults.map(f => <div key={f} className="t-meta" style={{ color: "var(--t-amber)", marginBottom: 6 }}>{f}</div>)}
      <table className="t-tbl">
        <thead><tr><th>Asked</th><th>Name</th><th>Score</th><th>Certainty</th><th>Grok's sentence, and the question</th></tr></thead>
        <tbody>
          {d.latest.map(r => (
            <tr key={`${r.at}${r.ticker}`}>
              <td>{sthlm(r.at)}</td>
              <td><strong>{r.ticker}</strong></td>
              <td>{r.score == null ? "none" : r.score.toFixed(2)}</td>
              <td>{r.conviction || "none"}</td>
              <td style={{ whiteSpace: "normal" }}>
                <details>
                  <summary>{r.summary || "no answer that could be used"}</summary>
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

export default function SentimentPanel() {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    const load = () => fetch("/api/ops/sentiment")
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
      <SentimentAnswers d={data} />
    </div>
  );
}
