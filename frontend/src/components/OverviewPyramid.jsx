import { useEffect, useState } from "react";
import { stockholm } from "../stockholm.js";

// APEX pyramid, derived (Niclas 2026-10-21: "underhållas automatiskt utifrån det arbete vi gör …
// en visuell representation av maskineriet i apex … siffrorna ska komma ur vårt arbete med att
// kartlägga hur vi får svar på alla våra frågor").
// Everything shown comes from /api/ops/pyramid: audit/QUESTIONS.md maps each question to the register
// rows that answer it, and audit/question_map.py reads each row's state from its register. The only
// thing written here is the order and the short name of the layers.

const LAYERS = [
  ["Q-VER", "VERIFICATION"],
  ["Q-EXE", "EXECUTION & RISK"],
  ["Q-PAR", "ENGINE ↔ LIVE"],
  ["Q-SIG", "SIGNALS & LOCKS"],
  ["Q-OPS", "OPERATIONS: INPUTS, ORDERS, STOPS, RECORDS, SCHEDULE"],
];
const GROUPS = ["G1", "G2", "G3", "G4", "G5", "G6", "G7"];

const STATE_COLOR = { answered: "var(--t-accent)", partial: "var(--t-text-2)", open: "var(--t-text-3)" };

function Chip({ text, state }) {
  return (
    <span style={{ fontFamily: "var(--mono)", fontSize: 10, letterSpacing: "0.06em", padding: "1px 6px",
      border: "1px solid var(--t-border)", color: STATE_COLOR[state] || "var(--t-text-3)", whiteSpace: "nowrap" }}>
      {String(text).toUpperCase()}
    </span>
  );
}

// {"S:open": 13, "S:discarded": 1, "GAP:yes": 6} -> "S open 13 · discarded 1 | GAP yes 6"
function countsLine(counts) {
  const by = {};
  Object.entries(counts || {}).forEach(([k, n]) => {
    const [kind, st] = k.split(/:(.*)/s);
    (by[kind] = by[kind] || []).push(`${st} ${n}`);
  });
  return Object.entries(by).map(([kind, xs]) => `${kind} ${xs.join(" · ")}`).join("  |  ");
}

// A number by its own name, a book's value by its book: "PARAM PRUNE_MAX_AGE_H", "live stop_loss_pct".
export function refName(ref) {
  return ref.replace(/^PARAM:data\/(live|demo)_config\.json:/, "$1 ").replace(/^PARAM:.*::/, "PARAM ");
}

// How far a question has come: "137 of 141 rows answered".
export const come = (q) => (q.rows_total ? `${q.rows_answered} of ${q.rows_total} rows answered` : "");

// A go group's state is what the rows under it say. Its go-live limit is another thing, and is said beside it, never in its place.
export function limit(q) {
  if (q.scored) return "limit set";
  const missing = /^not set \((.+)\)/.exec(q.threshold || "");
  return (q.threshold || "").startsWith("partly set") ? "limit partly set" : `limit not set yet${missing ? `: ${missing[1]}` : ""}`;
}

// The findings that have stood longer than they may (a critical one day, a warning three).
const late = (light) => light.layer.standing.filter((s) => s.days > s.may).map((s) => `CHECK ${s.check}, day ${s.days} of ${s.may}`);

// The lowest question is a yes or a no, and "answered" says neither (Niclas 2026-12-29: "Är svaret ja eller nej?"). Yes: no finding in the
// layer has stood longer than it may (R256 d, 2026-12-30; before that one warning tonight was a no, and small faults will always be there).
// How the sessions have run is told beside it, counted by their cycles: a missed one is itself a finding. The count starts at the first
// session the launcher ran; today's is left out until it has closed. Null when either source could not be read.
export function machinery(light, window) {
  if (!light?.layer || !window?.sessions) return null;
  const days = [...window.sessions].sort((a, b) => a.date.localeCompare(b.date));
  const first = days.findIndex((s) => s.launcher !== "not_started");
  const past = first < 0 ? [] : days.slice(first).filter((s) => s.launcher !== "running");
  if (!past.length) return null;
  const whole = (s) => s.launcher === "closed" && s.cycles >= s.expected && s.live_cycles >= s.live_expected;
  const broken = past.filter((s) => !whole(s)).map((s) => s.date);
  const row = past.length - 1 - past.findLastIndex((s) => !whole(s));
  const n = light.layer.standing.length;
  return {
    yes: light.layer.green,
    why: [late(light).length ? `past its time: ${late(light).join("; ")}` : n ? `${n} finding${n > 1 ? "s" : ""} in tonight's checks, none past its time` : "tonight's checks found nothing",
      `every cycle run ${row} sessions in a row`,
      `${past.length - broken.length} of ${past.length} since ${past[0].date}${broken.length ? `, not ${broken.join(", ")}` : ""}`].join(" · "),
  };
}

