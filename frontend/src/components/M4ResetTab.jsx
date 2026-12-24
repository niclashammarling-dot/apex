import React, { useEffect, useState } from "react";

// Settings → M4 reset (R174 a, built 2026-12-07; vault raw/notes/2026-12/2026-12-03-apex-m4-reset-button-prep.md).
// Resets M4 rule 1 (the realised drawdown) in one book, only while it stands failed; a reason is required. A halt nobody
// has lifted after five sessions lifts itself (Niclas 2026-12-24), and the page says on which day. The
// backend computes the equity, peak and drawdown the record holds; the confirmation step shows them before the write.
// Rules 2 (daily loss cap) and 3 (expectancy) are not reset. The last stop, 20 % under the highest the account has had, is lifted
// here and by nothing else (R242): a reset made while it stands is its own, and begins both counts anew.
const pct = v => `${(v * 100).toFixed(2)}%`;
const usd = v => `$${Number(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const sthlm = ts => new Date(ts).toLocaleString("sv-SE", { timeZone: "Europe/Stockholm" });

// What the tests say of a halt and of the ways to start again, shown while a book stands halted: the button is pressed by
// a person who has read why it was met (vault raw/notes/2026-12/2026-12-23-apex-m4-what-the-halt-does-to-demos-new-form-
// and-how-much-is-out-preregistration.md § Result; apex 1f31df1).
function WhatAHaltHasCost() {
  return (
    <div style={{ color: "var(--text-2)", fontSize: 12, marginTop: 8, maxWidth: 720 }} data-testid="halt-cost">
      Look at whether the data and the orders are right; if they are, start again at once. In the tests (demo's form, a halt at
      16 %, 2000–2026) starting again within five sessions cost nothing that can be seen. Waiting until SPY stands over its
      average cost 0.2 % a year: SPY had then risen 3.9 % since the halt. Every halt came within a quarter of SPY's low. A reset
      begins the count anew from where the account stands.
    </div>
  );
}

// The last stop is lifted by nobody else (R242, Niclas 2026-12-24). What the tests say of it is another thing than of a halt: a form
// that works hardly meets it, so a fault is looked for first (vault raw/notes/2026-12/2026-12-24-apex-m4-the-days-cap-and-the-rule-
// after-forty-trades-preregistration.md § Part C; apex 57bef60).
function WhatTheLastStopSays({ max }) {
  return (
    <div style={{ color: "var(--text-2)", fontSize: 12, marginTop: 8, maxWidth: 720 }} data-testid="last-stop-cost">
      The account has lost {pct(max)} of the most it has had. In the tests (2000–2026) live's form met this from no start within three
      years, and demo's from 7.5 starts of 100 on our own list and none on the index. So look for a fault first: the prices, the orders,
      a trade that lost more than its stop loss. If there is none, lift it: both counts begin anew from where the account stands.
    </div>
  );
}

function BookReset({ b, onDone }) {
  const [reason, setReason]   = useState("");
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy]       = useState(false);
  const [err, setErr]         = useState(null);
  if (b.error) return <div style={{ color: "var(--red)" }}>{b.book.toUpperCase()}: could not read ({b.error})</div>;
  const dd = b.drawdown;
  const last = b.guard.failed, halted = b.failed || last;
  const submit = () => {
    setBusy(true); setErr(null);
    fetch("/api/ops/m4-reset", { method: "POST", headers: { "Content-Type": "application/json" },
                                 body: JSON.stringify({ book: b.book, reason }) })
      .then(r => r.json().then(d => { if (!r.ok) throw new Error(d.detail || `HTTP ${r.status}`); return d; }))
      .then(() => { setConfirm(false); setReason(""); onDone(); })
      .catch(e => setErr(e.message))
      .finally(() => setBusy(false));
  };
  return (
    <div style={{ border: "1px solid var(--border)", padding: 12, marginBottom: 12 }}>
      <div style={{ color: "var(--text-1)", marginBottom: 6 }}>
        {b.book.toUpperCase()} · {last
          ? <span style={{ color: "var(--red)" }}>THE LAST STOP — entries halted until somebody lifts it</span>
          : <>rule 1 {b.failed
          ? <span style={{ color: "var(--red)" }}>FAILED — entries halted</span>
          : <span style={{ color: "var(--green)" }}>passes</span>}</>}
      </div>
      <div style={{ color: "var(--text-2)", fontSize: 12 }}>
        drawdown {pct(dd.drawdown)} of max {pct(b.max)} · peak {usd(dd.peak)} · equity {usd(dd.equity)} (realised)
        {b.reset && <> · window since reset {sthlm(b.reset.reset_at)}</>}
      </div>
      {b.lifts_itself_on && (
        <div style={{ color: "var(--text-1)", fontSize: 12, marginTop: 4 }} data-testid="lifts-itself">
          Halted since {sthlm(b.failed_since)}. Lifts itself on {b.lifts_itself_on} unless somebody does it before.
        </div>
      )}
      <div style={{ color: last ? "var(--red)" : "var(--text-3)", fontSize: 12, marginTop: 4 }}>
        Last stop: {pct(b.guard.drawdown)} of {pct(b.guard.max)} under {usd(b.guard.peak)}, room {pct(b.guard.room)} ({b.guard.basis})
      </div>
      {last ? <WhatTheLastStopSays max={b.guard.max} /> : halted && <WhatAHaltHasCost />}
      {halted && !confirm && (
        <div style={{ marginTop: 8 }}>
          <input value={reason} onChange={e => setReason(e.target.value)} placeholder="Reason (required)"
                 style={{ width: "70%", marginRight: 8 }} />
          <button className="btn-confirm" disabled={!reason.trim()} onClick={() => setConfirm(true)}>{last ? "Lift the last stop…" : "Reset rule 1…"}</button>
        </div>
      )}
      {confirm && (
        <div style={{ marginTop: 8, color: "var(--text-1)" }}>
          The record will hold: {b.book}, rule {last ? "drawdown_guard" : b.rule}, equity {usd(dd.equity)}, peak {usd((last ? b.guard : dd).peak)}, drawdown{" "}
          {pct((last ? b.guard : dd).drawdown)}, reason "{reason.trim()}". Rule 1{last && " and the last stop"} {last ? "restart" : "restarts"} with {usd(dd.equity)} as its peak; the
          expectancy rule and the daily cap are unchanged. Append-only: it cannot be edited or removed.
          <div className="modal-actions" style={{ marginTop: 8 }}>
            <button className="btn-cancel" onClick={() => setConfirm(false)} disabled={busy}>Cancel</button>
            <button className="btn-confirm" onClick={submit} disabled={busy}>Confirm reset</button>
          </div>
        </div>
      )}
      {err && <div style={{ color: "var(--red)", marginTop: 6 }}>Refused: {err}</div>}
    </div>
  );
}

export default function M4ResetTab() {
  const [data, setData]   = useState(null);
  const [error, setError] = useState(null);
  const load = () => fetch("/api/ops/m4-resets")
    .then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })
    .then(d => { setData(d); setError(null); })
    .catch(e => setError(e.message || "unreachable"));
  useEffect(() => { load(); }, []);
  if (error) return <div style={{ color: "var(--red)" }}>Backend unreachable ({error}); nothing can be reset.</div>;
  if (!data) return <div style={{ color: "var(--text-3)" }}>loading…</div>;
  return (
    <div>
      {["live", "demo"].map(k => <BookReset key={k} b={data.books[k]} onDone={load} />)}
      <div style={{ color: "var(--text-3)", fontSize: 12 }}>
        {data.records.length} reset record(s); the Test tab's M4 RESETS card lists them.
      </div>
    </div>
  );
}
