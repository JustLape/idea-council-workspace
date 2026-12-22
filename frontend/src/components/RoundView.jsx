import { Badge, PointCard, Tabs } from './common';
import { rulingLabel, shortModel, sortPoints } from '../util';

function CallStatus({ res }) {
  if (!res) return null;
  if (res.status === 'failed') return <Badge kind="failed" title={res.error}>failed: {res.error}</Badge>;
  return (
    <span className="small muted">
      {shortModel(res.answered_model || res.requested_model)}
      {res.substituted && (
        <Badge kind="subst" title={`requested ${res.requested_model}`}> backup used (asked {shortModel(res.requested_model)})</Badge>
      )}
      {res.attempts > 1 && ` · ${res.attempts} attempts`}
    </span>
  );
}

function SeatsTab({ rnd, session, names }) {
  const seatIds = Object.keys(rnd.critiques);
  return (
    <Tabs
      small
      tabs={seatIds.map((sid) => {
        const res = rnd.critiques[sid];
        return {
          key: sid,
          label: `${names[sid] || sid}${res.status === 'failed' ? ' ✗' : res.substituted ? ' ⇄' : ''}`,
          alert: res.status === 'failed',
          render: () => (
            <div>
              <div className="seat-head">
                <b>{names[sid] || sid}</b> <CallStatus res={res} />
              </div>
              {res.point_ids.length === 0 && <p className="muted">No points.</p>}
              {sortPoints(res.point_ids.map((id) => session.points[id])).map((p) => (
                <PointCard key={p.id} point={p} showSeat={false} />
              ))}
            </div>
          ),
        };
      })}
    />
  );
}

