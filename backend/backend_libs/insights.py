"""What the Candidates page tells about a MAC: the vendor from the offline
IEEE registry, the private-MAC flag, a one-line device guess, the network
of the rejecting interface and of the DHCP lease, and the history of the
MAC. Pure over router rows held in memory, except `load_oui` (a file) and
`history_facts` (SQLite, a fixed number of statements)."""
import json
import pathlib
import re
from collections.abc import Callable
from datetime import datetime
from datetime import timedelta
from typing import Any
from typing import NamedTuple
from typing import TypeVar

from backend_libs import validators
from backend_libs.history import History
from backend_libs.logger import Logger
from backend_libs.sightings import clean_mac
from backend_libs.sightings import duration
from backend_libs.sightings import fmt
from backend_libs.sightings import text
from backend_libs.store import Store

OUI_PREFIX_LENGTHS = (9, 7, 6)  # tuple[int, ...]: hex digits, longest first
HEX_RE = re.compile(r'[0-9A-F]+')
LOCAL_BIT = 0x02  # int: locally administered bit of the first octet

# (field, case-insensitive regex, text); the first match wins.
GUESS_RULES: list[tuple[str, re.Pattern[str], str]] = [
    (field, re.compile(pattern, re.I), label) for field, pattern, label in (
        ('hostname', r'iphone', 'Apple iPhone'),
        ('hostname', r'ipad', 'Apple iPad'),
        ('hostname', r'macbook|imac|mac-?mini', 'Apple Mac'),
        ('hostname', r'apple-?tv|homepod', 'Apple TV / HomePod'),
        (
            'hostname', r'^(android|galaxy|sm-|pixel|redmi|oneplus)',
            'Android phone or tablet',
        ),
        ('hostname', r'^(desktop|laptop)-', 'Windows PC'),
        (
            'hostname', r'^(esp[_-]|esp32|esp8266)',
            'ESP-based IoT device',
        ),
        ('hostname', r'^shelly', 'Shelly smart relay/plug'),
        ('hostname', r'^tasmota', 'Tasmota IoT device'),
        ('hostname', r'^(npi|hp)[0-9a-f]{6}', 'HP printer'),
        ('hostname', r'^br[wn][0-9a-f]{12}', 'Brother printer'),
        (
            'hostname', r'chromecast|google-?home|^nest',
            'Google Cast / Nest device',
        ),
        ('hostname', r'lgwebostv|^\[tv\]', 'Smart TV'),
        ('hostname', r'raspberrypi', 'Raspberry Pi'),
        ('class_id', r'^android-dhcp', 'Android device'),
        ('class_id', r'^msft', 'Windows PC'),
        ('class_id', r'^dhcpcd', 'Linux or Android device'),
        (
            'class_id', r'^udhcp',
            'embedded Linux (IoT, camera, router)',
        ),
        ('class_id', r'laserjet|officejet|deskjet', 'HP printer'),
        ('vendor', r'espressif', 'IoT device (Espressif Wi-Fi chip)'),
        ('vendor', r'tuya|allterco|shelly|itead|signify', 'smart-home device'),
        ('vendor', r'^apple', 'Apple device'),
        ('vendor', r'raspberry pi', 'Raspberry Pi'),
        (
            'vendor',
            r'hewlett packard|brother|canon|seiko epson|kyocera|xerox|lexmark',
            'printer or office device',
        ),
        (
            'vendor',
            r'intel corp|realtek|liteon|azurewave|hon hai|murata|mediatek',
            'PC/laptop or device with a generic Wi-Fi module',
        ),
    )
]
LIST_DECISIONS = 5  # int: past accept/reject actions listed per MAC
MAX_PEERS = 5  # int: other MACs with the same hostname listed per MAC
BASE_KEYS = (
    'mac', 'interface', 'detail', 'timestamp', 'device', 'comment',
)  # tuple[str, ...]: the candidate fields enrich() never changes
VLAN_WORD_RE = re.compile(r'\bvlans?\b', re.I)
DECISION_RE = re.compile(r'(accept|reject) \S+')
YES = ('yes', 'true')  # tuple[str, ...]: RouterOS spellings of true
NO = ('no', 'false')  # tuple[str, ...]: RouterOS spellings of false
REGISTRY_NAME = 'IEEE Registration Authority'  # str: the IEEE's own blocks
PRIVATE_MAC_GUESS = 'phone, tablet or laptop using a private MAC'  # str


