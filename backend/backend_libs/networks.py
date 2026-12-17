"""User-named networks across routers. A network is a name the user gave to
the interface list (what an ACL rule's `interface` names) that the routers
share; its members are `(device, list)` rows. VLAN ids, SSIDs and AP
interfaces are attributes of a list, shown to inform the user and used to
propose matches. A master rule says `@<network id>` instead of a list name;
`localize` turns the master into one router's own vocabulary before anything
is compared with that router. Pure over rows, except `load` and the writes
(SQLite, one transaction each). Nothing here talks to a router."""
import sqlite3

from backend_libs import insights
from backend_libs.sightings import text
from backend_libs.store import Store
from backend_libs.validators import IFACE_RE
from backend_libs.validators import NET_TOKEN_RE

MAX_NAME = 40  # int: longest network name
MAX_ID = 2 ** 63  # int: SQLite integers end below this
IGNORE = 'ignore'  # str: a member row with no network (`LAN`, not a rule list)
TABLES = ('ap', 'apcfg', 'dp')  # tables that tell the lists of a router


class NetError(Exception):
    """An error the API reports as `status` with the code as its text."""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status


def token(network: int) -> str:
    return f'@{network}'


def network_of(interface: str) -> int | None:
    """The network id of a token, None for a plain interface."""
    return int(interface[1:]) if NET_TOKEN_RE.fullmatch(interface) else None


def local_iface(interface: str, lists: dict[int, str]) -> str | None:
    """The interface as one router knows it: a plain one as it is, a token
    as the router's list of that network, None if it has none."""
    network = network_of(interface)
    return interface if network is None else lists.get(network)


def local_key(key: tuple | None, lists: dict[int, str]) -> tuple | None:
    """A master key in router vocabulary; None for no key or no network."""
    if key is None:
        return None
    interface = local_iface(key[1], lists)
    return None if interface is None else (key[0], interface, key[2])


def localize(rules: list[dict], lists: dict[int, str]) -> list[dict]:
    """The master in one router's vocabulary: ids are kept, a rule whose
    network the router lacks is dropped.
    ponytail: on a duplicate local key (master `guests` and `@3` for the
    same MAC and action) the first rule wins."""
    out: list[dict] = []
    seen: set[tuple] = set()
    for r in rules:
        interface = local_iface(r['interface'], lists)
        if interface is None:
            continue
        local = {**r, 'interface': interface}
        key = (local['mac'], interface, local['action'])
        if key not in seen:
            seen.add(key)
            out.append(local)
    return out


def twin_pairs(
    rules: list[dict], by_device: dict[str, dict[int, str]],
) -> set[tuple[str, frozenset[str]]]:
    """(router, pair of master rule ids) for rules that are the same rule on
    that router (a plain `guests` rule and the token of the network whose
    list there is `guests`); `localize` keeps only one of each pair. Pairs
    are per router: the same two rules twinned on r2 are a new pair on r1."""
    out: set[tuple[str, frozenset[str]]] = set()
    for device, lists in by_device.items():
        seen: dict[tuple, str] = {}
        for r in rules:
            key = local_key((r['mac'], r['interface'], r['action']), lists)
            if key is None:
                continue
            if key in seen:
                out.add((device, frozenset((seen[key], r['id']))))
            seen.setdefault(key, r['id'])
    return out


def globalize(interface: str, lists: dict[int, str]) -> str:
    """`@id` if `interface` is the list of a network on that router."""
    return next(
        (token(n) for n, name in sorted(lists.items()) if name == interface),
        interface,
    )


