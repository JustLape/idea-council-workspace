import { useEffect, useState } from 'react';
import { api } from '../api';
import { Badge } from './common';
import { shortModel } from '../util';

const SAMPLE =
  'A mobile app that finds outdoor pull-up bars on a map, with user-submitted photos and ratings.';

const usd = (x) => '$' + Number(x ?? 0).toFixed(2);

function CostLine({ cost }) {
  if (!cost) return null;
  return (
    <span>
      ~{usd(cost.first_round_usd)} for round 1, ~{usd(cost.to_exhaustion_usd)} to reach "exhausted"; hard stop
      at {usd(cost.cap_usd)} (rough estimate: {cost.assumption}).
    </span>
  );
}

export default function NewIdea({ configs, onCreated }) {
  const [idea, setIdea] = useState('');
  const [configId, setConfigId] = useState('lean');
  const [mode, setMode] = useState('auto');
  const [maxRounds, setMaxRounds] = useState('');
  const [mock, setMock] = useState(false);
  const [preflight, setPreflight] = useState(null);
  const [check, setCheck] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [overBudget, setOverBudget] = useState(null);
  const [paidConfirm, setPaidConfirm] = useState(null);
  const [confirmed, setConfirmed] = useState({ paid: false, over: false });

  const cfg = configs.find((c) => c.id === configId);

  // Default to the full council when today's quota fits a whole run, else the lean one.
  useEffect(() => {
    let alive = true;
    api
      .preflight('council')
      .then((p) => {
        if (alive && p.calls_left_today >= p.estimate.to_exhaustion_expected) setConfigId('council');
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, []);

  useEffect(() => {
    if (!configs.length) return;
    if (!configs.find((c) => c.id === configId)) setConfigId(configs[0].id);
  }, [configs, configId]);

  useEffect(() => {
    let alive = true;
    setOverBudget(null);
    api
      .preflight(configId, maxRounds || undefined)
      .then((p) => alive && setPreflight(p))
      .catch((e) => alive && setError(e.message));
    return () => {
      alive = false;
    };
  }, [configId, maxRounds]);

  const runCheck = async () => {
    setCheck({ loading: true });
    try {
      setCheck(await api.checkConfig(configId));
    } catch (e) {
      setCheck({ error: e.message });
    }
  };

  // Paid runs and over-budget runs each need an explicit click; the server enforces both.
  const submit = async (ok = confirmed) => {
    setError(null);
    setBusy(true);
    setConfirmed(ok);
    try {
      const s = await api.create({
        idea,
        config: configId,
        mode,
        mock,
        max_rounds: maxRounds ? Number(maxRounds) : null,
        confirm_over_budget: ok.over,
        confirm_paid: ok.paid,
      });
      onCreated(s.id);
    } catch (e) {
      if (e.status === 409 && e.detail?.message === 'paid_confirm') setPaidConfirm(e.detail);
      else if (e.status === 409 && e.detail?.message === 'over_budget') setOverBudget(e.detail);
      else setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  const est = preflight?.estimate;
  return (
    <div className="new-idea">
      <h2>Put an idea in front of the council</h2>
      <p className="muted">
        The council critiques, stress-tests and improves your idea over several rounds and stops when it can show it
        has run out of new, useful points. Your idea is rewritten in the neutral third person before any model sees it.
      </p>
      <textarea
        className="idea-input"
        rows={7}
        placeholder={`Describe your idea... e.g. "${SAMPLE}"`}
        value={idea}
        onChange={(e) => setIdea(e.target.value)}
      />
      {!idea && (
        <button className="link" onClick={() => setIdea(SAMPLE)}>
          Use the sample idea
        </button>
      )}

      <div className="form-row">
        <label>
          Council
          <select value={configId} onChange={(e) => setConfigId(e.target.value)}>
            {configs.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name || c.id}
              </option>
            ))}
          </select>
        </label>
        <div className="toggle" role="radiogroup" aria-label="Mode">
          <span>Mode</span>
          {['auto', 'step'].map((m) => (
            <button key={m} className={mode === m ? 'on' : ''} onClick={() => setMode(m)} aria-pressed={mode === m}>
              {m === 'auto' ? 'Auto' : 'Step'}
            </button>
          ))}
        </div>
        <label>
          Max rounds
          <input
            type="number"
            min="1"
            max="20"
            placeholder={cfg?.budgets?.max_rounds ?? ''}
            value={maxRounds}
            onChange={(e) => setMaxRounds(e.target.value)}
          />
        </label>
        <label className="check">
          <input type="checkbox" checked={mock} onChange={(e) => setMock(e.target.checked)} />
          Demo mode (fake models, no API calls)
        </label>
      </div>
      <p className="muted small">
        {mode === 'auto'
          ? 'Auto: runs rounds until the council is exhausted or a budget is reached.'
          : 'Step: pauses after each round so you can answer questions, add facts and accept/reject the revised proposal.'}
      </p>

      {cfg && !cfg.error && (
        <div className="council-preview">
          <h4>Seats</h4>
          <div className="seat-chips">
            {cfg.seats
              .filter((s) => s.enabled && cfg.providers[s.provider]?.enabled)
              .map((s) => (
                <span key={s.id} className="seat-chip" title={`${s.model} via ${s.provider}`}>
                  <b>{s.name}</b> {shortModel(s.model)} <small>({s.family})</small>
                </span>
              ))}
          </div>
          <p className="small">
            Chairman: <code>{shortModel(cfg.chairman.model)}</code> · Researcher:{' '}
            <code>{shortModel(cfg.researcher.model)}</code> · Web search:{' '}
            {cfg.web_search.enabled ? `on (${cfg.web_search.engine}, paid)` : 'off'}
          </p>
          {cfg.diversity_warnings.map((w) => (
            <div key={w} className="warn">⚠ {w}</div>
          ))}
          <button className="secondary small-btn" onClick={runCheck}>
            Check models are available
          </button>
          {check?.loading && <span className="muted small"> checking...</span>}
          {check?.error && <div className="error">{check.error}</div>}
          {check && !check.loading && !check.error && (
            <div className="small">
              {Object.entries(check.provider_errors || {}).map(([p, e]) => (
                <div key={p} className="error">{p}: {e}</div>
              ))}
              {check.missing_models?.length ? (
                check.missing_models.map((m) => <div key={m} className="warn">⚠ {m}</div>)
              ) : (
                <div className="ok">✓ every configured model is listed by its provider</div>
              )}
            </div>
          )}
        </div>
      )}

      {est && (
        <div className="budget-preview">
          <h4>Budget preview</h4>
          <table>
            <tbody>
              <tr>
                <td>Round 1</td>
                <td>
                  ~{est.first_round.expected} calls ({est.first_round.min}–{est.first_round.worst_case}):{' '}
                  {Object.entries(est.first_round.breakdown)
                    .filter(([, n]) => n)
                    .map(([k, n]) => `${n} ${k.replace('_', ' ')}`)
                    .join(', ')}
                </td>
              </tr>
              <tr>
                <td>Each later round</td>
                <td>~{est.later_round.expected} calls</td>
              </tr>
              <tr>
                <td>To reach "exhausted"</td>
                <td>
                  ≥ {est.min_rounds_to_exhaust} rounds, ~{est.to_exhaustion_expected} calls
                </td>
              </tr>
              {preflight.cost && (
                <tr>
                  <td>Money (paid models)</td>
                  <td>
                    {mock ? 'nothing in demo mode' : <CostLine cost={preflight.cost} />}
                  </td>
                </tr>
              )}
              <tr>
                <td>Calls left today</td>
                <td>
                  {mock ? 'not used in demo mode' : preflight.calls_left_today}
                </td>
              </tr>
            </tbody>
          </table>
          {!mock && preflight.warnings.map((w) => <div key={w} className="warn">⚠ {w}</div>)}
          {!mock && preflight.missing_keys.map((w) => <div key={w} className="error">Missing key: {w}</div>)}
        </div>
      )}

      {error && <div className="error">{error}</div>}
      {paidConfirm && (
        <div className="confirm-box">
          <p>
            <b>This council uses PAID models: real money from your OpenRouter credits.</b>{' '}
            <CostLine cost={paidConfirm.cost} />
          </p>
          <button onClick={() => { setPaidConfirm(null); submit({ ...confirmed, paid: true }); }} disabled={busy}>
            Spend up to {usd(paidConfirm.cost?.cap_usd)} and start
          </button>{' '}
          <button className="secondary" onClick={() => setPaidConfirm(null)}>
            Cancel
          </button>
        </div>
      )}
      {overBudget && (
        <div className="confirm-box">
          <p>
            <b>This run will probably exceed today's call limit.</b> {overBudget.warnings?.join(' ')}
          </p>
          <button onClick={() => { setOverBudget(null); submit({ ...confirmed, over: true }); }} disabled={busy}>
            Start anyway (it will stop when the budget runs out)
          </button>{' '}
          <button className="secondary" onClick={() => setOverBudget(null)}>
            Cancel
          </button>
        </div>
      )}
      <button className="primary" disabled={busy || idea.trim().length < 10} onClick={() => submit({ paid: false, over: false })}>
        {busy ? 'Starting...' : 'Convene the council'}
      </button>
    </div>
  );
}