def load_oui(path: pathlib.Path, logger: Logger) -> dict[str, str]:
    """prefix -> organization from oui.tsv. A missing, unreadable or empty
    file gives {} and one error log; a bad line is skipped."""
    table: dict[str, str] = {}
    try:
        lines = path.read_text(encoding='utf-8-sig').splitlines()
    except (OSError, UnicodeDecodeError) as e:
        lines = []
        logger.log('error', 'insights', f'vendor list unreadable: {e!r}')
    for line in lines:
        prefix, _, name = line.partition('\t')
        if (
            len(prefix) in OUI_PREFIX_LENGTHS and HEX_RE.fullmatch(prefix)
            and name.strip()
        ):
            table[prefix] = name.strip()
    if lines and not table:
        logger.log('error', 'insights', f'no vendors in {path}')
    return table


def hex12(mac: object) -> str | None:
    try:
        return validators.mac(mac).replace(':', '')
    except ValueError:
        return None


def vendor(table: dict[str, str], mac: object) -> str | None:
    """The registered organization; the longest matching prefix wins,
    because an MA-M or MA-S block lies inside an MA-L block that belongs to
    the registry itself. None for a private MAC, an invalid MAC or an
    unknown prefix or a block the registry holds itself (nobody has
    registered it, so it names no vendor)."""
    digits = hex12(mac)
    if digits is None or randomized(mac):
        return None
    name = next(
        (
            table[p] for n in OUI_PREFIX_LENGTHS
            if (p := digits[:n]) in table
        ), None,
    )
    return None if name == REGISTRY_NAME else name


def randomized(mac: object) -> bool:
    """True when the locally administered bit is set: the device invented
    this address, so its prefix names no vendor.
    ponytail: an IEEE CID/SLAP address also sets the bit; rare for Wi-Fi
    stations, so it is shown as private too."""
    digits = hex12(mac)
    return digits is not None and bool(int(digits[:2], 16) & LOCAL_BIT)


def guess(
    vendor_name: str | None, hostname: str | None, class_id: str | None,
    private: bool,
) -> str | None:
    """A one-line device class from a fixed rule table, or None."""
    values = {
        'hostname': hostname, 'class_id': class_id, 'vendor': vendor_name,
    }
    for field, pattern, label in GUESS_RULES:
        value = values[field]
        if value and pattern.search(value):
            return label
    return PRIVATE_MAC_GUESS if private else None


class Topo(NamedTuple):
    # device -> tag -> name -> row, as read by Device.refresh
    tables: dict[str, dict[str, dict[str, dict]]]
    labels: dict[int, str]  # vlan-id -> label
    order: list[str]  # device names in config order
    # (device, vlan-id) -> name of the user's network, which wins over the
    # router label
    names: dict[tuple[str, int], str] = {}


EMPTY_TOPO = Topo({}, {}, [])


