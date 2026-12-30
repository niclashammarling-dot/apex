import React, { useEffect, useState } from "react";
import { CONFIG_LABELS, configValue } from "../configLabels.js";
import { allStopsHit, withLevels } from "../risk.js";

// The first questions the page answers (R221 a, Niclas 2026-12-22): does it work, what can be lost, does the challenger
// win, what happened today and why. One answer from /api/ops/cockpit; a part that could not be read says why.

const POLL_MS = 60_000;
const money = (n, d = 2) => (n < 0 ? "−" : "") + "$" + Math.abs(n).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
const share = (v, d = 1) => (v < 0 ? "−" : "+") + Math.abs(v * 100).toFixed(d) + "%";
const minutes = m => m == null ? "never" : m < 1 ? "just now" : m < 90 ? `${Math.round(m)} min ago` : m < 48 * 60 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} days ago`;
const mono = { fontFamily: "var(--mono)", fontSize: 12 };

export function useCockpit() {
  const [data, setData] = useState(null);
  useEffect(() => {
    let on = true;
    const load = () => fetch("/api/ops/cockpit")
      .then(r => r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`)))
      .then(d => on && setData(d))
      .catch(e => on && setData({ error: String(e.message ?? e) }));
    load();
    const iv = setInterval(load, POLL_MS);
    return () => { on = false; clearInterval(iv); };
  }, []);
  return data;
}

function Card({ title, meta, children, alert }) {
  return (
    <div className="t-card" style={alert ? { borderColor: "var(--t-amber)" } : undefined}>
      <div className="t-card-head"><div className="t-card-title">{title}</div>{meta && <div className="t-meta">{meta}</div>}</div>
      <div className="t-card-body">{children}</div>
    </div>
  );
}

const Unread = ({ what, why }) => <div style={{ ...mono, color: "var(--t-amber)" }}>{what} could not be read: {why}</div>;

// ── does it work ─────────────────────────────────────────────────────────────

// [{label, text, bad}] in the order they are read; a fault says what it is in words, not by colour alone.
export function statusItems(c) {
  const s = c?.status;
  if (!s || s.error || c.error) return [{ label: "STATUS", text: `not read: ${c?.error ?? s?.error ?? "no answer yet"}`, bad: true }];
  const gate = b => ({ label: `${b.toUpperCase()} GATE`, bad: s.gate[b].late || s.gate[b].halted,
    text: s.gate[b].halted ? "halted" : `${minutes(s.gate[b].age_min)}${s.gate[b].late ? ", late" : ""}` });
  return [
    gate("demo"), gate("live"),
    { label: "SCORES", text: `${minutes(s.scores.age_min)}${s.scores.late ? ", late" : ""}`, bad: s.scores.late },
    { label: "CRITICAL", text: s.criticals.open ? `${s.criticals.open} open` : "none open", bad: s.criticals.open > 0 },
    { label: "LAST AUDIT", text: `${s.night.critical} critical, ${s.night.warning} warnings`, bad: s.night.critical > 0 },
  ];
}

export function StatusLine({ cockpit, onOpen }) {
  if (!cockpit) return null;
  const items = statusItems(cockpit), bad = items.filter(i => i.bad).length;
  return (
    <button className="t-status" onClick={onOpen} title="Open the checks" data-bad={bad > 0}>
      <strong style={{ color: bad ? "var(--t-amber)" : "var(--t-accent)" }}>{bad ? `${bad} TO LOOK AT` : "WORKING"}</strong>
      {items.map(i => (
        <span key={i.label} style={{ whiteSpace: "nowrap" }}>
          <span className="t-meta">{i.label}</span>{" "}
          <span style={{ color: i.bad ? "var(--t-amber)" : "var(--t-text-1)" }}>{i.bad ? "▲ " : ""}{i.text}</span>
        </span>
      ))}
    </button>
  );
}

// ── what can be lost ─────────────────────────────────────────────────────────

