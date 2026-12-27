import { ifaceLabel } from '@/networks';

export function describe(rule) {
  const parts = [rule.mac || 'any MAC', ifaceLabel(rule.interface) || 'any interface', rule.action];
  if (rule.disabled) parts.push('disabled');
  return rule.comment ? `${rule.comment} (${parts.join(', ')})` : parts.join(', ');
}

export function formatTime(iso) {
  return new Date(iso).toLocaleString();
}

export const BADGES = {
  in_sync: 'bg-success',
  missing: 'bg-danger',
  differs: 'bg-warning text-dark',
  duplicate: 'bg-warning text-dark',
  unknown: 'bg-secondary',
  no_network: 'bg-secondary',
  twin: 'bg-warning text-dark',
};

// a state's words where they differ from its name
export const STATE_TEXT = {
  no_network: 'network not on this router',
};

export function stateBadge(state) {
  return state.disagrees ? 'bg-danger' : BADGES[state.state];
}

const routerHas = (state, none) => (state.router_disabled === null ? none : state.router_disabled ? 'disabled' : 'enabled');

// the table's words for a state; `number` is that of the rule a twin state's `of` names
export function shortStateText(state, number) {
  if (state.state !== 'twin') return stateText(state);
  return state.disagrees ? `disagrees with #${number}, router: ${routerHas(state, 'no rule')}` : `twin of #${number}`;
}

// `other` is {number, rule} of the rule that a twin state's `of` names
export function stateText(state, other) {
  if (state.state !== 'twin') return STATE_TEXT[state.state] || state.state;
  const name = `#${other.number} ${describe(other.rule)}`;
  if (!state.disagrees) return `same router rule as ${name}; link them on the Networks page`;
  const has = state.router_disabled === null ? 'no such rule' : `it ${routerHas(state)}`;
  return `disagrees with ${name}, the same router rule: the router has ${has}; enable or disable one of them so that they agree, then link them on the Networks page`;
}

// The last-used line of a master rule on one router; the value comes from the router's log and counters, so null is "not seen", not "never used".
export function lastUsedText(state, withSince = false) {
  if (state.last_used) return `Last used ${state.last_used}`;
  if (withSince && state.last_used_since) return `Not seen in the router log since ${state.last_used_since}`;
  return 'Not seen in the router log';
}

const ORIGIN_KINDS = {
  manual: 'added by hand',
  candidate_allow: 'allowed from the candidate list',
  candidate_reject: 'rejected from the candidate list',
  fix_adopt: 'adopted from a router',
  rollback: 'restored by a rollback',
};

// What a rule_origin row says, in one sentence; approx rows are a guess made at migration.
export function originText(origin) {
  if (origin.kind === 'import') {
    const from = origin.sources && origin.sources.length ? ` from ${origin.sources.join(', ')}` : '';
    return origin.approx
      ? `Existed before ${origin.created_at} (imported${from}); the date is approximate.`
      : `Imported ${origin.created_at}${from}.`;
  }
  let text = `Added ${origin.created_at}, ${ORIGIN_KINDS[origin.kind]}`;
  if (origin.kind === 'fix_adopt' && origin.device) text = `Added ${origin.created_at}, adopted from router ${origin.device}`;
  if (origin.device && origin.kind.startsWith('candidate')) {
    text += `; seen rejected on ${origin.device} at ${origin.interface} ${origin.rejected_at}`;
  }
  return text + '.';
}
