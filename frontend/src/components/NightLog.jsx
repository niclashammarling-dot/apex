import React, { useState } from "react";

const styles = `
.night-log { display: flex; flex-direction: column; gap: 0; }

.night-log-header {
  font-size: 11px;
  font-weight: 600;
  letter-spacing: .08em;
  text-transform: uppercase;
  color: var(--text-3);
  padding: 0 0 10px 0;
}

.night-log-empty {
  color: var(--text-3);
  font-size: 13px;
  padding: 24px 0;
  text-align: center;
}

.audit-entry {
  border: 1px solid var(--border);
  border-radius: 8px;
  margin-bottom: 8px;
  overflow: hidden;
}

.audit-entry-header {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 14px;
  cursor: pointer;
  background: var(--t-bg-2);
  user-select: none;
}
.audit-entry-header:hover { background: var(--t-bg-3); }

.audit-date {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-1);
  min-width: 90px;
}

.audit-badge {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 10px;
  white-space: nowrap;
}
.audit-badge.critical { background: color-mix(in oklab, var(--t-red) 15%, transparent); color: var(--t-red); }
.audit-badge.warning  { background: color-mix(in oklab, var(--t-amber) 15%, transparent); color: var(--t-amber); }
.audit-badge.clean    { background: color-mix(in oklab, var(--t-accent) 15%, transparent); color: var(--t-accent); }
.audit-badge.info     { background: color-mix(in oklab, var(--t-blue) 15%, transparent); color: var(--t-blue); }

.audit-summary {
  font-size: 12px;
  color: var(--text-3);
  flex: 1;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.audit-chevron {
  font-size: 10px;
  color: var(--text-3);
  transition: transform .15s;
}
.audit-chevron.open { transform: rotate(90deg); }

.audit-body {
  padding: 14px 16px;
  border-top: 1px solid var(--border);
  background: var(--t-bg);
}

.audit-markdown {
  font-family: var(--mono);
  font-size: 12px;
  line-height: 1.65;
  color: var(--text-2);
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 480px;
  overflow-y: auto;
}

/* Minimal markdown colouring */
.audit-markdown .md-h1  { color: var(--text-1); font-size: 14px; font-weight: 700; }
.audit-markdown .md-h2  { color: var(--text-1); font-size: 13px; font-weight: 600; margin-top: 8px; }
.audit-markdown .md-h3  { color: var(--t-blue); font-size: 12px; font-weight: 600; }
.audit-markdown .md-critical { color: var(--t-red); font-weight: 600; }
.audit-markdown .md-warning  { color: var(--t-amber); font-weight: 600; }
.audit-markdown .md-clean    { color: var(--t-accent); }
`;

function parseCounts(summary) {
  if (!summary) return { crit: 0, warn: 0, info: 0, known: false };
  const crit = summary.match(/(\d+)\s+critical/i);
  const warn = summary.match(/(\d+)\s+warn/i);
  const info = summary.match(/(\d+)\s+info/i);
  const known = !!(crit || warn || info);
  return {
    crit: crit ? parseInt(crit[1]) : 0,
    warn: warn ? parseInt(warn[1]) : 0,
    info: info ? parseInt(info[1]) : 0,
    known,
  };
}

function AuditEntry({ report }) {
  const [open, setOpen] = useState(false);
  const { crit, warn, info, known } = parseCounts(report.summary);
  const isClean = known && crit === 0 && warn === 0;

  return (
    <div className="audit-entry">
      <div className="audit-entry-header" onClick={() => setOpen(o => !o)}>
        <span className="audit-date">{report.date}</span>
        {!known ? (
          <span className="audit-badge info">—</span>
        ) : isClean ? (
          <span className="audit-badge clean">Clean</span>
        ) : (
          <>
            {crit > 0 && <span className="audit-badge critical">{crit} critical</span>}
            {warn > 0 && <span className="audit-badge warning">{warn} warnings</span>}
            {info > 0 && <span className="audit-badge info">{info} info</span>}
          </>
        )}
        <span className="audit-summary">{report.summary || ""}</span>
        <span className={`audit-chevron ${open ? "open" : ""}`}>▶</span>
      </div>
      {open && (
        <div className="audit-body">
          <pre className="audit-markdown">{report.content}</pre>
        </div>
      )}
    </div>
  );
}

export default function NightLog({ reports }) {
  return (
    <>
      <style>{styles}</style>
      <div className="night-log">
        <div className="night-log-header">Night Log</div>
        {(!reports || reports.length === 0)
          ? <div className="night-log-empty">No audit reports yet — first run tonight at 2am.</div>
          : reports.map(r => <AuditEntry key={r.date} report={r} />)
        }
      </div>
    </>
  );
}