def discover(
    tables: dict[str, list[dict]] | None, rules: list[dict] | None,
    labels: dict[int, str],
) -> dict | None:
    """{lists, unlisted} of one router, or None if its `ap`, `apcfg` or `dp`
    table was never read. A list is named by a datapath (with its VLAN, and
    the SSIDs and AP interfaces that use it) or only by an ACL rule of the
    router (no VLAN or SSID: no datapath fills it). `unlisted` are the VLANs
    of a datapath that has no interface list. `label` is the router's own
    comment of the first VLAN (`IOT VLAN` -> `IOT`), else the topology's."""
    if tables is None or any(t not in tables for t in TABLES):
        return None
    found: dict[str, dict] = {}

    def entry(name: str) -> dict:
        return found.setdefault(
            name, {'vlan_ids': set(), 'ssids': set(), 'interfaces': set()},
        )
    records = insights.ap_records(tables)
    bare: dict[int, set[str]] = {}
    for ap, r in records.items():
        ssids = {r['ssid']} if r['ssid'] else set()
        if r['list']:
            e = entry(r['list'])
            e['interfaces'].add(ap)
            e['ssids'] |= ssids
            if r['vlan_id'] is not None:
                e['vlan_ids'].add(r['vlan_id'])
        elif r['vlan_id'] is not None:
            bare.setdefault(r['vlan_id'], set()).update(ssids)
    for dp in tables['dp']:
        vid = insights.vlan_id(dp.get('vlan-id'))
        if name := text(dp.get('interface-list')):
            entry(name)['vlan_ids'].update([] if vid is None else [vid])
        elif vid is not None:
            bare.setdefault(vid, set())
    for rule in rules or []:
        if rule['interface'] and rule['interface'] not in records:
            entry(rule['interface'])
    own = {
        v: c for r in tables.get('vlan', [])
        if (v := insights.vlan_id(r.get('vlan-id'))) is not None
        and (c := text(r.get('comment')))
    }
    listed = {*e['vlan_ids'] for e in found.values()}
    items = []
    for name in sorted(found, key=str.casefold):
        vids = sorted(found[name]['vlan_ids'])
        items.append(
            {
                'list': name, 'usable': bool(IFACE_RE.fullmatch(name)),
                'vlan_ids': vids,
                'ssids': sorted(found[name]['ssids']),
                'interfaces': sorted(found[name]['interfaces']),
                'label': vids and (
                    insights.vlan_label(own.get(vids[0]))
                    or labels.get(vids[0])
                ) or None,
            },
        )
    return {
        'lists': items,
        'unlisted': [
            {'vlan_id': v, 'ssids': sorted(s)}
            for v, s in sorted(bare.items()) if v not in listed
        ],
    }


def norm(value: object) -> str:
    """`IOT VLAN` and `iot` give the same name."""
    return (insights.vlan_label(value) or '').casefold()


def item_names(item: dict) -> set[str]:
    return {n for n in (norm(item['list']), norm(item['label'])) if n}


