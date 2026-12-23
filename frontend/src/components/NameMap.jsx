import React, { useEffect, useState } from "react";
import HoverTooltip, { TipRow, TipHeader } from "./HoverTooltip";
import { COMPANY_NAMES } from "../companyNames.js";

// Every name a book may buy, one small field each (Niclas 2026-12-23: "Då får vi ägna en liten stund på hur allt presenteras på
// dashboard igen. Det nästan dubblar våra namn, och fler kommer det bli"). The fields stand in the order the book asks in, sector by
// sector, so what is next stands first; what happened to a name today is written on it by form, not by colour alone.

const POLL_MS = 60_000;
const NEXT = 10;                                                   // names listed as next in turn
const mono = { fontFamily: "var(--mono)", fontSize: 12 };
const signed = v => (v >= 0 ? "+" : "−") + Math.abs(v).toFixed(2) + "%";
export const company = n => n.c ?? COMPANY_NAMES[n.t] ?? "";

export function useNames(book) {
  const [data, setData] = useState(null);
  useEffect(() => {
    let on = true;
    setData(null);
    const load = () => fetch(`/api/ops/names?book=${book}`)
      .then(r => r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`)))
      .then(d => on && setData(d))
      .catch(e => on && setData({ error: String(e.message ?? e) }));
    load();
    const iv = setInterval(load, POLL_MS);
    return () => { on = false; clearInterval(iv); };
  }, [book]);
  return data;
}

// How near its turn a name stands, in five steps from the list's own length: the first tenth, quarter, half, and the rest.
export function step(n, d) {
  if (d.by === "bar") return n.score == null ? 4 : n.score >= n.bar ? 0 : n.score >= n.bar - 0.05 ? 1 : n.score >= n.bar - 0.15 ? 3 : 4;
  if (n.rank == null) return 4;
  const share = n.rank / d.names;
  return share <= 0.1 ? 0 : share <= 0.25 ? 1 : share <= 0.5 ? 2 : share <= 0.75 ? 3 : 4;
}

export function outcome(n) {
  if (n.state === "held") return "held";
  if (n.state === "bought") return "bought today";
  if (n.state === "stopped") return `asked today, not bought: ${n.why}`;
  if (n.state === "resting") return `rests, not asked for now: ${n.why}`;
  return "waiting";
}

const two = v => v == null ? "none" : v.toFixed(2);

export function where(n, d) {
  if (d.by === "bar") return `score ${two(n.score)}, its sector's bar ${two(n.bar)}`;
  return n.rank == null ? "no place yet: less than a year of prices" : `number ${n.rank} of ${d.names} in the order`;
}

function Name({ n, d, sector, dim, onPick }) {
  const [tip, setTip] = useState(null);
  return (
    <button className="t-name" data-step={step(n, d)} data-state={n.state} data-dim={dim || undefined} onClick={() => onPick(n, sector)}
            aria-label={`${n.t}, ${where(n, d)}, ${outcome(n)}`}
            onMouseMove={e => setTip({ x: e.clientX, y: e.clientY })} onMouseLeave={() => setTip(null)}>
      <HoverTooltip pos={tip}>
        <TipHeader>{n.t}{company(n) && ` — ${company(n)}`}</TipHeader>
        <TipRow label={d.by === "bar" ? "Score and bar" : "Place"} value={d.by === "bar" ? `${two(n.score)} / ${two(n.bar)}` : n.rank ?? "none yet"} />
        {d.by !== "bar" && <TipRow label="Score" value={two(n.score)} />}
        <TipRow label="Price" value={n.price == null ? "—" : `$${n.price.toFixed(2)}`} />
        <TipRow label="Today" value={n.chg == null ? "—" : signed(n.chg)} color={n.chg >= 0 ? "var(--t-pos)" : "var(--t-neg)"} />
        <div style={{ marginTop: 6, maxWidth: 300 }}>{outcome(n)}</div>
      </HoverTooltip>
      {n.t}
    </button>
  );
}

export function NameMap({ d, meta, tiles }) {
  const [asked, setAsked] = useState("");
  const [pick, setPick] = useState(null);
  const [open, setOpen] = useState(null);
  const want = asked.trim().toUpperCase();
  const hit = n => !want || n.t.startsWith(want) || company(n).toUpperCase().includes(want);
  const all = d.sectors.flatMap(s => s.names.map(n => ({ n, s: s.sector })));
  const hits = want ? all.filter(x => hit(x.n)) : [];
  const shown = pick ?? (hits.length === 1 ? hits[0] : null);
  const head = d.by === "bar"
    ? `${all.filter(x => x.n.score != null && x.n.score >= x.n.bar).length} of ${d.names} names have a score over their sector's bar.`
    : `${d.held + d.bought} held, ${d.asked} asked today, ${d.bought} bought.`;
  const rests = all.some(x => x.n.state === "resting");
  return (
    <div className="t-card">
      <div className="t-card-head">
        <div className="t-card-title">NAMES · {d.names}</div>
        <input className="t-find" value={asked} placeholder="FIND A NAME" aria-label="Find a name"
               onChange={e => { setAsked(e.target.value); setPick(null); }} />
      </div>
      <div className="t-card-body">
        <div style={{ fontSize: 15, lineHeight: 1.45 }}>{head}</div>
        {d.next?.length > 0 && <div className="t-meta" style={{ margin: "4px 0 0" }}>Next in turn: {d.next.slice(0, NEXT).join(", ")}</div>}
        {d.cause && <div className="t-meta" style={{ margin: "4px 0 0", color: "var(--t-amber)" }}>The order could not be read: {d.cause}</div>}
        <div className="t-name-key">
          <span><i className="t-name" data-step="0">AA</i><i className="t-name" data-step="2">AA</i><i className="t-name" data-step="4">AA</i> {d.by === "bar" ? "over its bar to far under" : "waiting, first in turn to last"}</span>
          <span><i className="t-name" data-step="4" data-state="held">AA</i> held</span>
          <span><i className="t-name" data-step="4" data-state="bought">AA</i> bought today</span>
          <span><i className="t-name" data-step="4" data-state="stopped">AA</i> asked today, not bought</span>
          {rests && <span><i className="t-name" data-step="4" data-state="resting">AA</i> rests: sold or stopped lately</span>}
        </div>
        {(shown || want) && (
          <div className="t-name-line" role="status">
            {shown ? <><strong>{shown.n.t}</strong> {company(shown.n)} · {meta(shown.s).displayName} · {where(shown.n, d)}{shown.n.price != null && ` · $${shown.n.price.toFixed(2)}, ${signed(shown.n.chg ?? 0)} today`} · {outcome(shown.n)}</>
              : hits.length ? `${hits.length} names match` : `No name on the list matches "${asked.trim()}"`}
          </div>
        )}
        <div className="t-sectors t-sectors-names">
          {d.sectors.map(s => {
            const m = meta(s.sector), has = k => s.names.filter(n => n.state === k).length, own = has("held") + has("bought");
            return (
              <div key={s.sector}>
                <button className="t-sec-line" onClick={() => setOpen(o => o === s.sector ? null : s.sector)} aria-expanded={open === s.sector}>
                  <span className="t-sec-code">{m.code}</span><span className="t-sec-name">{m.displayName}</span>
                  <span className="t-meta" style={{ marginLeft: "auto" }}>{[own && `${own} held`, has("stopped") && `${has("stopped")} asked`, `${s.names.length} names`].filter(Boolean).join(" · ")}</span>
                </button>
                {open === s.sector && tiles ? tiles(s.sector, s.names)
                  : <div className="t-names">{s.names.map(n => <Name key={n.t} n={n} d={d} sector={s.sector} dim={!hit(n)} onPick={(x, y) => setPick(p => p?.n.t === x.t ? null : { n: x, s: y })} />)}</div>}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}

export default function Names({ book, meta, tiles, fallback }) {
  const d = useNames(book);
  if (!d) return null;
  if (d.error) return <>{<div className="t-meta" style={{ ...mono, color: "var(--t-amber)", padding: "0 2px" }}>The list of names could not be read: {d.error}</div>}{fallback}</>;
  return <NameMap d={d} meta={meta} tiles={tiles} />;
}
