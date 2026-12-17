"""Pure comparison and planning of master rules against device rules."""
import hashlib
import json
from collections.abc import Callable

from backend_libs.aclrules import evaluate
from backend_libs.master import FIELDS
from backend_libs.master import key_of as key
from backend_libs.master import key_str

COMPARED = ('comment', 'disabled')
RULE_FIELDS = ('mac', 'interface', 'action', 'comment', 'disabled')


def tier(rule: dict) -> int:
    """Order tier from the requirements (S4): specific before general,
    catch-all rejects last."""
    if rule['mac']:
        return 1 if rule['interface'] else 2
    base = 3 if rule['interface'] else 5
    return base + (rule['action'] == 'reject')


def order(rules: list[dict]) -> list[dict]:
    """The Patyk order: MAC rules first, grouped by MAC (in order of each
    MAC's first appearance) and then by tier; MAC-less rules by tier.
    Stable inside a tier."""
    first: dict[str, int] = {}
    for i, r in enumerate(rules):
        if r['mac']:
            first.setdefault(r['mac'], i)

    def sort_key(item: tuple[int, dict]) -> tuple[int, int, int, int]:
        i, r = item
        if r['mac']:
            return (0, first[r['mac']], tier(r), i)
        return (tier(r), 0, 0, i)
    return [r for _, r in sorted(enumerate(rules), key=sort_key)]


def insert_index(master: list[dict], rule: dict) -> int:
    """Where a new rule goes: a MAC rule before the first MAC-less rule or
    the first rule of the same MAC in a later tier (so it can fire), a
    MAC-less rule before the first MAC-less rule of a later tier."""
    for i, m in enumerate(master):
        if rule['mac']:
            if not m['mac'] or (
                m['mac'] == rule['mac'] and tier(m) > tier(rule)
            ):
                return i
        elif not m['mac'] and tier(m) > tier(rule):
            return i
    return len(master)


def status(master: list[dict], rules: list[dict]) -> tuple[dict, list[dict]]:
    """({master rule id: {state, fields?}}, rules whose key is not in
    master). state: in_sync | missing | differs | duplicate."""
    by_key: dict[tuple, list[dict]] = {}
    for r in rules:
        by_key.setdefault(key(r), []).append(r)
    states: dict[str, dict] = {}
    for m in master:
        found = by_key.get(key(m), [])
        if not found:
            states[m['id']] = {'state': 'missing'}
        elif len(found) > 1:
            states[m['id']] = {'state': 'duplicate'}
        else:
            fields = [f for f in COMPARED if found[0][f] != m[f]]
            states[m['id']] = (
                {'state': 'differs', 'fields': fields} if fields
                else {'state': 'in_sync'}
            )
    keys = {key(m) for m in master}
    return states, [r for r in rules if key(r) not in keys]


def state_hash(
    master: list[dict] | None, acl: dict[str, list[dict]],
    plan: dict | None = None,
) -> str:
    """Changes whenever the master, any device list or the plan changes."""
    body = {
        'master': master,
        'plan': plan,
        'devices': {
            name: [{f: r[f] for f in FIELDS} for r in rules]
            for name, rules in acl.items()
        },
    }
    return hashlib.sha256(
        json.dumps(body, sort_keys=True).encode(),
    ).hexdigest()


def pair(
    current: list[dict], target: list[dict],
) -> tuple[list[tuple[int, int]], list[int], list[int]]:
    """Pair by key. A target rule meets the current rule with its own id
    first (the device's extras carried into a target); the rest pair by
    occurrence: the k-th current rule with a key meets the k-th target rule
    with it. Returns (pairs, unpaired current, unpaired target), pairs in
    target order."""
    waiting: dict[tuple, list[int]] = {}
    for i, r in enumerate(current):
        waiting.setdefault(key(r), []).append(i)
    by_id = {r['id']: i for i, r in enumerate(current)}
    matched: dict[int, int] = {}
    for t, r in enumerate(target):
        own = by_id.get(r['id'])
        if own is not None and key(current[own]) == key(r):
            waiting[key(r)].remove(own)
            matched[t] = own
    pairs: list[tuple[int, int]] = []
    missing: list[int] = []
    for t, r in enumerate(target):
        queue = waiting.get(key(r))
        if t in matched:
            pairs.append((matched[t], t))
        elif queue:
            pairs.append((queue.pop(0), t))
        else:
            missing.append(t)
    paired = {c for c, _ in pairs}
    return pairs, [i for i in range(len(current)) if i not in paired], missing