def propose(
    found: dict[str, dict | None], order: list[str], nets: list[dict],
    members: list[dict],
) -> list[dict]:
    """A proposal for every discovered list that has no member row: match
    the networks that the device is not yet in by the same VLAN id, else
    the same SSID, else the same normalised name. More than one network
    hit is `ambiguous` (no network proposed); no hit proposes a new network
    named by the label, else the list. Devices in config order: a list
    proposed for an earlier device is matched like a stored network, so the
    same list on two routers becomes one proposed network. A device whose
    lists are unknown (None) gets none."""
    have = {(m['device'], m['list']) for m in members}
    pool: dict[int, dict] = {}
    for n in nets:
        pool[n['id']] = {
            'ref': n['id'], 'name': n['name'], 'vlans': set(),
            'ssids': set(), 'names': {norm(n['name'])} - {''},
            'taken': set(),
        }
    items = {
        (dev, i['list']): i for dev, f in found.items()
        for i in (f or {'lists': []})['lists']
    }
    sigs = list(pool.values())

    def absorb(sig: dict, device: str, item: dict) -> None:
        sig['taken'].add(device)
        sig['vlans'] |= set(item['vlan_ids'])
        sig['ssids'] |= set(item['ssids'])
        sig['names'] |= item_names(item)
    for m in members:
        if m['network'] is not None:
            absorb(
                pool[m['network']], m['device'], items.get(
                    (m['device'], m['list']),
                    {
                        'list': m['list'], 'vlan_ids': (), 'ssids': (),
                        'label': None,
                    },
                ),
            )
    out: list[dict] = []
    for dev in order:
        for item in (found.get(dev) or {'lists': []})['lists']:
            if not item['usable'] or (dev, item['list']) in have:
                continue
            hits = [
                (sig, reason) for sig in sigs
                if dev not in sig['taken'] and (
                    reason := (
                        'same_vlan' if sig['vlans'] & set(item['vlan_ids'])
                        else 'same_ssid' if sig['ssids'] & set(item['ssids'])
                        else 'same_name' if sig['names'] & item_names(item)
                        else None
                    )
                )
            ]
            proposal = {
                'device': dev, 'list': item['list'],
                'vlan_ids': item['vlan_ids'], 'ssids': item['ssids'],
                'label': item['label'], 'candidates': [],
            }
            if len(hits) > 1:
                out.append(
                    {
                        **proposal, 'reason': 'ambiguous', 'network': None,
                        'candidates': [
                            {'network': s['ref'], 'reason': r}
                            for s, r in hits
                        ],
                    },
                )
                continue
            if hits:
                sig, reason = hits[0]
            else:
                name = item['label'] or item['list']
                if name.casefold() in {s['name'].casefold() for s in sigs}:
                    name = f"{name} ({dev} {item['list']})"
                name = name[:MAX_NAME]
                sig = {
                    'ref': {'new': name}, 'name': name, 'vlans': set(),
                    'ssids': set(), 'names': set(), 'taken': set(),
                }
                sigs.append(sig)
                reason = 'new'
            absorb(sig, dev, item)
            out.append({**proposal, 'reason': reason, 'network': sig['ref']})
    return out


def load(store: Store) -> tuple[list[dict], list[dict]]:
    """(networks, members), both in a fixed order."""
    return (
        [
            {'id': r['id'], 'name': r['name']} for r in store.query(
                'SELECT id, name FROM networks ORDER BY id',
            )
        ],
        [
            {
                'device': r['device'], 'list': r['list'],
                'network': r['network'],
            } for r in store.query(
                'SELECT device, list, network FROM network_members '
                'ORDER BY device, list',
            )
        ],
    )


def links(rules: list[dict], members: list[dict]) -> list[tuple[dict, int]]:
    """(master rule, network) for every rule whose plain interface is the
    list of exactly one network on some router: it can become a token."""
    owners: dict[str, set[int]] = {}
    for m in members:
        if m['network'] is not None:
            owners.setdefault(m['list'], set()).add(m['network'])
    return [
        (r, next(iter(owners[r['interface']]))) for r in rules
        if r['interface'] and network_of(r['interface']) is None
        and len(owners.get(r['interface'], ())) == 1
    ]


def lists(members: list[dict]) -> dict[str, dict[int, str]]:
    """{device: {network id: its list}} of the confirmed members."""
    out: dict[str, dict[int, str]] = {}
    for m in members:
        if m['network'] is not None:
            out.setdefault(m['device'], {})[m['network']] = m['list']
    return out


def vlan_names(
    found: dict[str, dict | None], nets: list[dict], members: list[dict],
) -> dict[tuple[str, int], str]:
    """(device, VLAN id) -> name of the network whose list on that router
    carries the VLAN id. A lease or AP knows a VLAN, not a list.
    ponytail: if several lists carry one VLAN id, the first by list name
    wins."""
    names = {n['id']: n['name'] for n in nets}
    out: dict[tuple[str, int], str] = {}
    for m in sorted(
        members, key=lambda m: (m['device'], m['list'].casefold()),
    ):
        item = next(
            (
                i for i in (found.get(m['device']) or {'lists': []})['lists']
                if i['list'] == m['list']
            ), None,
        )
        if m['network'] is not None and item is not None:
            for vid in item['vlan_ids']:
                out.setdefault((m['device'], vid), names[m['network']])
    return out


