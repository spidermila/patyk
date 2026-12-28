"""What the poller learns about each MAC: parsers for the router's values,
a pure merge of one poll into sessions and sightings, and the ingest and
retention that write them."""
import re
import threading
import time
from collections.abc import Callable
from datetime import datetime
from datetime import timedelta

from backend_libs import validators
from backend_libs.device import Device
from backend_libs.device import LOG_TIME_FORMAT
from backend_libs.device import RouterError
from backend_libs.device import to_log_entry
from backend_libs.logger import Logger
from backend_libs.store import Store

TIME_FORMAT = LOG_TIME_FORMAT  # str: every time in the sightings tables
SESSIONS_PER_MAC = 50  # int: newest sessions kept per MAC
FORGET_DAYS = 365  # int: a MAC with no newer evidence is forgotten
CURSOR = '_poll_cursor'  # str: settings key {device: last ingested log time}
SIGHTING_FIELDS = (
    'first_seen', 'last_seen', 'device', 'ap', 'ssid', 'signal', 'ip',
    'hostname', 'lease_status', 'lease_seen', 'lease_server', 'class_id',
)  # tuple[str, ...]: sightings columns shown by details()
SESSION_FIELDS = (
    'device', 'ap', 'ssid', 'started', 'ended', 'last_seen', 'signal',
)  # tuple[str, ...]: sessions columns shown by details()
POLL_STATUS = '_poll_status'  # str: settings key {time, devices: {name: text}}
EPOCH = datetime(1970, 1, 1)
UNIT_SECONDS = (7 * 86400, 86400, 3600, 60, 1)  # tuple[int, ...]: w d h m s

# `:serialize` renders a duration under a day as 03:04:05 and a longer one as
# the epoch-relative datetime 1970-01-03 07:15:42; lease times are 1w2d3h4m5s.
EPOCH_RE = re.compile(r'1970-\d\d-\d\d \d\d:\d\d:\d\d')
CLOCK_RE = re.compile(r'(?:(\d+)w)?(?:(\d+)d)?(\d+):(\d\d):(\d\d)')
UNITS_RE = re.compile(
    r'(?:(\d+)w)?(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?(?:(\d+)ms)?',
)
MAC_RE = r'[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}'
# Wifi: `MAC@iface(ssid) connected`, `... roamed to MAC@iface2(ssid)`; legacy
# CAPsMAN has no `(ssid)` and appends `, signal strength -75`.
EVENT_RE = re.compile(
    rf'({MAC_RE})@([^\s(,]+)(?:\(([^)]*)\))? '
    rf'(connected|disconnected|roamed to ({MAC_RE})@([^\s(,]+)'
    r'(?:\(([^)]*)\))?)',
)
SIGNAL_RE = re.compile(r'signal strength (-?\d+)')
LEADING_INT_RE = re.compile(r'-?\d+')


def duration(value: object) -> int | None:
    """Seconds of a RouterOS duration in any of its forms, else None
    (`never`, junk, not a string)."""
    if not isinstance(value, str):
        return None
    if EPOCH_RE.fullmatch(value):
        try:
            return int(
                (datetime.strptime(value, TIME_FORMAT) - EPOCH)
                .total_seconds(),
            )
        except ValueError:
            return None
    if m := CLOCK_RE.fullmatch(value):
        w, d, h, minutes, s = (int(x or 0) for x in m.groups())
        return sum(
            n * unit for n, unit in zip(
                (w, d, h, minutes, s), UNIT_SECONDS,
            )
        )
    m = UNITS_RE.fullmatch(value)
    if not value or m is None:
        return None
    *units, ms = (int(x or 0) for x in m.groups())
    return sum(n * unit for n, unit in zip(units, UNIT_SECONDS)) + ms // 1000


