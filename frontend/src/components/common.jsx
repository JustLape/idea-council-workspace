import { useState } from 'react';
import { VERIFY_LABEL } from '../util';

export function Badge({ kind, children, title }) {
  return (
    <span className={`badge badge-${kind}`} title={title}>
      {children}
    </span>
  );
}

/** A chairman's verdict (session.idea_verdict or session.plan_verdict) with the version it is about. */
export function VerdictBlock({ title, v }) {
  if (!v) return null;
  return (
    <div className="verdict-block">
      <h4>{title}</h4>
      <div className={`verdict verdict-${v.verdict}`}>
        {v.verdict.toUpperCase()} <small>confidence {v.confidence.toFixed(2)} · round {v.round}</small>
      </div>
      <p>{v.rationale}</p>
      {v.basis && <p className="warn">The points it names, checked by the app against the council&apos;s rulings. {v.basis}</p>}
    </div>
  );
}

export function Tabs({ tabs, initial = 0, small = false }) {
  const [active, setActive] = useState(initial);
  const safe = Math.min(active, tabs.length - 1);
  if (!tabs.length) return null;
  return (
    <div className={small ? 'tabs tabs-small' : 'tabs'}>
      <div className="tab-bar" role="tablist">
        {tabs.map((t, i) => (
          <button
            key={t.key || t.label}
            role="tab"
            aria-selected={i === safe}
            className={`tab ${i === safe ? 'active' : ''} ${t.alert ? 'tab-alert' : ''}`}
            onClick={() => setActive(i)}
          >
            {t.label}
          </button>
        ))}
      </div>
      <div className="tab-panel">{tabs[safe].render()}</div>
    </div>
  );
}

export function PointCard({ point, seatName, showSeat = true }) {
  const [open, setOpen] = useState(false);
  if (!point) return null;
  const p = point;
  return (
    <div className={`point sev-${p.severity} ${p.novelty === 'duplicate' ? 'point-dup' : ''}`}>
      <div className="point-head" onClick={() => setOpen(!open)}>
        <span className="point-id">{p.id}</span>
        <Badge
          kind={`sev-${p.severity}`}
          title={p.claimed_severity ? `the critic said ${p.claimed_severity}; the independent grade is lower and counts` : undefined}
        >
          {p.severity}{p.claimed_severity && ` (critic: ${p.claimed_severity})`}
        </Badge>
        <Badge kind="type">{p.type}</Badge>
        {p.status !== 'open' && (
          <Badge
            kind={`status-${p.status}`}
            title={p.status === 'suggestion' ? 'Not a flaw: the plan works without it' : undefined}
          >
            {p.status}
          </Badge>
        )}
        <Badge kind={`ver-${p.verification}`} title="How the claim is backed">
          {VERIFY_LABEL[p.verification] || p.verification}
        </Badge>
        {p.novelty === 'duplicate' && <Badge kind="dup">duplicate of {p.duplicate_of}</Badge>}
        {p.novelty === 'new' && p.status === 'open' && ['high', 'fatal'].includes(p.severity) && (
          <Badge kind="status-unresolved" title="The evidence pass gave no ruling on this point; it may be right">not checked</Badge>
        )}
        {p.needs_real_world_data && <Badge kind="realworld">needs real-world data</Badge>}
        <span className="point-claim">{p.claim}</span>
        <span className="point-toggle">{open ? '−' : '+'}</span>
      </div>
      {open && (
        <div className="point-body">
          {p.reasoning && <p><b>Reasoning:</b> {p.reasoning}</p>}
          <p>
            <b>Evidence ({p.evidence_type}):</b> {p.evidence || <i>none given</i>}
            {p.verification === 'unverified' && <span className="unverified-tag"> unverified</span>}
          </p>
          {p.sources?.length > 0 && (
            <ul className="sources">
              {p.sources.map((s, i) => (
                <li key={i}>
                  <a href={s.url} target="_blank" rel="noreferrer noopener">{s.title || s.url}</a>
                  {s.quote && <q>{s.quote}</q>}
                  {!s.verified && <span className="unverified-tag"> unverified</span>}
                </li>
              ))}
            </ul>
          )}
          {p.cheapest_test && <p><b>Cheapest test:</b> {p.cheapest_test}</p>}
          {p.challenge && <p><b>Strongest counter-case:</b> {p.challenge}</p>}
          {p.judgment && <p><b>Researcher:</b> {p.judgment}</p>}
          {p.what_would_settle_it && <p><b>Would settle it:</b> {p.what_would_settle_it}</p>}
          <p className="meta">
            confidence {Number(p.confidence).toFixed(2)}
            {p.peer_score != null && ` · peer score ${p.peer_score.toFixed(2)} (${p.rank_votes} votes)`}
            {p.weak_evidence_votes > 0 && ` · ${p.weak_evidence_votes}× flagged weak evidence`}
            {p.targets?.length > 0 && ` · targets ${p.targets.join(', ')}`}
            {showSeat && seatName && ` · from ${seatName}${p.origin === 'review' ? ' (peer review)' : ''}`}
            {p.novelty_reason && ` · novelty: ${p.novelty_reason}`}
          </p>
        </div>
      )}
    </div>
  );
}