def clean_name(value: object) -> str:
    if not isinstance(value, str):
        raise NetError(400, 'network_name_invalid')
    name = value.strip()
    if not 1 <= len(name) <= MAX_NAME or not name.isprintable():
        raise NetError(400, 'network_name_invalid')
    return name


def check_name(store: Store, value: object, exclude: int | None = None) -> str:
    """The trimmed name; 1..40 printable characters, unique ignoring case
    (SQLite's NOCASE folds ASCII only, and names may be Czech)."""
    name = clean_name(value)
    if any(
        r['id'] != exclude and r['name'].casefold() == name.casefold()
        for r in store.query('SELECT id, name FROM networks')
    ):
        raise NetError(400, 'network_name_taken')
    return name


def require(store: Store, network: object) -> int:
    if (
        not isinstance(network, int) or isinstance(network, bool)
        or not 0 < network < MAX_ID
        or not store.query('SELECT 1 FROM networks WHERE id=?', (network,))
    ):
        raise NetError(404, 'network_not_found')
    return network


def insert(store: Store, name: str) -> int:
    with store.transaction():
        cursor = store.conn.execute(
            'INSERT INTO networks (name) VALUES (?)', (name,),
        )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def create(store: Store, value: object) -> int:
    with store.transaction():
        return insert(store, check_name(store, value))


def rename(store: Store, network: object, value: object) -> None:
    with store.transaction():
        nid = require(store, network)
        store.execute(
            'UPDATE networks SET name=? WHERE id=?',
            (check_name(store, value, nid), nid),
        )


def delete(store: Store, network: object) -> None:
    """Its members go back to pending (ON DELETE CASCADE)."""
    with store.transaction():
        store.execute(
            'DELETE FROM networks WHERE id=?', (
                require(
                    store, network,
                ),
            ),
        )


def delete_member(store: Store, device: object, name: object) -> None:
    if not isinstance(device, str) or not isinstance(name, str):
        raise NetError(404, 'member_not_found')
    if not store.execute(
        'DELETE FROM network_members WHERE device=? AND list=?',
        (device, name),
    ):
        raise NetError(404, 'member_not_found')


def confirm(store: Store, items: object, found: dict[str, dict | None]):
    """Store the members: each item is {device, list, network}, network an
    id, {"new": name} or "ignore". Two items with one new name create one
    network. All or nothing; a device with two lists in one network is 409."""
    if not isinstance(items, list) or not all(
        isinstance(i, dict) for i in items
    ):
        raise NetError(400, 'items')
    try:
        with store.transaction():
            created: dict[str, int] = {}
            rows = []
            for i in items:
                device, name = i.get('device'), i.get('list')
                if not isinstance(device, str) or device not in found:
                    raise NetError(404, 'device_not_found')
                item = next(
                    (
                        x for x in (found[device] or {'lists': []})['lists']
                        if x['list'] == name
                    ), None,
                )
                if item is None:
                    raise NetError(404, 'list_not_found')
                if not item['usable']:
                    raise NetError(400, 'list_invalid')
                rows.append(
                    (device, name, target(store, i.get('network'), created)),
                )
            for row in rows:
                store.execute(
                    'INSERT INTO network_members (device, list, network) '
                    'VALUES (?, ?, ?) ON CONFLICT (device, list) '
                    'DO UPDATE SET network=excluded.network', row,
                )
    except sqlite3.IntegrityError as e:
        raise NetError(409, 'network_taken_on_device') from e


def target(store: Store, value: object, created: dict[str, int]) -> int | None:
    if value == IGNORE:
        return None
    if not isinstance(value, dict):
        return require(store, value)
    name = clean_name(value.get('new'))
    if name.casefold() not in created:
        created[name.casefold()] = insert(store, check_name(store, name))
    return created[name.casefold()]