def plan(
    current: list[dict], target: list[dict], remove_extra: bool = False,
) -> list[dict]:
    """Ops that turn `current` into `target`: remove, set, move, add.

    Moves run before adds because a new rule's id is unknown until the
    next fetch, and the last paired rule is never moved because moving to
    the end is not a verified RouterOS operation."""
    pairs, extra, missing = pair(current, target)
    removed = set(extra) if remove_extra else set()
    ops: list[dict] = [
        {'op': 'remove', 'id': current[i]['id']} for i in sorted(removed)
    ]
    for c, t in pairs:
        fields = {
            f: target[t][f] for f in COMPARED if current[c][f] != target[t][f]
        }
        if fields:
            ops.append({'op': 'set', 'id': current[c]['id'], 'fields': fields})
    order = [r['id'] for i, r in enumerate(current) if i not in removed]
    wanted = [current[c]['id'] for c, _ in sorted(pairs, key=lambda p: p[1])]
    for i in range(len(wanted) - 2, -1, -1):
        if order.index(wanted[i]) > order.index(wanted[i + 1]):
            order.remove(wanted[i])
            order.insert(order.index(wanted[i + 1]), wanted[i])
            ops.append(
                {'op': 'move', 'id': wanted[i], 'before': wanted[i + 1]},
            )
    anchors = {t: current[c]['id'] for c, t in pairs}
    for t in missing:
        ops.append(
            {
                'op': 'add',
                'rule': {f: target[t][f] for f in RULE_FIELDS},
                'before': next(
                    (
                        anchors[j] for j in range(t + 1, len(target))
                        if j in anchors
                    ), None,
                ),
            },
        )
    return ops


def simulate(current: list[dict], ops: list[dict]) -> list[dict]:
    """The list after `ops`; added rules get id None."""
    rules = [dict(r) for r in current]

    def at(rule_id: str) -> int:
        return next(i for i, r in enumerate(rules) if r['id'] == rule_id)
    for op in ops:
        if op['op'] == 'remove':
            del rules[at(op['id'])]
        elif op['op'] == 'set':
            rules[at(op['id'])].update(op['fields'])
        elif op['op'] == 'move':
            moved = rules.pop(at(op['id']))
            rules.insert(at(op['before']), moved)
        else:
            rules.insert(
                len(rules) if op['before'] is None else at(op['before']),
                {**op['rule'], 'id': None},
            )
    return rules


def same_rules(a: list[dict], b: list[dict]) -> bool:
    """Same rules in the same order, ignoring ids."""
    def fields(rules):
        return [(key(r), r['comment'], r['disabled']) for r in rules]
    return fields(a) == fields(b)


def diff(snapshot: list[dict], current: list[dict]) -> dict:
    """What happened to a list since the snapshot. `added` are in current
    only, `removed` in the snapshot only, `changed` pair by key but differ
    in comment/disabled; `order_changed` is True if the paired rules sit in
    another order."""
    pairs, added, removed = pair(current, snapshot)
    changed = []
    for c, t in pairs:
        fields = {
            f: {'old': snapshot[t][f], 'new': current[c][f]}
            for f in COMPARED if snapshot[t][f] != current[c][f]
        }
        if fields:
            changed.append({'rule': snapshot[t], 'fields': fields})
    kept = [c for c, _ in pairs]
    return {
        'added': [current[i] for i in added],
        'removed': [snapshot[i] for i in removed],
        'changed': changed,
        'order_changed': kept != sorted(kept),
    }


def order_drift(master: list[dict], rules: list[dict]) -> bool:
    """True if the paired master-key rules sit in another order on the
    device than in the master."""
    pairs, _, _ = pair(rules, master)
    targets = [t for _, t in sorted(pairs)]
    return targets != sorted(targets)


def merge_extras(
    master: list[dict], rules: list[dict], skip_keys: frozenset = frozenset(),
) -> list[dict]:
    """Target list for one device that keeps its extras: the master rules
    in master order, each extra (key not in master) right after the master
    rule that precedes it on the device; extras at the head stay at the
    head. An extra behind the catch-all therefore stays behind it.
    Duplicates of a master key are not part of the target; master rules
    with a key in `skip_keys` are left out."""
    master = [m for m in master if key(m) not in skip_keys]
    keys = {key(m) for m in master}
    after: dict[tuple | None, list[dict]] = {}
    anchor = None
    for r in rules:
        if key(r) in keys:
            anchor = key(r)
        else:
            after.setdefault(anchor, []).append(r)
    target = list(after.get(None, []))
    for m in master:
        target.append(m)
        target += after.get(key(m), [])
    return target