def vlan_id(value: object) -> int | None:
    """A VLAN id as RouterOS sends it: a number or digits in text."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and value.isascii() and value.isdigit():
        return int(value)
    return None


def vlan_label(comment: object) -> str | None:
    """`IOT VLAN` -> `IOT`, `private` -> `private`; None if nothing is
    left."""
    if not isinstance(comment, str):
        return None
    words = ' '.join(VLAN_WORD_RE.sub('', comment).split())
    return words.strip(' -_:,;') or None


def topology(
    net_rows: dict[str, dict[str, list[dict]]], order: list[str],
    named: dict[tuple[str, int], str] | None = None,
) -> Topo:
    """Index the network rows and label every VLAN id. The label is the
    comment of the VLAN interface that a DHCP server of the same router
    serves (that router is the authority on the network's name); else the
    first router in config order with a comment for that id.
    ponytail: first router wins on a conflict, no per-id override."""
    tables = {
        dev: {
            tag: {n: r for r in rows if (n := text(r.get('name')))}
            for tag, rows in net_rows.get(dev, {}).items()
        } for dev in order
    }
    served: dict[int, str] = {}
    other: dict[int, str] = {}
    for dev in order:
        tags = tables[dev]
        names = {
            text(r.get('interface')) for r in tags.get('dhcp', {}).values()
        }
        for name, vlan in tags.get('vlan', {}).items():
            vid, label = vlan_id(vlan.get('vlan-id')), vlan_label(
                vlan.get('comment'),
            )
            if vid is not None and label is not None:
                (served if name in names else other).setdefault(vid, label)
    return Topo(tables, {**other, **served}, order, named or {})


def datapath_vlan(row: dict | None, datapaths: dict[str, dict]) -> int | None:
    """The VLAN of an interface or configuration row: its inline
    `datapath.vlan-id`, else that of the datapath it names."""
    if row is None:
        return None
    inline = vlan_id(row.get('datapath.vlan-id'))
    if inline is not None:
        return inline
    datapath = datapaths.get(text(row.get('datapath')) or '')
    return None if datapath is None else vlan_id(datapath.get('vlan-id'))


def ap_records(tables: dict[str, list[dict]]) -> dict[str, dict]:
    """AP interface -> {list, vlan_id, ssid} of one device. The
    datapath is the interface's, else its configuration's; the interface
    list is the datapath's `interface-list` (how RouterOS fills the dynamic
    list members; static members are not resolved); the VLAN is that of the
    interface, else of its configuration."""
    def by_name(tag: str) -> dict[str, dict]:
        return {
            n: r for r in tables.get(tag, []) if (n := text(r.get('name')))
        }
    configs, datapaths = by_name('apcfg'), by_name('dp')
    found = {}
    for name, ap in by_name('ap').items():
        config = configs.get(text(ap.get('configuration')) or '', {})
        datapath = text(ap.get('datapath')) or text(config.get('datapath'))
        listed = datapaths.get(datapath or '', {}).get('interface-list')
        vid = datapath_vlan(ap, datapaths)
        if vid is None:
            vid = datapath_vlan(config, datapaths)
        found[name] = {
            'list': text(listed) or None,
            'vlan_id': vid, 'ssid': text(config.get('ssid')),
        }
    return found


def interface_lists(tables: dict[str, list[dict]]) -> dict[str, str]:
    """AP interface -> interface list of one device."""
    return {
        ap: r['list'] for ap, r in ap_records(tables).items() if r['list']
    }


def ap_network(topo: Topo, device: str | None, interface: str | None):
    """{vlan_id, label, ssid} of an AP interface on a device: the interface,
    else its configuration, gives the datapath and so the VLAN. None when
    nothing resolves. A master interface and a bridge `pvid` are not read
    (router tables show `pvid=1` on `wifi131-*`).
    ponytail: rebuilt per payload from a few dozen rows, no cache."""
    tags = topo.tables.get(device or '', {})
    ap = tags.get('ap', {}).get(interface or '')
    if ap is None:
        return None
    config = tags.get('apcfg', {}).get(text(ap.get('configuration')) or '')
    datapaths = tags.get('dp', {})
    vid = datapath_vlan(ap, datapaths)
    if vid is None:
        vid = datapath_vlan(config, datapaths)
    if vid is None:
        return None
    return {
        'vlan_id': vid,
        'label': topo.names.get((device or '', vid)) or topo.labels.get(vid),
        'ssid': text(config.get('ssid')) if config else None,
    }


def server_network(
    topo: Topo, server: str | None, device: str | None = None,
):
    """{vlan_id, label, ssid: None} of a DHCP server: its interface is a
    VLAN interface. A server that serves no VLAN gives a null vlan_id and
    label; an unknown server gives None. Without a device, the first router
    in config order that has the server."""
    for dev in [device] if device else topo.order:
        tags = topo.tables.get(dev, {})
        dhcp = tags.get('dhcp', {}).get(server or '')
        if dhcp is None:
            continue
        vlan = tags.get('vlan', {}).get(text(dhcp.get('interface')) or '')
        vid = None if vlan is None else vlan_id(vlan.get('vlan-id'))
        return {
            'vlan_id': vid,
            'label': (
                topo.names.get((dev, vid)) or topo.labels.get(vid)
            ) if vid else None,
            'ssid': None,
        }
    return None


def flag(value: object) -> bool | None:
    """A RouterOS boolean (JSON or yes/no text), or None if it is neither."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.lower() in YES + NO:
        return value.lower() in YES
    return None


