/**
 * API client for the Idea Council backend (proxied by Vite at /api).
 * Errors carry the server's message so the UI can show it; nothing is swallowed.
 */

async function request(path, options = {}) {
  const response = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });
  const text = await response.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!response.ok) {
    const detail = data && data.detail !== undefined ? data.detail : data;
    const err = new Error(typeof detail === 'string' ? detail : detail?.message || `HTTP ${response.status}`);
    err.status = response.status;
    err.detail = detail;
    throw err;
  }
  return data;
}

export const api = {
  configs: () => request('/api/configs'),
  checkConfig: (id) => request(`/api/configs/${encodeURIComponent(id)}/check`),
  preflight: (config, maxRounds) =>
    request(`/api/preflight?config=${encodeURIComponent(config)}${maxRounds ? `&max_rounds=${maxRounds}` : ''}`),
  usage: () => request('/api/usage'),
  sessions: () => request('/api/sessions'),
  session: (id) => request(`/api/sessions/${id}`),
  calls: (id) => request(`/api/sessions/${id}/calls`),
  create: (body) => request('/api/sessions', { method: 'POST', body: JSON.stringify(body) }),
  stop: (id) => request(`/api/sessions/${id}/stop`, { method: 'POST' }),
  continue: (id, body) => request(`/api/sessions/${id}/continue`, { method: 'POST', body: JSON.stringify(body) }),
  resume: (id, body) => request(`/api/sessions/${id}/resume`, { method: 'POST', body: JSON.stringify(body) }),
  reportText: async (id) => {
    const r = await fetch(`/api/sessions/${id}/report.md`);
    if (!r.ok) throw new Error(`Export failed: HTTP ${r.status}`);
    return r.text();
  },
  reportUrl: (id) => `/api/sessions/${id}/report.md`,

  /**
   * Subscribe to live events. EventSource parses the SSE framing itself (the stock app
   * split network chunks by hand and lost events cut across chunks). On reconnect the
   * server replays from the start, so events are de-duplicated by their sequence number.
   */
  subscribe(id, onEvent, onError) {
    let lastSeq = 0;
    const source = new EventSource(`/api/sessions/${id}/events?after=0`);
    source.onmessage = (msg) => {
      try {
        const ev = JSON.parse(msg.data);
        if (ev.seq <= lastSeq) return;
        lastSeq = ev.seq;
        onEvent(ev);
      } catch (e) {
        onError?.(new Error(`Bad event from server: ${e.message}`));
      }
    };
    source.onopen = () => {
      // A reconnect replays everything; the caller resets its view and we accept the replay.
      if (lastSeq > 0) {
        lastSeq = 0;
        onEvent({ type: 'reset' });
      }
    };
    source.onerror = () => onError?.(new Error('Live connection lost; retrying...'));
    return () => source.close();
  },
};