def signal(value: object) -> int | None:
    """dBm of a registration's `signal` or `rx-signal`: a number or text
    that starts with one."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and (m := LEADING_INT_RE.match(value)):
        return int(m.group())
    return None


def text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def clean_mac(value: object) -> str | None:
    try:
        return validators.mac(value)
    except ValueError:
        return None


def fmt(when: datetime) -> str:
    return when.strftime(TIME_FORMAT)


def parse_event(entry: tuple[datetime, str]) -> dict | None:
    """The connect, disconnect or roam in a log line, or None."""
    when, message = entry
    m = EVENT_RE.search(message)
    if m is None:
        return None
    roamed = m.group(4).startswith('roamed')
    sig = SIGNAL_RE.search(message)
    return {
        'time': fmt(when),
        'mac': m.group(1).upper(),
        'event': 'roamed' if roamed else m.group(4),
        'ap': m.group(6) if roamed else m.group(2),
        'ssid': (m.group(7) if roamed else m.group(3)) or '',
        'signal': int(sig.group(1)) if sig else None,
    }


def events(rows: list[dict], cursor: str | None) -> list[dict]:
    """The connect/disconnect/roam events newer than the cursor, oldest
    first."""
    found = []
    for row in rows:
        entry = to_log_entry(row)
        event = parse_event(entry) if entry else None
        if event and (cursor is None or event['time'] > cursor):
            found.append(event)
    return sorted(found, key=lambda e: e['time'])


def merge(
    device: str, open_sessions: list[dict], data: dict[str, list[dict] | None],
    now: str, cursor: str | None,
) -> tuple[list[dict], dict[str, dict], str | None]:
    """Fold one poll of one device into its sessions.

    open_sessions are the device's sessions with no end; data holds the
    rows of `reg`, `lease` and `log`, None for a section that failed (its
    part is skipped, so nothing is closed on missing data). Without the
    log the registrations still count as evidence (sightings, wifi), but
    they open, update or close no session: a connect in the gap would
    start a session from the table and be replayed from the log by the
    next read. Returns the
    sessions that changed or are new (new ones have id None), what each
    MAC's sighting learned, and the new log cursor."""
    live = {s['mac']: {**s} for s in open_sessions}
    touched: list[dict] = []
    seen: dict[str, dict] = {}

    def evidence(mac: str, when: str) -> dict:
        entry = seen.setdefault(
            mac, {'times': [], 'wifi': None, 'lease': None},
        )
        entry['times'].append(when)
        return entry

    def wifi(mac: str, when: str, ap: str, ssid: str, sig: int | None):
        entry = evidence(mac, when)
        if entry['wifi'] is None or when >= entry['wifi']['time']:
            entry['wifi'] = {
                'time': when, 'device': device, 'ap': ap, 'ssid': ssid,
                'signal': sig,
            }

    def touch(session: dict) -> None:
        if not any(t is session for t in touched):
            touched.append(session)

    def start(
        mac: str, ap: str, ssid: str, started: str, last_seen: str,
        sig: int | None,
    ) -> None:
        live[mac] = {
            'id': None, 'mac': mac, 'device': device, 'ap': ap,
            'ssid': ssid, 'started': started, 'ended': None,
            'last_seen': last_seen, 'signal': sig,
        }
        touch(live[mac])

    new_cursor = cursor
    for e in events(data['log'] or [], cursor):
        new_cursor = e['time']
        current = live.pop(e['mac'], None)
        if current:
            current['ended'] = e['time']
            if e['event'] == 'disconnected':
                current['last_seen'] = e['time']
            touch(current)
        wifi(e['mac'], e['time'], e['ap'], e['ssid'], e['signal'])
        if e['event'] != 'disconnected':
            start(
                e['mac'], e['ap'], e['ssid'], e['time'], e['time'],
                e['signal'],
            )

    if data['reg'] is not None:
        registered: dict[str, dict] = {}
        for r in data['reg']:
            mac = clean_mac(r.get('mac-address'))
            if mac and text(r.get('interface')) and mac not in registered:
                registered[mac] = r
        for mac, r in registered.items():
            ap, ssid = r['interface'], text(r.get('ssid')) or ''
            sig = signal(r.get('rx-signal', r.get('signal')))
            uptime = duration(r.get('uptime'))
            began = now if uptime is None else fmt(
                datetime.strptime(now, TIME_FORMAT)
                - timedelta(seconds=uptime),
            )
            evidence(mac, began)
            wifi(mac, now, ap, ssid, sig)
            if data['log'] is None:
                continue
            current = live.get(mac)
            if current and current['ap'] == ap:
                current.update(last_seen=now, signal=sig, ssid=ssid)
                touch(current)
                continue
            if current:
                current['ended'] = current['last_seen']
                touch(current)
            start(mac, ap, ssid, began, now, sig)
        if data['log'] is not None:
            for mac in [m for m in live if m not in registered]:
                live[mac]['ended'] = live[mac]['last_seen']
                touch(live.pop(mac))

    for r in data['lease'] or []:
        mac = clean_mac(r.get('mac-address'))
        age = duration(r.get('last-seen'))
        if mac is None or age is None or age > FORGET_DAYS * 86400:
            continue
        lease_seen = fmt(
            datetime.strptime(now, TIME_FORMAT) - timedelta(seconds=age),
        )
        entry = evidence(mac, lease_seen)
        old = entry['lease']
        if old is None or lease_seen >= old['seen']:
            entry['lease'] = {
                'ip': text(r.get('address')),
                'hostname': text(r.get('host-name')),
                'status': text(r.get('status')),
                'server': text(r.get('server')),
                'class_id': text(r.get('class-id')),
                'seen': lease_seen,
            }
    return touched, seen, new_cursor


