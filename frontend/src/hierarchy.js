// Port of backend aclrules.evaluate: first enabled match wins; '' on a rule
// matches anything, '' as a query is the unknown MAC / other-interface sentinel.
export function evaluate(rules, mac, iface) {
  for (let i = 0; i < rules.length; i++) {
    const r = rules[i];
    if (r.disabled) continue;
    if ((r.mac === '' || r.mac === mac) && (r.interface === '' || r.interface === iface)) return i;
  }
  return null;
}

const byName = (a, b) => a.localeCompare(b, 'en', { sensitivity: 'base' }) || (a < b ? -1 : 1);

export function interfaces(rules) {
  return [...new Set(rules.map(r => r.interface).filter(Boolean))].sort(byName);
}

// Per row: cells[column] = { state, shade, by? } and the row flags catchall / unreachable.
// state: none | disabled | unreachable | accept | reject. shade: what an unknown MAC gets
// on that column from the rules above ({ action, by }) or null.
// ponytail: prefix re-evaluation is O(n^2 * columns); one pass with per-(mac, column)
// deciders if lists grow past ~1000 rules.
export function hierarchy(rules, columns) {
  return rules.map((r, i) => {
    const prefix = rules.slice(0, i);
    const cells = {};
    for (const c of columns) {
      const j = evaluate(prefix, '', c);
      const shade = j === null ? null : { action: rules[j].action, by: rules[j].id };
      const cell = { state: r.action, shade };
      if (r.interface !== '' && r.interface !== c) {
        cell.state = 'none';
      } else if (r.disabled) {
        cell.state = 'disabled';
      } else {
        const k = evaluate(prefix, r.mac, c);
        if (k !== null) {
          cell.state = 'unreachable';
          cell.by = rules[k].id;
        }
      }
      cells[c] = cell;
    }
    const catchall = r.mac === ''
      && columns.some(c => cells[c].state === 'accept' || cells[c].state === 'reject');
    const points = r.interface === '' ? [...columns, ''] : [r.interface];
    const unreachable = !r.disabled && points.every(x => evaluate(prefix, r.mac, x) !== null);
    return { cells, catchall, unreachable };
  });
}