def _winner(rules: list[dict], mac: str, interface: str) -> dict:
    verdict, index, _ = evaluate(rules, mac, interface)
    return {
        'verdict': 'reject' if verdict == 'reject' else 'accept',
        'rule': None if index is None else {
            f: rules[index][f]
            for f in ('id', 'mac', 'interface', 'action', 'comment')
        },
    }


def verdict_changes(old: list[dict], new: list[dict]) -> list[dict]:
    """Every (mac, interface) of the domain (all MACs and interfaces of both
    lists, plus '' for an unknown MAC / other interface) whose effective
    verdict differs between the lists."""
    both = [*old, *new]
    macs = ['', *sorted({r['mac'] for r in both if r['mac']})]
    interfaces = [
        '', *sorted({
            r['interface']
            for r in both if r['interface']
        }),
    ]
    numbered = [
        [{**r, 'number': i} for i, r in enumerate(rules)]
        for rules in (old, new)
    ]
    changes = []
    for mac in macs:
        for interface in interfaces:
            before, after = (_winner(r, mac, interface) for r in numbered)
            if before['verdict'] != after['verdict']:
                changes.append(
                    {
                        'mac': mac, 'interface': interface,
                        'old': before, 'new': after,
                    },
                )
    return changes


SAFE_TYPES = frozenset(
    {'missing_on_device', 'differs', 'duplicate_on_device', 'order_drift'},
)
OPTION_LABELS = {
    'add_to_device': 'Add it to the router',
    'remove_from_master': 'Remove it from the master list and the routers',
    'adopt': 'Adopt it into the master list',
    'delete_from_device': 'Delete it from the router',
    'device_to_master': 'Set the router to the master value',
    'master_to_device': 'Take the router value into the master list',
    'remove_duplicates': 'Delete the duplicates',
    'reorder_device': 'Reorder the router',
    'remove': 'Remove it from the master list and the routers',
    'disable': 'Disable it in the master list and the routers',
}


def _what(rule: dict) -> str:
    mac, interface, action = key(rule)
    named = f' "{rule["comment"]}"' if rule['comment'] else ''
    return (
        f"{mac or 'any MAC'} on {interface or 'any interface'} "
        f'({action}){named}'
    )


def _finding(
    kind: str, device: str | None, rule: dict | None, detail: dict,
    description: str, options: list[str], default: str | None,
) -> dict:
    ident = json.dumps(
        [
            kind, device, key_str(key(rule)) if rule else '',
            rule['id'] if rule else '', detail,
        ], sort_keys=True,
    )
    return {
        'id': hashlib.sha1(ident.encode()).hexdigest()[:12],
        'type': kind, 'device': device,
        'rule': {f: rule[f] for f in FIELDS} if rule else None,
        'detail': detail, 'description': description,
        'options': [
            {'id': o, 'label': OPTION_LABELS.get(o, o)} for o in options
        ],
        'default': default,
    }