def ingest(
    store: Store, device: str, data: dict[str, list[dict] | None],
    now: datetime, read_at: float | None = None,
) -> list[dict]:
    """Merge one device's poll into the tables and apply the retention, in
    one transaction. Nothing in here talks to a router. read_at is the
    time.monotonic() taken before the router was asked (default: now); a
    registration table read earlier than the last one ingested for the
    device is dropped, as a slow poll can finish after a newer refresh.
    Without the log, a registration still counts as evidence, but opens
    and closes no session. Returns the events newer than the stored cursor."""
    stamp = fmt(now)
    asked = time.monotonic() if read_at is None else read_at
    with store.transaction():
        if data['reg'] is not None:
            if asked < store.reg_read.get(device, asked):
                data = {**data, 'reg': None}
            else:
                store.reg_read[device] = asked
        cursors = store.get_setting(CURSOR) or {}
        # ponytail: parses the log twice (merge does too); pass the events
        # into merge if it ever matters
        consumed = events(data['log'] or [], cursors.get(device))
        open_rows = store.query(
            'SELECT * FROM sessions WHERE device=? AND ended IS NULL',
            (device,),
        )
        sessions, sightings, cursor = merge(
            device, [dict(r) for r in open_rows], data, stamp,
            cursors.get(device),
        )
        for s in sessions:
            store.execute(
                'INSERT INTO sessions (id, mac, device, ap, ssid, started, '
                'ended, last_seen, signal) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) '
                'ON CONFLICT (id) DO UPDATE SET ap=excluded.ap, '
                'ssid=excluded.ssid, ended=excluded.ended, '
                'last_seen=excluded.last_seen, signal=excluded.signal',
                (
                    s['id'], s['mac'], s['device'], s['ap'], s['ssid'],
                    s['started'], s['ended'], s['last_seen'], s['signal'],
                ),
            )
        for mac, found in sightings.items():
            write_sighting(store, mac, found)
        if cursor != cursors.get(device):
            store.set_setting(CURSOR, {**cursors, device: cursor})
        prune(store, now)
    return consumed


def write_sighting(store: Store, mac: str, found: dict) -> None:
    rows = store.query('SELECT * FROM sightings WHERE mac=?', (mac,))
    row = dict(rows[0]) if rows else {}
    first = min([*found['times'], *([row['first_seen']] if row else [])])
    fresh = found['wifi']
    if fresh and fresh['time'] >= (row.get('last_seen') or ''):
        row.update(
            last_seen=fresh['time'], device=fresh['device'], ap=fresh['ap'],
            ssid=fresh['ssid'], signal=fresh['signal'],
        )
    if found['lease']:
        lease = found['lease']
        row.update(
            ip=lease['ip'], hostname=lease['hostname'],
            lease_status=lease['status'], lease_seen=lease['seen'],
            lease_server=lease['server'], class_id=lease['class_id'],
        )
    store.execute(
        'INSERT OR REPLACE INTO sightings (mac, first_seen, last_seen, '
        'device, ap, ssid, signal, ip, hostname, lease_status, lease_seen, '
        'lease_server, class_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (
            mac, first, row.get('last_seen'), row.get('device'),
            row.get('ap'), row.get('ssid'), row.get('signal'),
            row.get('ip'), row.get('hostname'), row.get('lease_status'),
            row.get('lease_seen'), row.get('lease_server'),
            row.get('class_id'),
        ),
    )


def details(store: Store, mac: str) -> dict:
    """What the poller knows about one MAC: its sighting, the sessions open
    at the last poll and the newest sessions."""
    found = store.query('SELECT * FROM sightings WHERE mac=?', (mac,))
    done = store.query(
        'SELECT * FROM sessions WHERE mac=? '
        'ORDER BY started DESC, id DESC LIMIT ?', (mac, SESSIONS_PER_MAC),
    )
    return {
        'sighting': {k: found[0][k] for k in SIGHTING_FIELDS} if found
        else None,
        'connected': [
            {
                'device': r['device'], 'ap': r['ap'], 'ssid': r['ssid'],
                'signal': r['signal'], 'since': r['started'],
            } for r in done if r['ended'] is None
        ],
        'sessions': [{k: r[k] for k in SESSION_FIELDS} for r in done],
    }