def seen_at(last_seen: object, now: datetime) -> str | None:
    """When a lease was last used, from its `last-seen` age; None for
    `never`, junk or an age that does not fit a date."""
    age = duration(last_seen)
    if age is None:
        return None
    try:
        return fmt(now - timedelta(seconds=age))
    except OverflowError:
        return None


def lease_rows(rows: list[dict], device: str, now: datetime) -> list[dict]:
    """The live DHCP leases of one router, one dict per valid MAC. Unlike
    the sightings, a lease that was never used is kept: a static lease
    prepared for a new device is a lease defined for it."""
    found = []
    for r in rows:
        mac = clean_mac(r.get('mac-address'))
        if mac is None:
            continue
        dynamic = flag(r.get('dynamic'))
        found.append(
            {
                'mac': mac, 'device': device, 'ip': text(r.get('address')),
                'hostname': text(r.get('host-name')),
                'server': text(r.get('server')),
                'status': text(r.get('status')),
                'class_id': text(r.get('class-id')),
                'comment': text(r.get('comment')),
                'kind': 'unknown' if dynamic is None
                else 'dynamic' if dynamic else 'static',
                'seen': seen_at(r.get('last-seen'), now),
            },
        )
    return found


def pick_lease(leases: list[dict]) -> dict | None:
    """One lease of a MAC (given in config order): a bound one first, then
    the most recently used, then the first router."""
    ordered = sorted(
        leases, key=lambda lease: lease['seen'] or '', reverse=True,
    )
    ordered.sort(key=lambda lease: lease['status'] != 'bound')
    return ordered[0] if ordered else None


def history_facts(
    store: Store, history: History, macs: list[str],
    live_hostnames: dict[str, str | None],
) -> dict[str, Any]:
    """What SQLite knows about the MACs, in four statements however many
    there are: sightings, session counts, the snapshot summaries and the
    MACs that share a hostname (the live lease's, else the sighting's)."""
    wanted = json.dumps(macs)
    sightings = {
        r['mac']: dict(r) for r in store.query(
            'SELECT * FROM sightings WHERE mac IN '
            '(SELECT value FROM json_each(?))', (wanted,),
        )
    }
    sessions = {
        r['mac']: r['n'] for r in store.query(
            'SELECT mac, count(*) AS n FROM sessions WHERE mac IN '
            '(SELECT value FROM json_each(?)) GROUP BY mac', (wanted,),
        )
    }
    decisions = history.triggers()
    names = {
        mac: live_hostnames.get(mac) or sightings.get(mac, {}).get('hostname')
        for mac in macs
    }
    sharing: dict[str, list[str]] = {}
    for r in store.query(
        'SELECT mac, hostname FROM sightings WHERE lower(hostname) IN '
        '(SELECT lower(value) FROM json_each(?))',
        (json.dumps(sorted({n for n in names.values() if n})),),
    ):
        sharing.setdefault(r['hostname'].casefold(), []).append(r['mac'])
    return {
        'sightings': sightings, 'sessions': sessions, 'decisions': decisions,
        'peers': {
            mac: sorted(
                m for m in sharing.get(name.casefold(), []) if m != mac
            )[:MAX_PEERS] for mac, name in names.items() if name
        },
    }


class Ctx(NamedTuple):
    store: Store
    history: History
    oui: dict[str, str]
    net_rows: dict[str, dict[str, list[dict]]]
    leases_now: dict[str, list[dict] | None]  # None: that read failed
    order: list[str]  # device names in config order
    logger: Logger
    names: dict[tuple[str, int], str] = {}  # as Topo.names


T = TypeVar('T')
LEASE_KEYS = (
    'ip', 'hostname', 'server', 'status', 'kind', 'class_id', 'comment',
    'seen', 'device',
)  # tuple[str, ...]: the live lease fields sent to the UI