def _device_findings(
    master: list[dict], name: str, rules: list[dict],
) -> list[dict]:
    states, extras = status(master, rules)
    by_key: dict[tuple, list[dict]] = {}
    for r in rules:
        by_key.setdefault(key(r), []).append(r)
    found: list[dict] = []
    for m in master:
        state = states[m['id']]
        if state['state'] == 'missing':
            twin = next(
                (
                    e for e in extras
                    if (e['mac'], e['interface']) == (m['mac'], m['interface'])
                ), None,
            )
            if twin is None:
                found.append(
                    _finding(
                        'missing_on_device', name, m, {},
                        f'{name}: {_what(m)} is not on the router',
                        ['add_to_device', 'remove_from_master'],
                        'add_to_device',
                    ),
                )
                continue
            extras = [e for e in extras if e is not twin]
            found.append(
                _finding(
                    'action_differs', name, m,
                    {'rule': twin['id'], 'device_action': twin['action']},
                    f"{name}: {_what(m)} is {twin['action']} on the router",
                    ['device_to_master', 'master_to_device'], None,
                ),
            )
        elif state['state'] == 'differs':
            device_rule = by_key[key(m)][0]
            found.append(
                _finding(
                    'differs', name, m,
                    {
                        'rule': device_rule['id'],
                        'fields': {
                            f: {'master': m[f], 'device': device_rule[f]}
                            for f in state['fields']
                        },
                    },
                    f"{name}: {_what(m)} differs: " + '; '.join(
                        f'{f} master {m[f]!r}, router {device_rule[f]!r}'
                        for f in state['fields']
                    ),
                    ['device_to_master', 'master_to_device'],
                    'device_to_master',
                ),
            )
        elif state['state'] == 'duplicate':
            ids = [r['id'] for r in by_key[key(m)]]
            found.append(
                _finding(
                    'duplicate_on_device', name, m, {'ids': ids},
                    f'{name}: {_what(m)} is on the router {len(ids)} times',
                    ['remove_duplicates'], 'remove_duplicates',
                ),
            )
    found += [
        _finding(
            'extra_on_device', name, e, {},
            f'{name}: {_what(e)} is not in the master list',
            ['adopt', 'delete_from_device'], None,
        ) for e in extras
    ]
    if order_drift(master, rules):
        found.append(
            _finding(
                'order_drift', name, None, {},
                f'{name}: the rules are in another order than the master list',
                ['reorder_device'], 'reorder_device',
            ),
        )
    return found


def _master_findings(master: list[dict]) -> list[dict]:
    """shadowed, redundant (strict verdicts: accept is not default-accept)
    and contradiction, from evaluate() over every (mac, interface) of the
    list plus the '' of an unknown MAC / other interface."""
    numbered = [{**r, 'number': i} for i, r in enumerate(master)]
    macs = ['', *sorted({r['mac'] for r in master if r['mac']})]
    interfaces = [
        '', *sorted({r['interface'] for r in master if r['interface']}),
    ]
    points: dict[int, list[tuple[str, str]]] = {}
    for mac in macs:
        for interface in interfaces:
            index = evaluate(numbered, mac, interface)[1]
            if index is not None:
                points.setdefault(index, []).append((mac, interface))
    found: list[dict] = []
    for i, m in enumerate(master):
        if m['disabled']:
            continue
        rest = numbered[:i] + numbered[i + 1:]
        if i not in points:
            winner = evaluate(numbered, m['mac'], m['interface'])[1]
            kind = 'shadowed'
            text = f'is never used: {_what(master[winner])} wins'
        elif all(
            evaluate(rest, mac, interface)[0] == m['action']
            for mac, interface in points[i]
        ):
            kind, text = 'redundant', 'changes no verdict: other rules agree'
        else:
            continue
        found.append(
            _finding(
                kind, None, m, {}, f'{_what(m)} {text}',
                ['remove', 'disable'], None,
            ),
        )
    pairs: dict[tuple, list[dict]] = {}
    for m in master:
        pairs.setdefault((m['mac'], m['interface']), []).append(m)
    for first, *others in pairs.values():
        if not others:
            continue
        second = others[0]
        ids = [first['id'], second['id']]
        off = [r for r in (first, second) if r['disabled']]
        if len(off) == 2:
            text = (
                f'{_what(first)} and {_what(second)} are both disabled: '
                'neither fires'
            )
        else:
            winner = evaluate(numbered, first['mac'], first['interface'])[1]
            text = (
                f"{first['mac'] or 'any MAC'} on "
                f"{first['interface'] or 'any interface'} is both accepted "
                'and rejected' + (
                    f' ({_what(off[0])} is disabled)' if off else ''
                ) + f': {_what(master[winner])} wins'
            )
        found.append(
            _finding(
                'contradiction', None, first, {'ids': ids}, text,
                [f'keep:{i}' for i in ids], None,
            ),
        )
    return found


def findings(
    master: list[dict], acl: dict[str, list[dict]],
    views: dict[str, list[dict]] | None = None,
) -> list[dict]:
    """Every inconsistency: per device in `acl`, then inside the master.
    `views` is the master in each device's own vocabulary (network tokens
    replaced by its interface lists); a device without one sees `master`."""
    found = [
        *_device_findings((views or {}).get(name, master), name, rules)
        for name, rules in acl.items()
    ]
    return found + _master_findings(master)


def _remove_op(r: dict) -> dict:
    return {'op': 'remove', 'id': r['id']}


