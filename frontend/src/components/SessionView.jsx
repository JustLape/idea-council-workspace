import { useCallback, useEffect, useReducer, useRef, useState } from 'react';
import { api } from '../api';
import { EMPTY_LIVE, liveReducer } from '../live';
import { STATE_LABEL, seatNames, sortPoints } from '../util';
import { Badge, PointCard, Tabs } from './common';
import { CallsTable, LedgerPanel, LiveStatus, ProposalHistory, ReportView, StepPanel } from './Panels';
import RoundView from './RoundView';

const DONE_STATES = ['exhausted', 'stopped', 'budget', 'max_rounds', 'error', 'interrupted'];

export default function SessionView({ sessionId, onChanged }) {
  const [session, setSession] = useState(null);
  const [error, setError] = useState(null);
  const [connError, setConnError] = useState(null);
  const [live, dispatch] = useReducer(liveReducer, EMPTY_LIVE);
  const [refreshKey, setRefreshKey] = useState(0);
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
  const lastSyn = [...s.rounds].reverse().find((r) => r.synthesis)?.synthesis;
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

  return (
    <div className="session">
      <div className="session-head">
        <div>
          <h2>{s.title}</h2>
          <div className="small muted">
            {s.config_snapshot?.name || s.config_id} · {s.mode} mode{s.mock && ' · DEMO (fake models)'} · {s.rounds.length}/
            {s.max_rounds} rounds · {s.calls_used} calls · {s.failures} failures · {s.substitutions} substitutions
            {s.cost_usd > 0 && ` · ` + '$' + s.cost_usd.toFixed(4) + ' spent'}
          </div>
        </div>
        <div className="head-actions">
          <Badge kind={`state-${s.state}`}>{STATE_LABEL[s.state] || s.state}</Badge>
          {lastSyn && <span className={`verdict-chip verdict-${lastSyn.verdict}`}>{lastSyn.verdict}</span>}
          {running && <button className="danger" onClick={() => act(() => api.stop(s.id))}>Stop</button>}
          {!running && DONE_STATES.includes(s.state) && s.state !== 'exhausted' && (
            <button className="secondary" onClick={() => act(() => api.resume(s.id, { extra_rounds: 2 }))}>Resume (+2 rounds)</button>
          )}
          <a className="button secondary" href={api.reportUrl(s.id)} download>Export Markdown</a>
        </div>
      </div>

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
                <h4>Current proposal (v{s.proposals.at(-1)?.version ?? 1})</h4>
                <p className="proposal-text">{s.proposals.filter((p) => p.decision !== 'rejected').at(-1)?.text || s.idea_neutral || 'Framing...'}</p>
                {lastSyn && <p><b>Chairman:</b> {lastSyn.verdict_rationale}</p>}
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
