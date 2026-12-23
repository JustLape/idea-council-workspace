import { useCallback, useEffect, useReducer, useRef, useState } from 'react';
import { api } from '../api';
import { EMPTY_LIVE, liveReducer } from '../live';
import { STATE_LABEL, seatNames, sortPoints, spentText, usd } from '../util';
import { Badge, PointCard, Tabs, VerdictBlock } from './common';
import { CallsTable, LedgerPanel, LiveStatus, ProposalHistory, ReportView, StepPanel } from './Panels';
import RoundView from './RoundView';

const DONE_STATES = ['exhausted', 'stopped', 'budget', 'max_rounds', 'error', 'interrupted'];

export default function SessionView({ sessionId, onChanged }) {
  const [session, setSession] = useState(null);
  const [error, setError] = useState(null);
  const [connError, setConnError] = useState(null);
  const [live, dispatch] = useReducer(liveReducer, EMPTY_LIVE);
  const [refreshKey, setRefreshKey] = useState(0);
  const [paidResume, setPaidResume] = useState(null); // the cap and what is left of it, once resuming would cost money
  const timer = useRef(null);

  const load = useCallback(async () => {
    try {
      const s = await api.session(sessionId);
      setSession(s);
      setError(null);
      setRefreshKey((k) => k + 1);
    } catch (e) {
      setError(e.message);
    }
  }, [sessionId]);

  // Coalesce bursts of events into one reload.
  const scheduleLoad = useCallback(() => {
    clearTimeout(timer.current);
    timer.current = setTimeout(load, 300);
  }, [load]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- async fetch: state is set only after await
    load();
    dispatch({ type: 'reset' });
    const close = api.subscribe(
      sessionId,
      (ev) => {
        setConnError(null);
        dispatch(ev);
        if (['stage', 'round', 'state', 'finished'].includes(ev.type)) scheduleLoad();
        if (ev.type === 'state' || ev.type === 'finished') onChanged?.();
      },
      (e) => setConnError(e.message),
    );
    return () => {
      close();
      clearTimeout(timer.current);
    };
  }, [sessionId, load, scheduleLoad, onChanged]);

  if (error) return <div className="session"><div className="error">{error}</div></div>;
  if (!session) return <div className="session"><p className="muted">Loading...</p></div>;

  const s = session;
  const names = seatNames(s);
  const running = s.running || s.state === 'running';
  const current = s.proposals.filter((p) => p.decision !== 'rejected').at(-1);
  const accepted = sortPoints(Object.values(s.points).filter((p) => p.novelty === 'new'));
  const act = async (fn) => {
    try {
      await fn();
      await load();
      onChanged?.();
    } catch (e) {
      setError(e.message);
    }
  };

  // More rounds with paid models are more money: the server refuses them until the user has agreed here.
  const resume = (confirm_paid) =>
    act(async () => {
      setPaidResume(null);
      try {
        await api.resume(s.id, { extra_rounds: 2, confirm_paid });
      } catch (e) {
        if (e.status !== 409 || e.detail?.message !== 'paid_confirm') throw e;
        setPaidResume(e.detail.cost);
      }
    });

  return (
    <div className="session">
      <div className="session-head">
        <div>
          <h2>{s.title}</h2>
          <div className="small muted">
            {s.config_snapshot?.name || s.config_id} · {s.mode} mode{s.mock && ' · DEMO (fake models)'} · {s.rounds.length}/
            {s.max_rounds} rounds · {s.calls_used} calls · {s.failures} failed for good · {s.substitutions} substitutions
            {s.cost_usd > 0 && ` · ${spentText(s)}`}
          </div>
        </div>
        <div className="head-actions">
          <Badge kind={`state-${s.state}`}>{STATE_LABEL[s.state] || s.state}</Badge>
          {s.idea_verdict && (
            <span className={`verdict-chip verdict-${s.idea_verdict.verdict}`} title={s.idea_verdict.rationale}>Your idea: {s.idea_verdict.verdict}</span>
          )}
          {s.plan_verdict && (
            <span className={`verdict-chip verdict-${s.plan_verdict.verdict}`} title={s.plan_verdict.rationale}>
              Council&apos;s v{s.plan_verdict.version}: {s.plan_verdict.verdict}
            </span>
          )}
          {running && <button className="danger" onClick={() => act(() => api.stop(s.id))}>Stop</button>}
          {!running && DONE_STATES.includes(s.state) && s.state !== 'exhausted' && (
            <button className="secondary" onClick={() => resume(false)}>Resume (+2 rounds)</button>
          )}
          <a className="button secondary" href={api.reportUrl(s.id)} download>Export Markdown</a>
        </div>
      </div>

      {paidResume && !running && (
        <div className="confirm-box">
          <p>
            <b>This council uses PAID models: real money from your OpenRouter credits.</b> This session has spent{' '}
            {usd(s.cost_usd)} of its {usd(paidResume.cap_usd)} cap.
          </p>
          <button onClick={() => resume(true)}>Spend up to {usd(paidResume.left_usd)} more and resume</button>{' '}
          <button className="secondary" onClick={() => setPaidResume(null)}>
            Cancel
          </button>
        </div>
      )}
      {(s.stop_evidence || s.error) && !running && (
        <div className={`stop-banner state-${s.state}`}>
          <b>{STATE_LABEL[s.state]}:</b> {s.stop_evidence || s.error}
        </div>
      )}
      {s.warnings.length > 0 && <div className="warn small">{s.warnings.map((w) => <div key={w}>⚠ {w}</div>)}</div>}
      {connError && running && <div className="warn small">{connError}</div>}

      <LiveStatus live={live} names={names} running={running} />

      {s.state === 'awaiting_input' && !running && (
        <StepPanel key={s.rounds.length} session={s} onContinue={(body) => act(() => api.continue(s.id, body))} />
      )}

      <Tabs
        key={`${s.id}-${s.rounds.length}`}
        initial={s.rounds.length ? s.rounds.length - 1 + 1 : 0}
        tabs={[
          {
            label: 'Overview',
            render: () => (
              <div>
                <VerdictBlock title="Verdict on your idea" v={s.idea_verdict} />
                <VerdictBlock title={`Verdict on the council's version (v${s.plan_verdict?.version})`} v={s.plan_verdict} />
                {s.answers.length > 0 && (
                  <>
                    <h4>Your questions, answered by the chairman</h4>
                    <ol>
                      {s.answers.map((a) => (
                        <li key={a.question}>
                          <b>{a.question}</b>
                          <br />
                          {a.answer || <span className="muted">{running ? 'No answer yet.' : 'No answer.'}</span>}
                        </li>
                      ))}
                    </ol>
                  </>
                )}
                <h4>Current proposal (v{current?.version ?? 1})</h4>
                {s.proposal_notes.map((n) => <div key={n} className="warn small">{n}</div>)}
                <p className="proposal-text">{current?.text || s.idea_neutral || 'Framing...'}</p>
                {s.other_directions.length > 0 && (
                  <>
                    <h4>Other directions (your decision)</h4>
                    <p className="small muted">
                      Each is another product, user or business, so the council stayed with your idea. To follow one, start a new
                      run with it as the idea.
                    </p>
                    <ul>{s.other_directions.map((d) => <li key={d.text}>{d.text} <span className="small muted">(round {d.round})</span></li>)}</ul>
                  </>
                )}
                <h4>All accepted points ({accepted.length})</h4>
                {accepted.map((p) => <PointCard key={p.id} point={p} seatName={names[p.seat_id]} />)}
              </div>
            ),
          },
          ...s.rounds.map((r) => ({
            key: `r${r.number}`,
            label: `Round ${r.number}${r.status === 'partial' ? ' (partial)' : ''}`,
            alert: Object.values(r.critiques).some((c) => c.status === 'failed'),
            render: () => <RoundView rnd={r} session={s} names={names} />,
          })),
          { label: 'Ledger', render: () => <LedgerPanel ledger={s.ledger} /> },
          { label: `Proposals (${s.proposals.length})`, render: () => <ProposalHistory session={s} /> },
          { label: 'Calls', render: () => <CallsTable sessionId={s.id} refreshKey={refreshKey} /> },
          { label: 'Report', render: () => <ReportView sessionId={s.id} refreshKey={refreshKey} /> },
        ]}
      />
    </div>
  );
}