def _disable_op(r: dict) -> dict:
    return {'op': 'set', 'id': r['id'], 'fields': {'disabled': True}}


def resolve(
    master: list[dict], finding: dict, option: str, new_id: str,
    views: dict[str, list[dict]] | None = None,
) -> tuple[list[dict], Callable[[str, list[dict]], list[dict]]]:
    """(new master, ops_for(device name, its current rules)) for one option
    of a finding. ops_for is pure and returns [] for a device the fix has
    reached. `new_id` is the id of the master rule an adopt adds. The
    finding's rule is in its device's vocabulary when `views` is given; a
    rule that a fix reaches on every device is found by its master id in
    that device's view, and a device whose view lacks it is left alone."""
    kind, rule = finding['type'], finding['rule']
    detail, device = finding['detail'], finding['device']
    rid = rule['id'] if rule else None

    def on_device(make):
        return lambda name, current: make(current) if name == device else []

    def planned(op_kind, current):
        target = (views or {}).get(device, master)
        return [
            op for op in plan(current, merge_extras(target, current))
            if op['op'] == op_kind
        ]

    def replaced(**fields):
        return [{**m, **fields} if m['id'] == rid else m for m in master]

    def everywhere(target, op_of, wanted=lambda r: True):
        def ops_for(name, current):
            local = target if views is None else next(
                (m for m in views.get(name, []) if m['id'] == target['id']),
                None,
            )
            return [] if local is None else [
                op_of(r) for r in current
                if key(r) == key(local) and wanted(r)
            ]
        return ops_for

    def nothing(name, current):
        return []
    if option == 'remove_from_master':
        return (
            [m for m in master if m['id'] != rid],
            everywhere(rule, _remove_op),
        )
    if option == 'add_to_device':
        return master, on_device(
            lambda cur: [
                op for op in planned('add', cur)
                if key(op['rule']) == key(rule)
            ],
        )
    if option == 'adopt':
        adopted = {**rule, 'id': new_id, 'action': key(rule)[2]}
        new = list(master)
        new.insert(insert_index(master, adopted), adopted)
        return new, nothing
    if option == 'delete_from_device':
        return master, on_device(
            lambda cur: [_remove_op(r) for r in cur if r['id'] == rid],
        )
    if kind == 'differs' and option == 'device_to_master':
        return master, on_device(
            lambda cur: [
                op for op in planned('set', cur) if op['id'] == detail['rule']
            ],
        )
    if kind == 'differs':
        return replaced(
            **{f: v['device'] for f, v in detail['fields'].items()},
        ), nothing
    if option == 'device_to_master':
        return master, on_device(
            lambda cur: [
                {
                    'op': 'set', 'id': detail['rule'],
                    'fields': {'action': rule['action']},
                } for r in cur
                if r['id'] == detail['rule'] and key(r) != key(rule)
            ],
        )
    if option == 'master_to_device':
        return replaced(action=detail['device_action']), nothing
    if option == 'remove_duplicates':
        return master, on_device(
            lambda cur: [
                _remove_op(r)
                for r in [r for r in cur if key(r) == key(rule)][1:]
            ],
        )
    if option == 'reorder_device':
        return master, on_device(lambda cur: planned('move', cur))
    if option == 'disable':
        return replaced(disabled=True), everywhere(
            rule, _disable_op, lambda r: not r['disabled'],
        )
    if option == 'remove':
        return (
            [m for m in master if m['id'] != rid],
            everywhere(rule, _remove_op),
        )
    dropped = next(
        m for m in master
        if m['id'] in detail['ids'] and f"keep:{m['id']}" != option
    )
    return (
        [m for m in master if m is not dropped],
        everywhere(dropped, _remove_op),
    )


def fix_all(
    master: list[dict], found: list[dict],
    views: dict[str, list[dict]] | None = None,
) -> Callable[[str, list[dict]], list[dict]]:
    """ops_for for the safe fixes: add what is missing, set what differs,
    delete duplicates, move what drifts. Extras and action_differs pairs are
    left as they are."""
    skip: dict[str, set] = {}
    for f in found:
        if f['type'] == 'action_differs':
            skip.setdefault(f['device'], set()).add(key(f['rule']))

    def ops_for(name: str, current: list[dict]) -> list[dict]:
        return plan(
            current,
            merge_extras(
                (views or {}).get(name, master), current,
                frozenset(skip.get(name, ())),
            ),
            remove_extra=True,
        )
    return ops_for
