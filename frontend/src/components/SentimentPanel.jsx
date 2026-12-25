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

// What is written of the same names, judged piece by piece beside the lock (2026-12-28, backend/gate/news_judged.py): it stops nothing.
const way = w => (w == null ? "?" : w > 0 ? `+${w}` : `${w}`);

export function NewsJudged({ d }) {
  if (!d.questions) return <div className="t-meta">Nothing judged piece by piece yet. It begins with the gate's next question.</div>;
  return (
    <div>
      <div className="t-meta" style={{ marginBottom: 6 }}>
        {d.questions} QUESTIONS ON {d.names} NAMES · {d.pieces} PIECES ABOUT THE COMPANY · {d.good} POINT UP, {d.bad} DOWN, {d.clearly_bad} WITH SOMETHING CLEARLY BAD
        {d.without_a_piece ? ` · ${d.without_a_piece} WITHOUT A PIECE, SO WITHOUT A SCORE` : ""}{d.no_answer ? ` · ${d.no_answer} WITHOUT AN ANSWER` : ""} · FORM {d.form}
      </div>
      <div className="t-meta" style={{ marginBottom: 6 }}>ANSWERED: {Object.entries(d.given).map(([k, n]) => `${k} ${n} of ${d.questions}`).join(" · ")}</div>
      <table className="t-tbl">
        <thead><tr><th>Asked</th><th>Name</th><th>Direction</th><th>Pieces</th><th>What has happened, and each piece</th></tr></thead>
        <tbody>
          {d.latest.map(r => (
            <tr key={`${r.at}${r.ticker}`}>
              <td>{sthlm(r.at)}</td>
              <td><strong>{r.ticker}</strong></td>
              <td>{r.score == null ? "none" : r.score.toFixed(2)}</td>
              <td>{r.about ?? 0}{r.bad ? ` (${r.bad} clearly bad)` : ""}</td>
              <td style={{ whiteSpace: "normal" }}>
                <details>
                  <summary>{r.sentence || "nothing told"}</summary>
                  {r.items.map((i, n) => (
                    <div key={n} className="t-meta" style={{ opacity: i.about && !i.again ? 1 : 0.5 }}>
                      {way(i.way)} {i.day} {i.title}{i.about === false ? " (not about the company)" : i.again ? " (told before)" : ""}
                    </div>
                  ))}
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
      <div className="t-meta" style={{ margin: "14px 0 6px", fontWeight: 600 }}>WHAT IS WRITTEN, PIECE BY PIECE (BESIDE THE LOCK, STOPS NOTHING)</div>
      <NewsJudged d={data.beside} />
    </div>
  );
}