export function RiskCard({ cockpit, mode, positions, balance }) {
  const r = cockpit?.books?.[mode]?.risk;
  if (!r) return null;
  if (r.error) return <Card title="RISK"><Unread what="The risk" why={r.error} /></Card>;
  const hit = allStopsHit(withLevels(positions, r.positions));
  const h = r.halt, used = Math.min(1, h.drawdown / h.max);
  const halts = !h.halted && positions?.length > 0 && -hit.realised >= h.room;
  const tight = h.halted || halts || used >= 0.75;
  return (
    <Card title="RISK" alert={tight}>
      <div className="t-meta">IF EVERY STOP IS HIT</div>
      <div className="t-num-lg">{positions?.length ? money(hit.fromNow) : money(0)}</div>
      <div className="t-meta" style={{ marginTop: 2 }}>
        {positions?.length ? `${balance ? share(hit.fromNow / balance) + " of the account, " : ""}${positions.length} open` : "nothing open"}
        {hit.unknown.length > 0 && <span style={{ color: "var(--t-amber)" }}> · no stop known for {hit.unknown.join(", ")}</span>}
      </div>
      <div className="t-row" style={{ justifyContent: "space-between", marginTop: 14 }}>
        <span className="t-meta">CLOSED TRADES, FROM PEAK</span>
        <span style={mono}>{(h.drawdown * 100).toFixed(1)}% <span className="t-meta">of {(h.max * 100).toFixed(0)}% allowed</span></span>
      </div>
      <div role="img" aria-label={`${(used * 100).toFixed(0)} percent of the allowed fall is used`}
           style={{ height: 8, marginTop: 6, background: "var(--t-bg-3)", border: "1px solid var(--t-border)", borderRadius: 2 }}>
        <div style={{ width: `${used * 100}%`, height: "100%", background: tight ? "var(--t-amber)" : "var(--t-text-2)" }} />
      </div>
      <div style={{ ...mono, marginTop: 8, lineHeight: 1.5, color: tight ? "var(--t-amber)" : "var(--t-text-2)" }}>
        {h.halted ? `The book is halted: no new purchases until M4 is reset, ${h.lifts_itself_on ? `by hand or by itself on ${h.lifts_itself_on}` : "which somebody has to do: it stands at its last stop"}.`
          : `${money(h.room)} more in realised losses halts the book.`}
        {halts && " The open stops alone would do it."}
      </div>
    </Card>
  );
}

// The line from a position's stop to its target, with the entry, the profit lock's trigger and the price on it.
export function LevelBar({ level }) {
  if (!level) return <span className="t-meta">—</span>;
  const tick = (x, color, title) => x == null ? null
    : <line x1={4 + x * 132} x2={4 + x * 132} y1="3" y2="13" stroke={color} strokeWidth="1.5"><title>{title}</title></line>;
  return (
    <div title={`Stop ${level.stop.toFixed(2)} · target ${level.target.toFixed(2)}${level.locked ? " · profit lock on" : ""}`}>
      <svg width="140" height="16" role="img" aria-label={`${share(level.toStop)} to the stop, ${share(level.toTarget)} to the target`} style={{ display: "block" }}>
        <line x1="4" x2="136" y1="8" y2="8" stroke="var(--t-rule)" strokeWidth="2" />
        {tick(level.entry, "var(--t-text-2)", "Entry")}
        {tick(level.lock, "var(--t-accent)", "The profit lock starts here")}
        <circle cx={4 + level.now * 132} cy="8" r="4.5" fill="var(--t-text-1)" stroke="var(--t-bg-2)" strokeWidth="2" />
      </svg>
      <div className="t-row" style={{ justifyContent: "space-between", width: 140, fontSize: 10, color: "var(--t-text-2)" }}>
        <span>{share(level.toStop)}</span>{level.locked && <span style={{ color: "var(--t-accent)" }}>LOCKED</span>}<span>{share(level.toTarget)}</span>
      </div>
    </div>
  );
}

