import json
import uuid
from datetime import datetime

from backend_libs import validators
from backend_libs.store import Store

INITIALISED = '_master_initialised'
FIELDS = ('id', 'mac', 'interface', 'action', 'comment', 'disabled')
CONFLICT_FIELDS = ('comment', 'disabled')


def key_of(rule: dict) -> tuple[str, str, str]:
    """The master key; a missing action means accept."""
    return (rule['mac'], rule['interface'], rule.get('action') or 'accept')


def key_str(key: tuple[str, str, str]) -> str:
    return '|'.join(key)


def validate(
    rules: list[dict], router_comments: bool = False, tokens: bool = False,
) -> None:
    """Raises ValueError, naming the rule key, for the first invalid rule.

    router_comments: comments were read from a router, which accepts any
    text, so only their type is checked.
    tokens: the interface may be a network token (`@3`), as in the master
    list; a router's rules never hold one."""
    ids: set[str] = set()
    keys: set[tuple[str, str, str]] = set()
    for r in rules:
        try:
            _validate_rule(r, router_comments, tokens)
            if r['id'] in ids or key_of(r) in keys:
                raise ValueError('duplicate rule')
        except ValueError as e:
            raise ValueError(f'{key_str(key_of(r))}: {e}') from e
        ids.add(r['id'])
        keys.add(key_of(r))


def _validate_rule(r: dict, router_comments: bool, tokens: bool) -> None:
    if r['mac'] and validators.mac(r['mac']) != r['mac']:
        raise ValueError(f"mac {r['mac']!r} is not in canonical form")
    check = validators.master_interface if tokens else validators.interface
    if check(r['interface']) != r['interface']:
        raise ValueError(f"interface {r['interface']!r} is not canonical")
    validators.action(r['action'])
    if router_comments:
        if not isinstance(r['comment'], str):
            raise ValueError('comment must be a string')
    else:
        validators.comment(r['comment'], allow_empty=True)
    if not isinstance(r['disabled'], bool):
        raise ValueError('disabled must be a boolean')


def load(store: Store) -> list[dict] | None:
    """The master rules in order, or None if never initialised."""
    if not store.get_setting(INITIALISED):
        return None
    return [
        {**{k: r[k] for k in FIELDS}, 'disabled': bool(r['disabled'])}
        for r in store.query('SELECT * FROM master_rules ORDER BY position')
    ]


def save(
    store: Store, rules: list[dict], router_comments: bool = False,
) -> None:
    """Replace the whole list. Not a route-level API: backend.save_master
    calls it in the same transaction as the snapshot."""
    validate(rules, router_comments, tokens=True)
    with store.transaction():
        store.execute('DELETE FROM master_rules')
        for position, r in enumerate(rules):
            store.execute(
                'INSERT INTO master_rules (id, position, mac, interface, '
                'action, comment, disabled) VALUES (?, ?, ?, ?, ?, ?, ?)',
                (
                    r['id'], position, r['mac'], r['interface'], r['action'],
                    r['comment'], int(r['disabled']),
                ),
            )
        store.set_setting(INITIALISED, True)


def record_origin(
    store: Store, rules: list[dict], base: dict, by_id: dict[str, dict],
) -> None:
    """Give every rule without an origin row one: `base` overridden by
    `by_id[rule id]`. Rules that have a row keep it, so an edit, a reorder
    or a rollback that restores a deleted id never rewrites provenance."""
    created = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    for r in rules:
        o = {**base, **by_id.get(r['id'], {})}
        sources = o.get('sources')
        store.execute(
            'INSERT INTO rule_origin (rule_id, created_at, kind, device, '
            'interface, rejected_at, sources) VALUES (?, ?, ?, ?, ?, ?, ?) '
            'ON CONFLICT (rule_id) DO NOTHING',
            (
                r['id'], created, o['kind'], o.get('device'),
                o.get('interface'), o.get('rejected_at'),
                None if sources is None else json.dumps(sources),
            ),
        )