// G5 in words (R256 d): what the lowest layer's light says, and from which day it can be green.
export function lightLine(light) {
  if (!light?.layer) return "not read: the next audit run writes it";
  const s = light.stops;
  return [late(light).length ? `past its time: ${late(light).join("; ")}` : "nothing stands longer than it may",
    s.green ? `every position has had its stop loss for ${s.of} sessions` : `every position with its stop loss ${s.read} of ${s.of} sessions, last without ${s.last} (${s.what}): green from ${s.from} at the earliest`].join(" · ");
}

const BREAKS = [["open", "OPEN"], ["waits", "WAITS"], ["set aside", "SET ASIDE"]];

// The missing rows by their state, one plain sentence each. The register holds the rest (audit/QUESTIONS.md § Missing rows).
export function Breaks({ rows }) {
  const of = (state) => rows.filter((b) => (b.state || "open") === state);
  return BREAKS.filter(([state]) => of(state).length).map(([state, title]) => (
    <div key={state}>
      <div className="t-meta" style={{ color: "var(--t-text-3)", letterSpacing: "0.08em" }}>{title} · {of(state).length}</div>
      {of(state).map((b) => (
        <div key={b.id} className="t-meta" style={{ marginTop: 4, color: state === "set aside" ? "var(--t-text-3)" : "var(--t-text-1)" }}>
          <span style={{ color: "var(--t-text-3)", marginRight: 6 }}>{b.id}</span>{b.what}
          {b.until && <div style={{ color: "var(--t-text-3)" }}>until: {b.until}</div>}
        </div>
      ))}
    </div>
  ));
}

// A count, with the names behind a press: fifty-eight names in a row hid what stood above them (2026-12-29).
function Named({ text, names }) {
  return (
    <details className="t-meta" style={{ color: "var(--t-text-3)" }}>
      <summary style={{ cursor: "pointer" }}>{text}</summary>
      {names.map((n) => <div key={n} style={{ overflowWrap: "anywhere" }}>{n}</div>)}
    </details>
  );
}

function Row({ label, children }) {
  return (
    <div style={{ display: "grid", gridTemplateColumns: "110px 1fr", gap: 12, padding: "5px 0", borderTop: "1px solid var(--t-border)" }}>
      <div className="t-meta" style={{ color: "var(--t-text-3)" }}>{label}</div>
      <div className="t-meta" style={{ color: "var(--t-text-1)", lineHeight: 1.5 }}>{children}</div>
    </div>
  );
}

function Rows({ q }) {
  if (!q.rows.length) return null;
  return (
    <Row label="ROWS">
      <div style={{ display: "flex", flexWrap: "wrap", gap: "4px 10px" }}>
        {q.rows.map((r) => (
          <span key={r.ref} style={{ color: r.answered ? "var(--t-accent)" : "var(--t-text-2)" }}>
            {refName(r.ref)} <span style={{ color: "var(--t-text-3)" }}>{r.state}</span>
          </span>
        ))}
      </div>
    </Row>
  );
}

// Test cards that answer this question (2026-10-31, ruling A of 2026-10-24): read from each card's frontmatter
// (answers, delivers, verdict, next) by audit/question_map.card_index, newest first. Nothing typed here.
function Cards({ q }) {
  if (!q.cards || !q.cards.length) return <Row label="CARDS">none answer this question yet</Row>;
  return (
    <Row label={q.card_break ? "CARDS · BREAK" : "CARDS"}>
      {q.cards.map((c) => (
        <div key={c.slug} style={{ marginBottom: 4 }}>
          <Chip text={c.verdict} state={c.verdict === "supported" ? "answered" : c.verdict === "unanswered" || c.verdict === "pending" ? "open" : "partial"} />
          <span style={{ marginLeft: 6, color: "var(--t-text-2)" }}>{c.slug}</span>
          <div style={{ color: "var(--t-text-1)" }}>delivers: {c.delivers}</div>
          {c.next && <div style={{ color: "var(--t-text-3)" }}>next: {c.next}</div>}
        </div>
      ))}
    </Row>
  );
}

