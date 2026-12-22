import { useEffect, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { api } from '../api';
import { Badge } from './common';
import { shortModel } from '../util';

/** Live view built from the event stream: who is thinking, failures, substitutions. */
export function LiveStatus({ live, names, running }) {
  const seats = Object.entries(live.seats);
  return (
    <div className={`live ${running ? 'live-on' : ''}`}>
      <div className="live-head">
        {running ? <span className="pulse" /> : null}
        <b>{running ? live.stage || 'Starting...' : 'Idle'}</b>
        <span className="muted small"> · {live.calls} calls this run · {live.failedCalls} failed attempts</span>
      </div>
      {running && seats.length > 0 && (
        <div className="seat-status">
          {seats.map(([key, st]) => (
            <span key={key} className={`seat-pill st-${st.status}`} title={st.error || st.model || ''}>
              {names[st.seat] || st.seat}
              {st.stage?.startsWith('challenge') ? ' (challenge)' : { scope: ' (still your idea?)', second_look: ' (second look)' }[st.stage] || ''}: {st.status}
              {st.substituted ? ` ⇄ ${shortModel(st.model)}` : ''}
            </span>
          ))}
        </div>
      )}
      {live.messages.slice(-6).map((m, i) => (
        <div key={i} className={m.level}>{m.text}</div>
      ))}
    </div>
  );
}

export function LedgerPanel({ ledger }) {
  const groups = [['claim', 'Claims'], ['assumption', 'Assumptions'], ['user_fact', 'Your facts (override model assumptions)']];
  return (
    <div className="ledger">
      <p><b>Goal:</b> {ledger.goal}</p>
      <p><b>Target user:</b> {ledger.target_user}</p>
      {groups.map(([kind, title]) => {
        const items = ledger.items.filter((i) => i.kind === kind);
        if (!items.length) return null;
        return (
          <div key={kind}>
            <h5>{title}</h5>
            {items.map((i) => (
              <div key={i.id} className={`ledger-item li-${i.status}`}>
                <span className="point-id">{i.id}</span>
                <Badge kind={`li-${i.status}`}>{i.status}</Badge> {i.text}
                {i.note && <div className="small muted">{i.note}</div>}
                {i.history.length > 0 && <div className="small muted">history: {i.history.join(' · ')}</div>}
              </div>
            ))}
          </div>
        );
      })}
    </div>
  );
}

function Diff({ text }) {
  return (
    <pre className="diff">
      {text.split('\n').map((line, i) => (
        <div key={i} className={line.startsWith('+') && !line.startsWith('+++') ? 'add' : line.startsWith('-') && !line.startsWith('---') ? 'del' : ''}>
          {line}
        </div>
      ))}
    </pre>
  );
}

export function ProposalHistory({ session }) {
  const [open, setOpen] = useState(null);
  const list = [...session.proposals].reverse();
  return (
    <div className="proposals">
      <p className="small muted">v1 is your idea rewritten neutrally. Each round's chairman writes v(n+1); later rounds critique the newest accepted version. A version that is no longer your idea is not adopted.</p>
      <details className="small">
        <summary>Your original wording (never shown to the models)</summary>
        <p>{session.idea_original}</p>
      </details>
      {list.map((p) => (
        <div key={p.version} className="proposal">
          <div className="proposal-head" onClick={() => setOpen(open === p.version ? null : p.version)}>
            <b>v{p.version}</b> <span className="muted small">round {p.round_created}</span>{' '}
            <Badge kind={`dec-${p.decision}`}>{p.decision}</Badge>
          </div>
          {p.scope_note && <p className="small warn">Not adopted, because it is no longer your idea: {p.scope_note}</p>}
          {p.change_summary.length > 0 && <ul className="small">{p.change_summary.map((c, i) => <li key={i}>{c}</li>)}</ul>}
          <p className="proposal-text">{p.text}</p>
          {p.diff && (
            <>
              <button className="link small" onClick={() => setOpen(open === p.version ? null : p.version)}>
                {open === p.version ? 'Hide diff' : `Show diff vs ${p.diff.match(/^--- (v\d+)/)?.[1] ?? 'the version before'}`}
              </button>
              {open === p.version && <Diff text={p.diff} />}
            </>
          )}
        </div>
      ))}
    </div>
  );
}

export function StepPanel({ session, onContinue }) {
  const [answers, setAnswers] = useState({});
  const [facts, setFacts] = useState('');
  const [decision, setDecision] = useState('accept');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const pending = session.proposals.find((p) => p.decision === 'pending');
  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      await onContinue({
        answers: session.open_questions.map((q, i) => ({ question: q, answer: answers[i] || '' })).filter((a) => a.answer.trim()),
        facts: facts.split('\n').map((f) => f.trim()).filter(Boolean),
        proposal_decision: pending ? decision : null,
      });
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="step-panel">
      <h4>Your turn before round {session.rounds.length + 1}</h4>
      <p className="small muted">Answers and facts are added to the ledger as USER FACTS and take priority over model assumptions.</p>
      {session.open_questions.map((q, i) => (
        <label key={i} className="qa">
          {q}
          <input value={answers[i] || ''} onChange={(e) => setAnswers({ ...answers, [i]: e.target.value })} placeholder="Your answer (optional)" />
        </label>
      ))}
      <label className="qa">
        Facts to add (one per line)
        <textarea rows={3} value={facts} onChange={(e) => setFacts(e.target.value)} />
      </label>
      {pending && (
        <div className="toggle">
          <span>Proposal v{pending.version}:</span>
          {['accept', 'reject'].map((d) => (
            <button key={d} className={decision === d ? 'on' : ''} onClick={() => setDecision(d)}>{d === 'accept' ? 'Accept changes' : 'Reject, keep previous'}</button>
          ))}
        </div>
      )}
      {error && <div className="error">{error}</div>}
      <button className="primary" disabled={busy} onClick={submit}>{busy ? 'Starting...' : 'Run next round'}</button>
    </div>
  );
}