def guarded(ctx: Ctx, what: str, source: Callable[[], T], default: T) -> T:
    """One source of insights: if it fails the field is empty and the rest
    still shows."""
    try:
        return source()
    except Exception as e:
        ctx.logger.log('error', 'insights', f'{what} failed: {e!r}')
        return default


def lease_index(ctx: Ctx) -> tuple[dict[str, list[dict]], bool]:
    """The live leases by MAC (config order), and whether a router's lease
    read is missing."""
    by_mac: dict[str, list[dict]] = {}
    for dev in ctx.order:
        for lease in ctx.leases_now.get(dev) or []:
            by_mac.setdefault(lease['mac'], []).append(lease)
    return by_mac, any(ctx.leases_now.get(d) is None for d in ctx.order)


def history_view(mac: str, facts: dict | None, topo: Topo) -> dict | None:
    if facts is None:
        return None
    s = facts['sightings'].get(mac, {})
    mine = [d for d in facts['decisions'] if mac in d['summary']]
    sessions = facts['sessions'].get(mac, 0)
    return {
        'seen_before': bool(s or sessions or mine),
        'first_seen': s.get('first_seen'), 'last_seen': s.get('last_seen'),
        'last_device': s.get('device'), 'last_ap': s.get('ap'),
        'last_ssid': s.get('ssid'), 'last_signal': s.get('signal'),
        'last_network': ap_network(topo, s.get('device'), s.get('ap')),
        'sessions': sessions,
        'past_lease': {
            'ip': s['ip'], 'hostname': s['hostname'],
            'server': s['lease_server'], 'class_id': s['class_id'],
            'seen': s['lease_seen'],
            'network': server_network(topo, s['lease_server']),
        } if s.get('lease_seen') else None,
        'decisions': mine[:LIST_DECISIONS],
        'last_decision': next(
            (
                {'action': m.group(1), 'time': d['time']} for d in mine
                if (m := DECISION_RE.fullmatch(d['summary']))
            ), None,
        ),
    }


def enrich(cands: list[dict], ctx: Ctx) -> list[dict]:
    """The candidates with `network`, `lease`, `lease_state`, `history` and
    `device_info` added; the other fields are untouched. Every source
    fails on its own."""
    if not cands:
        return []
    topo = guarded(
        ctx, 'network topology',
        lambda: topology(ctx.net_rows, ctx.order, ctx.names), EMPTY_TOPO,
    )
    no_leases: tuple[dict[str, list[dict]], bool] = ({}, True)
    by_mac, unknown = guarded(
        ctx, 'lease lookup', lambda: lease_index(ctx), no_leases,
    )
    macs = [c['mac'] for c in cands]
    leases = {mac: pick_lease(by_mac.get(mac, [])) for mac in macs}
    facts = guarded(
        ctx, 'history',
        lambda: history_facts(
            ctx.store, ctx.history, macs,
            {
                m: lease['hostname'] if lease else None
                for m, lease in leases.items()
            },
        ), None,
    )
    out = []
    for c in cands:
        mac, lease = c['mac'], leases[c['mac']]
        s = facts['sightings'].get(mac, {}) if facts else {}
        hostname = (lease and lease['hostname']) or s.get('hostname')
        class_id = (lease and lease['class_id']) or s.get('class_id')
        name = vendor(ctx.oui, mac)
        private = randomized(mac)
        out.append(
            {
                **c,
                'network': ap_network(
                    topo, c.get('device'), c.get('interface'),
                ),
                'lease': lease and {
                    **{k: lease[k] for k in LEASE_KEYS},
                    'network': server_network(
                        topo, lease['server'], lease['device'],
                    ),
                },
                'lease_state': 'found' if lease
                else 'unknown' if unknown else 'none',
                'history': history_view(mac, facts, topo),
                'device_info': {
                    'vendor': name, 'randomized': private,
                    'hostname': hostname or None,
                    'class_id': class_id or None,
                    'others_with_hostname': (
                        facts['peers'].get(mac, []) if facts else []
                    ),
                    'guess': guess(name, hostname, class_id, private),
                },
            },
        )
    return out
