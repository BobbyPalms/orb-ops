// Maps one bar through the agent pipeline and reports which station (agent) is working.
// COMMAND = orchestrator; FEED, RANGE, TRIGGER, RISK, EXEC, LEDGER = sub-agents.
const STATION_FOR = { range: 'RANGE', signal: 'TRIGGER', fill: 'EXEC', exit: 'EXEC', skip: 'RISK' };

export function stepBar(day, bar, emit) {
  emit({ type: 'job', station: 'COMMAND' });
  emit({ type: 'job', station: 'FEED' });
  emit({ type: 'bar', bar });
  const evs = day.onBar(bar);
  if (day.state.phase === 'RANGE') emit({ type: 'job', station: 'RANGE' });
  for (const e of evs) {
    if (e.type === 'signal') emit({ type: 'job', station: 'RISK' }); // sizing ran inside the signal step
    emit({ type: 'job', station: STATION_FOR[e.type], alert: e.type === 'exit' && e.reason !== 'target' });
    emit(e);
    emit({ type: 'job', station: 'LEDGER' });
  }
  return evs;
}