// ── what happened today, and why ─────────────────────────────────────────────

export function TodayCard({ cockpit, mode, funnel }) {
  const [open, setOpen] = useState(null);
  const [all, setAll] = useState(false);
  const t = cockpit?.books?.[mode]?.today;
  if (!t) return null;
  if (t.error) return <Card title="TODAY, AND WHY"><Unread what="The day" why={t.error} /></Card>;
  const top = t.reasons[0], most = Math.max(1, ...t.reasons.map(r => r.tickers.length));
  const head = t.bought.length ? `Bought ${t.bought.join(", ")}.` : t.looked_at ? "Nothing bought." : "The gate has not looked at anything yet.";
  const why = !t.bought.length && top ? ` ${top.tickers.length} of ${t.looked_at} stopped because ${top.words}.` : "";
  return (
    <Card title={t.is_today ? "TODAY, AND WHY" : `${t.session ?? "NO SESSION"}, AND WHY`}
          meta={<button className={`t-tab${all ? " t-tab-on" : ""}`} style={{ padding: "2px 8px", fontSize: 10 }} onClick={() => setAll(v => !v)}>ALL TIME</button>}>
      <div style={{ fontSize: 15, lineHeight: 1.45 }}>{head}{why}</div>
      <div className="t-meta" style={{ margin: "4px 0 12px" }}>
        {t.last_bought ? `Last purchase ${t.last_bought.slice(0, 10)}, ${t.sessions_since_bought} ${t.sessions_since_bought === 1 ? "session" : "sessions"} ago` : "No purchase on record"}
        {t.under_bar > 0 && ` · ${t.under_bar} more had a score under their sector's bar at the last look`}
        {t.sold.length > 0 && ` · sold ${t.sold.map(s => `${s.ticker} ${s.exit_reason ?? ""} ${money(s.pnl ?? 0)}`).join(", ")}`}
      </div>
      {!all && t.reasons.map(r => (
        <div key={r.code}>
          <button className="t-why" onClick={() => setOpen(o => o === r.code ? null : r.code)} aria-expanded={open === r.code}>
            <span style={{ color: "var(--t-text-1)" }}>{r.words}</span>
            <span className="t-funnel-track"><span className="t-funnel-fill" style={{ display: "block", width: `${100 * r.tickers.length / most}%`, background: "var(--t-amber)", opacity: 0.55 }} /></span>
            <span className="t-funnel-count">{r.tickers.length}</span>
          </button>
          {open === r.code && (
            <div style={{ ...mono, fontSize: 11, color: "var(--t-text-2)", lineHeight: 1.55, padding: "2px 0 8px" }}>
              {r.tickers.join(", ")}{r.detail && <div>{r.detail}</div>}
            </div>
          )}
        </div>
      ))}
      {all && funnel}
    </Card>
  );
}

// ── does the challenger win ──────────────────────────────────────────────────

function Compare({ label, both }) {
  const cell = (f, k) => f[k] == null ? "—" : k === "mean_return" ? share(f[k], 2) : k === "win_rate" ? `${Math.round(f[k] * 100)}%` : f[k].toFixed(2);
  const better = !both.demo.closed || !both.live.closed ? null : both.demo.mean_return > both.live.mean_return ? "demo" : "live";
  return (
    <>
      <tr><td colSpan={5} className="t-meta" style={{ paddingTop: 10 }}>{label}</td></tr>
      {["demo", "live"].map(b => (
        <tr key={b}>
          <td><strong>{b.toUpperCase()}</strong>{better === b && <span className="t-meta"> ahead</span>}</td>
          <td style={{ textAlign: "right" }}>{both[b].closed}</td>
          <td style={{ textAlign: "right" }}>{cell(both[b], "win_rate")}</td>
          <td style={{ textAlign: "right" }}>{cell(both[b], "profit_factor")}</td>
          <td style={{ textAlign: "right" }}>{cell(both[b], "mean_return")}</td>
        </tr>
      ))}
    </>
  );
}