def prune(store: Store, now: datetime) -> None:
    """At most SESSIONS_PER_MAC sessions per MAC (newest by start), and no
    MAC whose newest evidence is older than FORGET_DAYS."""
    store.execute(
        'DELETE FROM sessions WHERE id NOT IN (SELECT id FROM sessions s '
        'WHERE s.mac = sessions.mac ORDER BY started DESC, id DESC LIMIT ?)',
        (SESSIONS_PER_MAC,),
    )
    store.execute(
        'DELETE FROM sightings WHERE max(COALESCE(last_seen, first_seen), '
        'COALESCE(lease_seen, first_seen)) < ?',
        (fmt(now - timedelta(days=FORGET_DAYS)),),
    )
    store.execute(
        'DELETE FROM sessions WHERE mac NOT IN (SELECT mac FROM sightings)',
    )


class Poller:
    """Polls every router every `interval` seconds on one daemon thread.

    The thread, not a greenlet: the server runs gevent without
    monkey-patching, so SSH here blocks only this thread. SSH runs with no
    lock held; the store is touched only in short transactions, never from
    flask's `g`, and nothing here emits a socket event. A poll never
    writes to a router."""

    def __init__(
        self, store: Store, devices: list[Device], logger: Logger,
        interval: int, clock: Callable[[], datetime] = datetime.now,
        on_events: Callable[[str, list[dict]], None] = lambda n, e: None,
    ) -> None:
        self.store = store
        self.devices = devices
        self.logger = logger
        self.interval = interval
        self.clock = clock
        self.on_events = on_events
        self.wake = threading.Event()
        self.running = False
        self.requested = 0
        self.served = 0
        self.next_at: datetime | None = None
        self.states: dict[str, str] = {}

    def run_once(self) -> dict[str, str]:
        """Poll every device, ingest what each returned, and record the
        outcome per device: `ok`, `router error` or `partial: <sections>`.
        A device that fails leaves its sessions and sightings untouched; one
        that was removed or replaced meanwhile leaves nothing."""
        results: dict[Device, str] = {}
        for d in list(self.devices):
            try:
                asked = time.monotonic()
                cursor = (self.store.get_setting(CURSOR) or {}).get(d.name)
                rows, failed = d.poll(cursor)
                status = 'ok' if not failed else (
                    'partial: ' + ', '.join(sorted(failed))
                )
                # a device change swaps the list under this lock
                with self.store.lock:
                    if d not in self.devices:
                        continue
                    results[d] = status
                    self.on_events(
                        d.name, ingest(
                            self.store, d.name,
                            {
                                t: None if t in failed else r
                                for t, r in rows.items()
                            },
                            self.clock(), asked,
                        ),
                    )
                    self.note(d, status, f'poll {status}')
            except RouterError as e:
                results[d] = 'router error'
                self.note(d, results[d], f'poll failed: {e}')
            except Exception as e:
                results[d] = 'error'
                self.note(d, results[d], f'poll crashed: {e!r}')
        with self.store.transaction():
            last = (self.store.get_setting(POLL_STATUS) or {}).get(
                'devices', {},
            )
            current = {
                d.name: status for d in self.devices
                if (status := results.get(d, last.get(d.name))) is not None
            }
            self.store.set_setting(
                POLL_STATUS,
                {'time': fmt(self.clock()), 'devices': current},
            )
        return current

    def note(self, d: Device, status: str, message: str) -> None:
        """Log a change of a device's poll status, not every poll."""
        with self.store.lock:
            if d not in self.devices:
                return
            if status != self.states.get(d.name, 'ok'):
                self.logger.log(
                    'error' if status != 'ok' else 'info', d.name,
                    message if status != 'ok' else 'poll ok again',
                    stdout=True,
                )
            self.states[d.name] = status

    def poll(self) -> None:
        self.running = True
        self.next_at = None
        try:
            self.run_once()
        except Exception as e:
            self.logger.log('error', 'poller', f'poll crashed: {e!r}')
        finally:
            self.running = False

    def loop(self) -> None:
        while True:
            self.wake.clear()
            taken = self.requested
            self.poll()
            self.served = taken
            self.next_at = self.clock() + timedelta(seconds=self.interval)
            self.wake.wait(self.interval)

    def start(self) -> threading.Thread:
        thread = threading.Thread(target=self.loop, daemon=True)
        thread.start()
        return thread

    def request(self) -> int:
        """Poll now: wake the thread, which coalesces repeated requests.
        Returns a ticket; the request is served once `served` reaches it."""
        self.requested += 1
        ticket = self.requested
        self.wake.set()
        return ticket

    def status(self) -> dict:
        last = self.store.get_setting(POLL_STATUS) or {}
        return {
            'enabled': bool(self.interval), 'interval': self.interval,
            'running': self.running, 'served': self.served,
            'time': last.get('time'),
            'next': self.next_at and fmt(self.next_at),
            'devices': last.get('devices', {}),
        }