def origins(store: Store, ids: list[str]) -> dict[str, dict]:
    """The origin rows of the given rule ids (those that have one)."""
    marks = ', '.join('?' * len(ids))
    return {
        r['rule_id']: {
            'created_at': r['created_at'], 'kind': r['kind'],
            'device': r['device'], 'interface': r['interface'],
            'rejected_at': r['rejected_at'],
            'sources': (
                None if r['sources'] is None else json.loads(r['sources'])
            ),
            'approx': bool(r['approx']),
        } for r in store.query(
            f'SELECT * FROM rule_origin WHERE rule_id IN ({marks})', tuple(
                ids,
            ),
        )
    }


def snapshot_payload(rules: list[dict] | None) -> dict | None:
    return None if rules is None else {'version': 1, 'rules': rules}


def merge_import(acl: dict[str, list[dict]], order: list[str]) -> dict:
    """Merge the devices' rules by key into a proposed master (no ids).

    Order: the first device's order; a rule only found on a later device
    goes after the rule that precedes it there (first place if none)."""
    merged: dict[tuple, dict] = {}
    sequence: list[tuple] = []
    duplicates: list[dict] = []
    for name in order:
        previous = None
        seen: dict[tuple, list[str]] = {}
        for r in acl[name]:
            key = key_of(r)
            seen.setdefault(key, []).append(r['id'])
            if len(seen[key]) > 1:
                continue
            if key not in merged:
                merged[key] = {
                    'mac': key[0], 'interface': key[1], 'action': key[2],
                    'values': {},
                }
                at = 0 if previous is None else sequence.index(previous) + 1
                sequence.insert(at, key)
            merged[key]['values'][name] = {
                'comment': r['comment'], 'disabled': r['disabled'],
            }
            previous = key
        duplicates += [
            {'device': name, 'key': key_str(k), 'ids': ids}
            for k, ids in seen.items() if len(ids) > 1
        ]
    rules: list[dict] = []
    conflicts: list[dict] = []
    for key in sequence:
        m = merged[key]
        first = next(iter(m['values'].values()))
        rules.append(
            {
                'mac': key[0], 'interface': key[1], 'action': key[2],
                'comment': first['comment'], 'disabled': first['disabled'],
                'sources': list(m['values']),
            },
        )
        for field in CONFLICT_FIELDS:
            values = {n: v[field] for n, v in m['values'].items()}
            if len(set(values.values())) > 1:
                conflicts.append(
                    {
                        'key': key_str(key), 'field': field,
                        'values': values, 'default': first[field],
                    },
                )
    pairs: dict[tuple, set[str]] = {}
    actions: dict[tuple, set[str]] = {}
    for mac, interface, action in sequence:
        pairs.setdefault((mac, interface), set()).update(
            merged[(mac, interface, action)]['values'],
        )
        actions.setdefault((mac, interface), set()).add(action)
    contradictions = [
        {'mac': p[0], 'interface': p[1], 'devices': sorted(devs)}
        for p, devs in pairs.items() if len(actions[p]) > 1
    ]
    return {
        'rules': rules, 'conflicts': conflicts,
        'contradictions': contradictions, 'duplicates': duplicates,
    }


def apply_choices(preview: dict, choices: object) -> list[dict] | None:
    """The final rules (with new ids), or None if a conflict has no choice.
    Raises ValueError if choices is not an object or a choice is not one of
    the values the devices have."""
    if not isinstance(choices, dict):
        raise ValueError('choices must be an object')
    rules = {
        key_str(key_of(r)): {
            'id': uuid.uuid4().hex,
            **{k: v for k, v in r.items() if k != 'sources'},
        } for r in preview['rules']
    }
    for c in preview['conflicts']:
        chosen = choices.get(c['key'])
        if not isinstance(chosen, dict) or c['field'] not in chosen:
            return None
        if not any(
            type(v) is type(chosen[c['field']]) and v == chosen[c['field']]
            for v in c['values'].values()
        ):
            raise ValueError(f"{c['key']}: {c['field']} is not a device value")
        rules[c['key']][c['field']] = chosen[c['field']]
    return list(rules.values())
