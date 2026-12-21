export const SEVERITY_ORDER = { fatal: 3, high: 2, medium: 1, low: 0 };

export const STATE_LABEL = {
  created: 'Starting',
  running: 'Running',
  awaiting_input: 'Waiting for you',
  exhausted: 'Exhausted',
  stopped: 'Stopped',
  budget: 'Budget stop',
  max_rounds: 'Round limit',
  error: 'Error',
  interrupted: 'Interrupted',
};

export const VERIFY_LABEL = {
  verified: 'verified source',
  reasoned: 'reasoned',
  experiment: 'needs experiment',
  unverified: 'unverified',
};

export function shortModel(model) {
  if (!model) return '?';
  const name = model.includes('/') ? model.split('/').slice(1).join('/') : model;
  return name.replace(':free', '');
}

export function sortPoints(points) {
  return [...points].sort(
    (a, b) =>
      SEVERITY_ORDER[b.severity] - SEVERITY_ORDER[a.severity] ||
      (b.peer_score ?? -1) - (a.peer_score ?? -1) ||
      a.id.localeCompare(b.id),
  );
}

export function seatNames(session) {
  const out = { chairman: 'Chairman', researcher: 'Researcher' };
  for (const s of session?.config_snapshot?.seats || []) out[s.id] = s.name;
  return out;
}