function ReviewTab({ rnd, session, names }) {
  const ids = rnd.candidate_ids.filter((id) => session.points[id]?.origin === 'critique');
  const ranked = sortPoints(ids.map((id) => session.points[id])).sort(
    (a, b) => (b.peer_score ?? -1) - (a.peer_score ?? -1),
  );
  const labelOf = Object.fromEntries(Object.entries(rnd.labels || {}).map(([l, id]) => [id, l]));
  if (!Object.keys(rnd.reviews || {}).length) return <p className="muted">{rnd.notes.find((n) => n.startsWith('Peer review')) || 'No peer review yet.'}</p>;
  return (
    <div>
      <p className="small muted">
        Reviewers saw only anonymous labels (shuffled per reviewer). Score = average rank position, 1 = ranked first by
        everyone. Ranked by specificity × severity × checkability.
      </p>
      <table className="grid">
        <thead>
          <tr><th>Point</th><th>Label</th><th>Claim</th><th>Peer score</th><th>Votes</th><th>Duplicate votes</th><th>Weak evidence</th></tr>
        </thead>
        <tbody>
          {ranked.map((p) => (
            <tr key={p.id}>
              <td>{p.id}</td>
              <td className="muted">{labelOf[p.id]}</td>
              <td>{p.claim}</td>
              <td>{p.peer_score != null ? p.peer_score.toFixed(2) : '–'}</td>
              <td>{p.rank_votes}</td>
              <td>{p.duplicate_votes || ''}</td>
              <td>{p.weak_evidence_votes || ''}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <h5>Reviewers</h5>
      <ul className="small">
        {Object.entries(rnd.reviews).map(([sid, r]) => (
          <li key={sid}>
            <b>{names[sid] || sid}</b> <CallStatus res={r} />
            {r.status === 'ok' && ` · ranked ${r.ranking.length} · ${r.duplicates.length} duplicate marks · ${r.point_ids.length} new point(s)`}
          </li>
        ))}
      </ul>
    </div>
  );
}

function NoveltyTab({ rnd, session }) {
  return (
    <div>
      <p className="small">
        {rnd.new_point_ids.length} of {rnd.candidate_ids.length} candidate points were materially new;{' '}
        <b>{rnd.new_medium_plus}</b> new point(s) of severity ≥ {rnd.min_severity || 'medium'}.
      </p>
      <table className="grid">
        <thead><tr><th>Point</th><th>Verdict</th><th>Method</th><th>Severity grade</th><th>Claim</th><th>Why</th></tr></thead>
        <tbody>
          {rnd.novelty.map((d) => (
            <tr key={d.point_id} className={d.verdict === 'duplicate' ? 'row-muted' : ''}>
              <td>{d.point_id}</td>
              <td>{d.verdict === 'new' ? <Badge kind="new">new</Badge> : <Badge kind="dup">dup of {d.duplicate_of}</Badge>}</td>
              <td className="small">{d.method}{d.similarity != null && ` (${d.similarity})`}</td>
              <td className="small" title={d.severity_reason}>{d.severity || '–'}</td>
              <td>{session.points[d.point_id]?.claim}</td>
              <td className="small muted">{d.reason}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** What the second model said the reason of a flaw stands on. Only a plan or a rule can confirm it. */
const STANDS_ON = {
  plan: "rests on the plan's own words or numbers",
  rule: 'rests on a law, a licence or documentation',
  left_out: 'the plan only leaves this out, so it can be added',
  people_or_world: 'rests on a guess about people or the world, so somebody has to check it',
};

const standsOn = (j) => (j.stands_on === 'rule' && !j.sources?.some((s) => s.verified)
  ? `${STANDS_ON.rule} that nobody has looked up. To check it: ${j.check}` : STANDS_ON[j.stands_on]);

function EvidenceTab({ rnd, session, names }) {
  if (!rnd.challenges.length) return <p className="muted">{rnd.notes.find((n) => n.startsWith('Evidence')) || 'No points needed the evidence pass.'}</p>;
  const judg = Object.fromEntries(rnd.judgments.map((j) => [j.point_id, j]));
  return (
    <div>
      <table className="grid evidence">
        <thead>
          <tr><th>Point</th><th>Objection</th><th>Strongest case it CAN be done</th><th>Verdict</th><th>Evidence</th><th>Sources</th><th>Would settle it</th></tr>
        </thead>
        <tbody>
          {rnd.challenges.map((ch) => {
            const p = session.points[ch.point_id];
            const j = judg[ch.point_id];
            return (
              <tr key={ch.point_id}>
                <td>{ch.point_id}<br /><Badge kind={`sev-${p.severity}`}>{p.severity}</Badge></td>
                <td>{p.claim}</td>
                <td>
                  {ch.status === 'ok' ? `${ch.strongest_case} ${ch.how}` : <Badge kind="failed">challenge failed: {ch.error}</Badge>}
                  <div className="small muted">by {names[ch.challenger_seat] || ch.challenger_seat}{ch.substituted && ' (backup model)'}</div>
                </td>
                <td>{j ? <Badge kind={`status-${j.verdict}`}>{rulingLabel(j)}</Badge> : <span className="muted">no verdict</span>}</td>
                <td className="small">
                  {(j?.verdict === 'confirmed' || j?.stands_on) && j.if_built_as_written && (
                    <div><b>{j.verdict === 'confirmed' ? 'What fails:' : 'Said to fail:'}</b> {j.if_built_as_written}</div>
                  )}
                  {j?.stands_on && <div><b>Second look:</b> {standsOn(j)}</div>}
                  {j ? `${j.rationale} ${j.evidence}`.trim() : ''}{j && j.evidence_type && <div className="muted">({j.evidence_type})</div>}
                </td>
                <td className="small">
                  {j?.sources?.length ? j.sources.map((s, i) => (
                    <div key={i}><a href={s.url} target="_blank" rel="noreferrer noopener">{s.title || s.url}</a>{!s.verified && <span className="unverified-tag"> unverified</span>}</div>
                  )) : <span className="unverified-tag">no source</span>}
                </td>
                <td className="small">{j?.what_would_settle_it}{j && (j.settleable_by_desk_research ? <div className="muted">desk research could settle it</div> : <div className="muted">needs real-world data</div>)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/** Is the chairman's revision still the author's idea? Checked by another model. */
function ScopeCheck({ rnd, proposal }) {
  if (!proposal) return null;
  if (!rnd.scope) return <p className="small muted">Nobody checked whether v{proposal.version} is still your idea.</p>;
  const same = rnd.scope.scope === 'same_idea';
  return (
    <p className="small">
      <Badge kind={same ? 'new' : 'failed'}>{same ? 'still your idea' : `not adopted: ${rnd.scope.scope.replace('_', ' ')}`}</Badge>{' '}
      {rnd.scope.difference}
    </p>
  );
}

function ChairmanTab({ rnd, session }) {
  const syn = rnd.synthesis;
  if (!syn) return <p className="muted">{rnd.synthesis_call?.error ? `Chairman failed: ${rnd.synthesis_call.error}` : 'No synthesis yet.'}</p>;
  const proposal = session.proposals.find((p) => p.round_created === rnd.number);
  const judgedV1 = rnd.proposal_version === 1;
  const verdicts = [  // the author's idea first
    !judgedV1 && syn.idea_verdict && ['Verdict on your idea', syn.idea_verdict, syn.idea_confidence, syn.idea_rationale],
    [judgedV1 ? 'Verdict on your idea' : `Verdict on the council's version (v${rnd.proposal_version})`,
      syn.verdict, syn.confidence, syn.verdict_rationale],
  ].filter(Boolean);
  return (
    <div className="chairman">
      {verdicts.map(([title, verdict, confidence, why]) => (
        <div key={title}>
          <h5>{title}</h5>
          <div className={`verdict verdict-${verdict}`}>
            {verdict.toUpperCase()} <small>confidence {confidence.toFixed(2)}</small>
          </div>
          <p>{why}</p>
        </div>
      ))}
      {rnd.synthesis_call?.substituted && <Badge kind="subst">chairman backup model used</Badge>}
      <h5>Top risks</h5>
      <ul>{syn.top_risks.map((r, i) => <li key={i}><b>{r.label}</b> [{r.status}] {r.risk} <span className="muted small">{r.evidence}</span></li>)}</ul>
      <h5>Strongest case for the idea</h5>
      <p>{syn.strongest_case}</p>
      {syn.refuted_objections.length > 0 && (
        <>
          <h5>Refuted objections</h5>
          <ul>{syn.refuted_objections.map((r, i) => <li key={i}><b>{r.label}</b> {r.objection} — {r.why_refuted}</li>)}</ul>
        </>
      )}
      {proposal && (
        <>
          <h5>Revised proposal v{proposal.version} ({proposal.decision})</h5>
          <ScopeCheck rnd={rnd} proposal={proposal} />
          <p className="proposal-text">{proposal.text}</p>
        </>
      )}
      {syn.other_directions.length > 0 && (
        <>
          <h5>Other directions (your decision)</h5>
          <ul>{syn.other_directions.map((d) => <li key={d}>{d}</li>)}</ul>
        </>
      )}
      {syn.questions_for_user.length > 0 && (
        <>
          <h5>Questions for you</h5>
          <ol>{syn.questions_for_user.map((q, i) => <li key={i}>{q}</li>)}</ol>
        </>
      )}
    </div>
  );
}

export default function RoundView({ rnd, session, names }) {
  return (
    <div className="round">
      <div className="round-summary small">
        Round {rnd.number} · critiqued proposal v{rnd.proposal_version} · {rnd.status} · {rnd.calls} calls ·{' '}
        {rnd.new_point_ids.length} new points ({rnd.new_medium_plus} {rnd.min_severity || 'medium'}+)
      </div>
      {rnd.notes.length > 0 && (
        <ul className="notes small">{rnd.notes.map((n, i) => <li key={i}>{n}</li>)}</ul>
      )}
      <Tabs
        key={`${rnd.number}-${rnd.synthesis ? 'done' : 'running'}`}
        tabs={[
          { label: 'Seats', render: () => <SeatsTab rnd={rnd} session={session} names={names} />, alert: Object.values(rnd.critiques).some((r) => r.status === 'failed') },
          { label: 'Peer review', render: () => <ReviewTab rnd={rnd} session={session} names={names} /> },
          { label: 'Novelty', render: () => <NoveltyTab rnd={rnd} session={session} /> },
          { label: `Evidence (${rnd.challenges.length})`, render: () => <EvidenceTab rnd={rnd} session={session} names={names} /> },
          { label: 'Chairman', render: () => <ChairmanTab rnd={rnd} session={session} /> },
        ]}
        initial={rnd.synthesis ? 4 : 0}
      />
    </div>
  );
}