// What demo has bought and holds beside live since its series began, with the mark its purchases are read against. The money
// says it slowly; the count says within a month whether the changes took.
export function SeriesLine({ series }) {
  if (!series) return null;
  if (series.error) return <Unread what="Demo's series" why={series.error} />;
  const { demo, live } = series.books, more = demo.bought - live.bought, due = series.sessions >= series.after;
  const bad = due && series.mark != null && more < series.mark;
  return (
    <div style={{ ...mono, lineHeight: 1.6, marginBottom: 12, color: bad ? "var(--t-amber)" : "var(--t-text-2)" }}>
      <div className="t-meta">SINCE {series.since}, SESSION {series.sessions}</div>
      <div>Bought {demo.bought} against live&apos;s {live.bought}. Holds {demo.holds} against {live.holds}.</div>
      {series.mark != null && <div>{bad ? "▲ " : ""}{more} more than live; the test says at least {series.mark} after {series.after} sessions{due ? "" : `, ${series.after - series.sessions} to go`}.</div>}
    </div>
  );
}

// The changes demo gets on their day, from the list scripts/demo_apply.py writes: what is won, how sure it is and what it can cost.
function NextChanges({ rows, open, setOpen }) {
  if (!rows.length) return null;
  return (
    <table className="t-tbl" style={{ marginTop: 14 }}>
      <thead><tr><th>DEMO GETS</th><th style={{ textAlign: "right" }}>FROM</th><th style={{ textAlign: "right" }}>TO</th><th style={{ textAlign: "right" }}>DAY</th></tr></thead>
      <tbody>
        {rows.map(r => ({ ...r, id: `next ${r.key} ${r.day}` })).map(r => (      // one setting may change on several days: the new companies come on four
          <React.Fragment key={r.id}>
            <tr onClick={() => setOpen(o => o === r.id ? null : r.id)} style={{ cursor: "pointer" }} title="Odds and risk">
              <td style={{ whiteSpace: "normal" }}><button className="t-plain" aria-expanded={open === r.id}>{CONFIG_LABELS[r.key] || r.key}</button>
                {r.waits && <div className="t-meta">fell when it was asked again; waits for your answer, {r.waits}</div>}</td>
              <td style={{ textAlign: "right" }}>{configValue(r.key, r.from)}</td>
              <td style={{ textAlign: "right" }}>{configValue(r.key, r.to)}</td>
              <td style={{ textAlign: "right" }}>{r.waits ? "–" : r.day.slice(5)}</td>
            </tr>
            {open === r.id && <tr><td colSpan={4} style={{ whiteSpace: "normal", lineHeight: 1.5, color: "var(--t-text-2)" }}>
              <div>{r.why}</div><div>Odds: {r.odds}</div><div>Risk: {r.risk}</div></td></tr>}
          </React.Fragment>
        ))}
      </tbody>
    </table>
  );
}

// A book without a score bar asks down an order of its own: how many it asked for each one it bought, and why it last stopped.
export const WALK_ENDED = { filled: "the last place was taken", book_full: "every place was taken", all_asked: "everybody was asked", nothing_learned: "the market's rules or a silent source stopped a whole round",
  notional_too_small: "the money ran out", order_unavailable: "no order could be made" };

function AsksLine({ asks }) {
  if (!asks) return null;
  return (
    <div className="t-meta" style={{ marginTop: 10, whiteSpace: "normal", lineHeight: 1.5 }}>
      {`${asks.days} days: ${asks.asked} names asked, ${asks.bought} bought, ${asks.under_bar} of them under the old bar. Last stop: ${WALK_ENDED[asks.ended] || asks.ended}${asks.cause ? ` (${asks.cause})` : ""}.`}
    </div>
  );
}