// What the layers' counts leave out or could not read (2026-12-25): the constants of finished tests, a register word the map does not
// know, and the record of which checks have fired outside their tests.
export function notes(data) {
  const out = [];
  if (data.finished_tests) out.push(`${data.finished_tests} numbers of finished tests stand in no layer: they say how a test was made, and its note holds them`);
  const words = Object.entries(data.unknown_words || {});
  if (words.length) out.push(`status words the map does not know, read as open: ${words.map(([row, w]) => `${row} "${w}"`).join(", ")}`);
  if (data.fired_unread) out.push("which checks have fired outside their tests is not written yet: the next audit run writes it");
  return out;
}

function Notes({ data }) {
  return notes(data).map((t) => <div key={t} className="t-meta" style={{ color: "var(--t-text-3)" }}>{t}</div>);
}

function Band({ i, n, open, onToggle, title, q, answer, children }) {
  // Width grows toward the base: top 40 %, base 100 %.
  const w = 40 + (60 * i) / (n - 1);
  const inset = (100 - w) / 2;
  return (
    <>
      <div onClick={onToggle} title={open ? "close" : "open"} style={{ position: "relative", height: 84, marginBottom: 6, cursor: "pointer" }}>
        <div style={{
          position: "absolute", inset: 0,
          clipPath: `polygon(${inset + 3}% 0, ${100 - inset - 3}% 0, ${100 - inset}% 100%, ${inset}% 100%)`,
          background: `color-mix(in oklab, var(--t-accent) ${i === 0 ? 22 : 6 + i * 3}%, var(--t-bg-2))`,
          border: "1px solid var(--t-border)",
        }} />
        <div style={{ position: "absolute", top: 0, bottom: 0, left: `${inset + 5}%`, right: `${inset + 5}%`,
          display: "flex", alignItems: "center", gap: 10, minWidth: 0 }}>
          <div style={{ minWidth: 0, flex: 1 }}>
            <div style={{ fontFamily: "var(--mono)", fontSize: 12, color: "var(--t-text-1)", letterSpacing: "0.08em" }}>
              <span style={{ color: "var(--t-accent)", marginRight: 6 }}>{open ? "▾" : "▸"}</span>{title}
            </div>
            <div className="t-meta" style={{ marginTop: 2, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>{q.question}</div>
            <div className="t-meta" style={{ marginTop: 2, color: "var(--t-text-3)", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
              {answer ? answer.why : countsLine(q.counts)}
            </div>
          </div>
          <Chip text={answer ? (answer.yes ? "yes" : "no") : q.state} state={answer ? (answer.yes ? "answered" : "open") : q.state} />
        </div>
      </div>
      {open && (
        <div style={{ margin: "0 2% 10px", padding: "8px 14px", border: "1px solid var(--t-accent)", background: "var(--t-bg-2)" }}>
          {children}
        </div>
      )}
    </>
  );
}

export default function OverviewPyramid() {
  // ?layer=<id> opens one layer on load (deep link), e.g. ?layer=Q-SIG or ?layer=O3.
  const [open, setOpen] = useState(() => new URLSearchParams(window.location.search).get("layer"));
  const [data, setData] = useState(null);
  const [err, setErr] = useState(null);
  const [sessions, setSessions] = useState(null);
  useEffect(() => {
    fetch("/api/ops/pyramid")
      .then(async (r) => (r.ok ? r.json() : Promise.reject((await r.json().catch(() => ({}))).detail || `HTTP ${r.status}`)))
      .then(setData).catch((e) => setErr(String(e)));
    fetch("/api/ops/window?days=90").then((r) => (r.ok ? r.json() : null)).then(setSessions).catch(() => setSessions(null));
  }, []);
  const toggle = (k) => setOpen(open === k ? null : k);

  if (err || !data) {
    return (
      <div className="t-card"><div className="t-card-head"><div className="t-card-title">APEX PYRAMID</div></div>
        <div className="t-card-body t-meta">{err ? `not derived: ${err}` : "deriving…"}</div></div>
    );
  }
  const Q = data.questions;
  const n = LAYERS.length + 1;
  const runs = machinery(data.light, sessions);
  const openQs = LAYERS.map(([id, name]) => [name, Q[id]]).filter(([, q]) => q && q.state !== "answered");
  return (
    <div className="t-grid" style={{ gridTemplateColumns: "1fr 300px" }}>
      <div className="t-col-main">
        <div className="t-card">
          <div className="t-card-head">
            <div className="t-card-title">APEX PYRAMID</div>
            <div className="t-meta">DERIVED FROM audit/QUESTIONS.md · CHECKS RUN {stockholm(data.as_of.checks_run)}</div>
          </div>
          <div className="t-card-body">
            <Band i={0} n={n} open={open === "O3"} onToggle={() => toggle("O3")} title="GO LIVE · O3" q={Q.O3}>
              <div className="t-meta" style={{ color: "var(--t-text-3)", padding: "4px 0" }}>A group shows what the rows under it say. The limits on risk wait for a shown edge; operations' is the light of the lowest layer.</div>
              {GROUPS.filter((g) => Q[g]).map((g) => (
                <Row key={g} label={g}>
                  <Chip text={g !== "G5" ? Q[g].state : Q[g].state === "answered" ? "green" : "not green"} state={Q[g].state} />
                  <span style={{ marginLeft: 6 }}>{Q[g].question}</span>
                  <div style={{ color: "var(--t-text-3)" }}>{[g === "G5" ? lightLine(data.light) : come(Q[g]), limit(Q[g])].filter(Boolean).join(" · ")}</div>
                </Row>
              ))}
            </Band>
            {LAYERS.map(([id, name], k) => Q[id] && (
              <Band key={id} i={k + 1} n={n} open={open === id} onToggle={() => toggle(id)} title={name} q={Q[id]} answer={id === "Q-OPS" ? runs : null}>
                <Row label="ANSWERS UP">{Q[id].answers.join(", ")}</Row>
                {Q[id].children.length > 0 && <Row label="VIA">{Q[id].children.join(", ")}</Row>}
                {id === "Q-OPS" && <Row label="RUNS">{runs ? `${runs.yes ? "yes" : "no"}: ${runs.why}` : "not read: the sessions' record or the light could not be fetched"}</Row>}
                <Rows q={Q[id]} />
                <Cards q={Q[id]} />
              </Band>
            ))}
            <div className="t-meta" style={{ textAlign: "center", marginTop: 8 }}>
              a layer whose question is open blocks everything above it · every number is a count of register rows
            </div>
          </div>
        </div>
      </div>
      <div className="t-col-side">
        <div className="t-card">
          <div className="t-card-head">
            <div className="t-card-title">WHERE THE CHAIN BREAKS</div>
            <div className="t-meta">{data.breaks.length} QUESTIONS WITHOUT AN ANSWER</div>
          </div>
          <div className="t-card-body" style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            <Breaks rows={data.breaks} />
            <div className="t-meta" style={{ color: "var(--t-text-3)", marginTop: 6 }}>
              Open layers: {openQs.map(([name, q]) => `${name} (${q.state})`).join(", ") || "none"}
            </div>
            <div className="t-meta" style={{ color: "var(--t-text-3)" }}>
              Layers whose cards are all unanswered: {LAYERS.filter(([id]) => Q[id] && Q[id].card_break).map(([, name]) => name).join(", ") || "none"}
            </div>
            <Notes data={data} />
            {data.cards_unread && <div className="t-meta" style={{ color: "var(--t-sev-medium, var(--t-text-1))" }}>cards unread: {data.cards_unread}</div>}
            {data.cards_invalid && data.cards_invalid.length > 0 && (
              <Named text={`${data.cards_invalid.length} test notes without a verdict the page can read`} names={data.cards_invalid.map((c) => c.slug)} />)}
            {data.cards_unfielded && data.cards_unfielded.length > 0 && (
              <Named text={`${data.cards_unfielded.length} without the question they answer`} names={data.cards_unfielded} />)}
          </div>
        </div>
      </div>
    </div>
  );
}