function CallCost({ call }) {
  if (call.cost_usd == null) return '–';
  const usd = '$' + call.cost_usd.toFixed(4);
  return call.cost_estimated ? <span title="It never answered, so this is the most it can cost">≤ {usd}</span> : usd;
}

export function CallsTable({ sessionId, refreshKey }) {
  const [calls, setCalls] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    api.calls(sessionId).then(setCalls).catch((e) => setError(e.message));
  }, [sessionId, refreshKey]);
  if (error) return <div className="error">{error}</div>;
  if (!calls) return <p className="muted">Loading...</p>;
  const failed = calls.filter((c) => c.status === 'error' || c.status === 'invalid_json').length;
  return (
    <div>
      <p className="small">{calls.length} calls · {failed} failed attempts · {calls.filter((c) => c.substituted).length} by backup models · {calls.filter((c) => c.json_repair !== 'none').length} JSON repairs</p>
      <table className="grid calls">
        <thead><tr><th>Time</th><th>Rnd</th><th>Stage</th><th>Seat</th><th>Requested</th><th>Answered</th><th>ms</th><th>Tokens</th><th>Cost</th><th>Status</th></tr></thead>
        <tbody>
          {calls.map((c, i) => (
            <tr key={i} className={c.status === 'ok' ? '' : c.status === 'repaired' ? 'row-warn' : 'row-err'}>
              <td className="small">{c.ts.slice(11, 19)}</td>
              <td>{c.round}</td>
              <td className="small">{c.stage}</td>
              <td className="small">{c.seat}</td>
              <td className="small">{shortModel(c.requested_model)}{c.is_backup && ' (backup)'}</td>
              <td className="small">{shortModel(c.answered_model)}</td>
              <td>{c.latency_ms}</td>
              <td className="small">{c.prompt_tokens ?? '–'}/{c.completion_tokens ?? '–'}</td>
              <td className="small"><CallCost call={c} /></td>
              <td className="small">{c.status}{c.json_repair !== 'none' && ` (${c.json_repair} repair)`}{c.error && <div className="muted">{c.error}</div>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function ReportView({ sessionId, refreshKey }) {
  const [text, setText] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    api.reportText(sessionId).then(setText).catch((e) => setError(e.message));
  }, [sessionId, refreshKey]);
  if (error) return <div className="error">{error}</div>;
  return text == null ? <p className="muted">Loading...</p> : <div className="markdown-content report"><ReactMarkdown remarkPlugins={[remarkGfm]}>{text}</ReactMarkdown></div>;
}