// Trades bought once more at or under what the first cost (S23); the read waits for twenty closed.
function AddedLine({ added }) {
  if (!added) return null;
  return (
    <div className="t-meta" style={{ marginTop: 10, whiteSpace: "normal", lineHeight: 1.5 }}>
      {`Bought once more: ${added.open} open, ${added.closed} closed of the 20 it is read on${added.a_trade == null ? "" : `, ${(100 * added.a_trade).toFixed(2)}% a trade`}.`}
    </div>
  );
}

// Live may follow when twenty of demo's trades have closed and behaved as the test said (R223 a): each is sold once more by the test's own
// exits every night (backend/demo_watch.py), and those that came out otherwise are named.
const pct = x => `${x >= 0 ? "+" : ""}${(100 * x).toFixed(1)}%`;

export function ReplaysLine({ replays: r }) {
  if (!r) return null;
  const n = Math.min(r.closed, r.of);
  return (
    <div className="t-meta" style={{ marginTop: 10, whiteSpace: "normal", lineHeight: 1.5 }}>
      <div>{`${r.wrong ? "▲ " : ""}Sold as the test would: ${n - r.apart.length - r.still_held - r.unread.length} of ${n}${r.closed > r.of ? ` last of ${r.closed}` : ""} closed, ${r.apart.length} apart; ${r.may_be_apart} of ${r.of} may be.`
        + `${r.still_held ? ` The test still holds ${r.still_held}.` : ""}${r.unread.length ? ` ${r.unread.length} not read yet.` : ""}`}</div>
      {r.apart.map(t => <div key={t.id}>{`${t.ticker}: ${t.reason} ${pct(t.result)}, the test ${t.test.reason} ${pct(t.test.result)}`}</div>)}
    </div>
  );
}

export function ChallengerCard({ cockpit }) {
  const [open, setOpen] = useState(null);
  const c = cockpit?.challenger;
  if (!c) return null;
  if (c.error) return <Card title="DEMO AGAINST LIVE"><Unread what="The comparison" why={c.error} /></Card>;
  const keys = c.keys.filter(k => CONFIG_LABELS[k.key]);           // the account's own facts are not a contest
  const day = c.since_change?.since?.slice(0, 10);
  return (
    <Card title="DEMO AGAINST LIVE" meta={`${keys.length} KEYS DIFFER`}>
      <SeriesLine series={cockpit.series} />
      <table className="t-tbl">
        <thead><tr><th>BOOK</th>{["CLOSED", "WIN", "PF", "PER TRADE"].map(h => <th key={h} style={{ textAlign: "right" }}>{h}</th>)}</tr></thead>
        <tbody>
          <Compare label={`Since ${c.since_start.since}`} both={c.since_start} />
          {c.since_change && <Compare label={`Since demo changed, ${day}`} both={c.since_change} />}
        </tbody>
      </table>
      <table className="t-tbl" style={{ marginTop: 14 }}>
        <thead><tr><th>KEY</th><th style={{ textAlign: "right" }}>DEMO</th><th style={{ textAlign: "right" }}>LIVE</th></tr></thead>
        <tbody>
          {keys.map(k => (
            <React.Fragment key={k.key}>
              <tr onClick={() => setOpen(o => o === k.key ? null : k.key)} style={{ cursor: "pointer" }} title="Why they differ">
                <td><button className="t-plain" aria-expanded={open === k.key}>{CONFIG_LABELS[k.key]}</button></td>
                <td style={{ textAlign: "right" }}>{configValue(k.key, k.demo)}</td>
                <td style={{ textAlign: "right" }}>{configValue(k.key, k.live)}</td>
              </tr>
              {open === k.key && <tr><td colSpan={3} style={{ whiteSpace: "normal", lineHeight: 1.5, color: "var(--t-text-2)" }}>{k.why}{k.counted && <div>So far: {k.counted}.</div>}</td></tr>}
            </React.Fragment>
          ))}
        </tbody>
      </table>
      <AsksLine asks={c.asks} />
      <AddedLine added={c.added} />
      <ReplaysLine replays={c.replays} />
      <NextChanges rows={c.next || []} open={open} setOpen={setOpen} />
    </Card>
  );
}
