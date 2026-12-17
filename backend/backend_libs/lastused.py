"""When each ACL rule last let a device on or rejected one, from what the
refresh and the poller already read: the router's own `last-logged-in` of an
accept rule, and the rejection and connect log lines replayed through the
device's ACL. Pure over rules and log lines, except `save`, `refresh`,
`rej_bound` and `decorate`, which use the store. Nothing here talks to a
router."""
import re
from datetime import datetime
from datetime import timedelta

from backend_libs.aclrules import evaluate
from backend_libs.log import WINDOW_MINUTES
from backend_libs.master import key_of
from backend_libs.sightings import fmt
from backend_libs.sightings import MAC_RE
from backend_libs.store import Store

STATE = '_rule_use'  # str: settings key {device: {rej, since}}
FIELDS = ('last_used', 'last_used_kind', 'last_used_since')
# timedelta: a log time further ahead is a bad clock
FUTURE = timedelta(hours=24)
# ccr: `MAC@2.4GHz-hub-Lynx-1 rejected, forbidden by access-list`
# ax3: `MAC@5g-apx-lemons(mynet2g) connection rejected, forbidden by
#      access-list`
REJECT_RE = re.compile(
    rf'({MAC_RE})@([^\s(,]+)(?:\([^)]*\))? (?:connection )?rejected, '
    'forbidden by access-list',
)
Hit = tuple[str, str, str]  # (router time, MAC upper-case, AP interface)


def reject_hits(
    entries: list[tuple[datetime, str]], cursor: str | None, now: datetime,
) -> tuple[list[Hit], str | None]:
    """The reject lines at or after the cursor and not more than FUTURE
    ahead of `now`, and the new cursor (their newest time, else the old)."""
    hits: list[Hit] = []
    newest = cursor
    for when, message in entries:
        stamp = fmt(when)
        parsed = REJECT_RE.search(message)
        if (
            parsed is None or when > now + FUTURE or
            (cursor is not None and stamp < cursor)
        ):
            continue
        hits.append((stamp, parsed.group(1).upper(), parsed.group(2)))
        newest = max(newest or stamp, stamp)
    return hits, newest


def connect_hits(events: list[dict]) -> list[Hit]:
    """Every connect and roam; a roam's `ap` is already the destination."""
    return [
        (e['time'], e['mac'], e['ap']) for e in events
        if e['event'] != 'disconnected'
    ]


def native(rules: list[dict]) -> dict[str, str]:
    return {
        r['id']: r['last_logged_in'] for r in rules
        if r['action'] == 'accept' and r.get('last_logged_in')
    }


def credit(
    rules: list[dict], lists: dict[str, str], hits: list[Hit], action: str,
) -> dict[str, str]:
    """{rule id: newest time} of the hits whose first matching rule has
    `action`; a hit whose first match has the other action (or none) is
    stale against the current ACL and credits nothing."""
    found: dict[str, str] = {}
    for stamp, mac, interface in hits:
        verdict, index, _ = evaluate(rules, mac, interface, lists)
        if index is not None and verdict == action:
            rule_id = rules[index]['id']
            found[rule_id] = max(found.get(rule_id, ''), stamp)
    return found


def same_rule(row: dict, rule: dict) -> bool:
    return (row['mac'], row['interface'], row['action']) == key_of(rule)


def save(
    store: Store, device: str, rules: list[dict], found: dict[str, str],
    now: datetime,
) -> None:
    """Keep the newest time per rule, drop the rows of rules that are gone
    or were edited. Writes nothing when nothing changed."""
    limit = fmt(now + FUTURE)
    by_id = {r['id']: r for r in rules}
    with store.transaction():
        rows = {
            r['rule_id']: r for r in store.query(
                'SELECT * FROM rule_use WHERE device=?', (device,),
            )
        }
        for rule_id in [
            i for i, row in rows.items()
            if i not in by_id or not same_rule(row, by_id[i])
        ]:
            store.execute(
                'DELETE FROM rule_use WHERE device=? AND rule_id=?',
                (device, rule_id),
            )
            del rows[rule_id]
        for rule_id, stamp in found.items():
            old = rows.get(rule_id)
            if stamp > limit or (
                old is not None and stamp <= old['last_used']
            ):
                continue
            mac, interface, action = key_of(by_id[rule_id])
            store.execute(
                'INSERT OR REPLACE INTO rule_use (device, rule_id, mac, '
                'interface, action, last_used) VALUES (?, ?, ?, ?, ?, ?)',
                (device, rule_id, mac, interface, action, stamp),
            )


def refresh(
    store: Store, device: str, rules: list[dict], lists: dict[str, str],
    entries: list[tuple[datetime, str]], now: datetime,
) -> None:
    """One good refresh of one device: native times and rejections."""
    with store.transaction():
        state = store.get_setting(STATE) or {}
        mine = state.get(device) or {'rej': None, 'since': fmt(now)}
        hits, cursor = reject_hits(entries, mine['rej'], now)
        found = native(rules)
        for rule_id, stamp in credit(rules, lists, hits, 'reject').items():
            found[rule_id] = max(found.get(rule_id, ''), stamp)
        save(store, device, rules, found, now)
        new = {'rej': cursor, 'since': mine['since']}
        if state.get(device) != new:
            store.set_setting(STATE, {**state, device: new})


def rej_bound(store: Store, device: str, now: datetime) -> str | None:
    """The cursor for the router-side filter of the rejection log, kept at
    least WINDOW_MINUTES back so the candidate window stays complete. None
    reads the whole buffer."""
    cursor = (store.get_setting(STATE) or {}).get(device, {}).get('rej')
    if cursor is None:
        return None
    return min(cursor, fmt(now - timedelta(minutes=WINDOW_MINUTES)))


def decorate(store: Store, rules: list[dict]) -> list[dict]:
    """Copies of the rules with FIELDS; the time only when the stored row
    is still for the same (mac, interface, action)."""
    rows = {
        (r['device'], r['rule_id']): r
        for r in store.query('SELECT * FROM rule_use')
    }
    state = store.get_setting(STATE) or {}
    out = []
    for rule in rules:
        row = rows.get((rule['device'], rule['id']))
        used = row['last_used'] if row and same_rule(row, rule) else None
        out.append({
            **rule,
            'last_used': used,
            'last_used_kind': None if used is None else (
                'allowed' if rule['action'] == 'accept' else 'rejected'
            ),
            'last_used_since': state.get(rule['device'], {}).get('since'),
        })
    return out
