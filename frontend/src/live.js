import { shortModel } from './util';

const STAGE_LABEL = {
  framing: 'Framing the idea (R0)',
  critique: 'Independent critique (R1)',
  review: 'Anonymous peer review (R2)',
  novelty: 'Novelty check',
  evidence: 'Evidence pass (R3)',
  synthesis: 'Chairman synthesis (R4)',
};

export function liveReducer(live, ev) {
  if (ev.type === 'reset') return EMPTY_LIVE; // the event stream replays from the start on (re)subscribe
  const next = { ...live, messages: live.messages };
  if (ev.type === 'stage' && ev.status === 'start') {
    const base = ev.stage.startsWith('challenge') ? 'evidence' : ev.stage;
    next.stage = `Round ${ev.round || 0}: ${STAGE_LABEL[base] || ev.stage}`;
    if (['critique', 'framing'].includes(ev.stage)) next.seats = {};
  } else if (ev.type === 'seat') {
    next.seats = {
      ...live.seats,
      [`${ev.stage}:${ev.seat}`]: { seat: ev.seat, stage: ev.stage, status: ev.status === 'done' && ev.substituted ? 'substituted' : ev.status, model: ev.answered_model, substituted: ev.substituted, error: ev.error },
    };
    if (ev.status === 'failed') next.messages = [...live.messages, { level: 'error', text: `✗ ${ev.seat} failed in ${ev.stage}: ${ev.error}` }];
  } else if (ev.type === 'call') {
    next.calls = live.calls + 1;
    if (ev.record.status === 'error' || ev.record.status === 'invalid_json') {
      next.failedCalls = live.failedCalls + 1;
      next.messages = [...live.messages, { level: 'warn', text: `⚠ ${ev.record.seat || ev.record.stage}: ${shortModel(ev.record.requested_model)} attempt ${ev.record.attempt} → ${ev.record.error}` }];
    }
  } else if (ev.type === 'substitution') {
    next.messages = [...live.messages, { level: 'warn', text: `⇄ backup model ${shortModel(ev.used)} answered instead of ${shortModel(ev.requested)}` }];
  } else if (ev.type === 'waiting') {
    next.messages = [...live.messages, { level: 'warn', text: `⏳ waiting ${Math.round(ev.seconds)}s: free models are busy upstream (costs nothing)` }];
  } else if (ev.type === 'skip') {
    next.messages = [...live.messages, { level: 'warn', text: `⇥ skipped ${shortModel(ev.model)} for now (${ev.reason})` }];
  } else if (ev.type === 'warning') {
    next.messages = [...live.messages, { level: 'warn', text: `⚠ ${ev.message}` }];
  } else if (ev.type === 'progress') {
    next.messages = [...live.messages, { level: 'muted small', text: ev.message }];
  } else if (ev.type === 'round' && ev.status !== 'start') {
    next.messages = [...live.messages, { level: 'ok', text: `Round ${ev.round} ${ev.status}: ${ev.new_points} new points (${ev.new_medium_plus} ${ev.min_severity || 'medium'}+), ${ev.calls} calls` }];
  }
  return next;
}

export const EMPTY_LIVE = { stage: '', seats: {}, calls: 0, failedCalls: 0, messages: [] };

