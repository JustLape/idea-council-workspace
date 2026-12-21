import { STATE_LABEL } from '../util';
import './Sidebar.css';

function UsageMeter({ usage }) {
  if (!usage) return null;
  const key = usage.openrouter_key;
  const free = key?.free_model_daily_requests;
  return (
    <div className="usage">
      <div className="usage-title">Calls today (UTC)</div>
      {Object.entries(usage.providers)
        .filter(([, p]) => p.enabled)
        .map(([name, p]) => {
          const pct = Math.min(100, (100 * p.used) / Math.max(p.limit, 1));
          return (
            <div key={name} className="meter" title={`${p.used} of ${p.limit} (configured limit)`}>
              <div className="meter-label">
                {name} {p.used}/{p.limit} {!p.key_present && <span className="err-text">no key</span>}
              </div>
              <div className="meter-bar"><div style={{ width: `${pct}%` }} className={pct > 85 ? 'hot' : ''} /></div>
            </div>
          );
        })}
      {free && (
        <div className="small" title="Reported by OpenRouter for your key">
          OpenRouter free quota: {free.used ?? '?'}/{free.limit ?? '?'} used
        </div>
      )}
      {key?.error && <div className="err-text small">OpenRouter key check: {key.error}</div>}
    </div>
  );
}

export default function Sidebar({ sessions, currentId, onSelect, onNew, usage }) {
  return (
    <div className="sidebar">
      <div className="sidebar-header">
        <h1>Idea Council</h1>
        <button className="new-conversation-btn" onClick={onNew}>+ New idea</button>
      </div>
      <UsageMeter usage={usage} />
      <div className="conversation-list">
        {sessions.length === 0 ? (
          <div className="no-conversations">No ideas yet</div>
        ) : (
          sessions.map((s) => (
            <div
              key={s.id}
              className={`conversation-item ${s.id === currentId ? 'active' : ''}`}
              onClick={() => onSelect(s.id)}
            >
              <div className="conversation-title">{s.title}</div>
              <div className="conversation-meta">
                <span className={`dot state-${s.state}`} /> {STATE_LABEL[s.state] || s.state} · {s.rounds} rounds
                {s.verdict && ` · ${s.verdict}`}
                {s.mock && ' · demo'}
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
