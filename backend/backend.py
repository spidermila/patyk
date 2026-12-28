import functools
import hmac
import os
import pathlib
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any
from typing import cast

from backend_libs import insights
from backend_libs import lastused
from backend_libs import master
from backend_libs import networks
from backend_libs import routers
from backend_libs import sightings
from backend_libs import sync
from backend_libs import validators
from backend_libs.aclrules import evaluate
from backend_libs.aclrules import plan_mac_rule
from backend_libs.aclrules import validate_rules
from backend_libs.bootstrap import DEFAULT_HISTORY_LIMIT
from backend_libs.bootstrap import DEFAULT_POLL_INTERVAL
from backend_libs.bootstrap import sync_config
from backend_libs.candidates import Candidates
from backend_libs.configmanager import ConfigManager
from backend_libs.device import Device
from backend_libs.device import KNOWN_HOSTS
from backend_libs.device import NET_KEYS
from backend_libs.device import RouterError
from backend_libs.device import RouterUnreachable
from backend_libs.history import History
from backend_libs.log import Logs
from backend_libs.master import key_of
from backend_libs.sightings import details
from backend_libs.sightings import Poller
from backend_libs.store import Store
from flask import Flask
from flask import g
from flask import jsonify
from flask import request
from flask import Response
from flask import send_from_directory
from flask_socketio import emit
from flask_socketio import SocketIO

DIST = pathlib.Path(__file__).resolve().parent.parent / 'frontend' / 'dist'
app = Flask(__name__, static_folder=str(DIST), static_url_path='')
socketio = SocketIO(app)

acl: dict[str, list[dict]] = {}
# The network tables and live DHCP leases of the last refresh, per device.
# A table that failed to read keeps its old rows; a failed lease read is
# None.
net_rows: dict[str, dict[str, list[dict]]] = {}
leases_now: dict[str, list[dict] | None] = {}
failed: set[str] = set()  # devices whose latest ACL fetch failed
# devices whose last refresh_all did not read the ACL or every network table
net_failed: set[str] = set()
SNAPSHOT_FIELDS = ('id', 'mac', 'interface', 'action', 'comment', 'disabled')
logs = Logs()
candidates = Candidates()
config_file = pathlib.Path('config/config.yaml')
store = Store.open('config/patyk.db')
cm = ConfigManager(config_file)
startup_notes = sync_config(store, cm, pathlib.Path('config/history'))
devices, logger = cm.load_dict(store.config_dict())
logger.log(
    'info',
    'backend',
    f'PID: {os.getpid()}, started logger to: {logger.log_file}',
    stdout=True,
)
for _level, _msg in startup_notes:
    logger.log(_level, 'backend', _msg, stdout=True)
configured_password = os.environ.get('PATYK_PASSWORD') or cm.read_password()
if not configured_password:
    raise AssertionError(
        'No password: set PATYK_PASSWORD or global.password in config.yaml',
    )
PASSWORD = str(configured_password)
history = History(
    store,
    cm.config_dict['global'].get('history_limit', DEFAULT_HISTORY_LIMIT),
)
OUI = insights.load_oui(
    pathlib.Path(__file__).resolve().parent / 'data' / 'oui.tsv', logger,
)
poller = Poller(
    store, devices, logger,
    cm.config_dict['global'].get('poll_interval', DEFAULT_POLL_INTERVAL),
    on_events=lambda name, events: credit_connects(name, events),
)
# ponytail: one global lock for every write route; per-device locks if
# concurrent writers ever matter.
# Safe only because nothing is gevent-monkey-patched: SSH blocks the one OS
# thread and nothing inside the locked region yields to the hub. If patch_all
# is ever added, threading gets patched with it; never patch socket alone, or
# a second writer blocks the thread on acquire() while the holder waits.
write_lock = threading.Lock()
if not KNOWN_HOSTS.exists():
    logger.log(
        'warning',
        'backend',
        f'{KNOWN_HOSTS} not found: router host keys are NOT verified',
        stdout=True,
    )


def authorized(auth) -> bool:
    return auth is not None and hmac.compare_digest(
        (auth.password or '').encode(), PASSWORD.encode(),
    )


@app.before_request
def require_auth():
    if request.path == '/healthcheck' or authorized(request.authorization):
        return None
    return Response(
        'Authentication required',
        401,
        {'WWW-Authenticate': 'Basic realm="patyk"'},
    )


@app.route('/')
def index():
    return send_from_directory(DIST, 'index.html')


@app.errorhandler(404)
def not_found_handler(_):
    if request.path.startswith('/api/'):
        return jsonify({'success': False, 'error': 'not found'}), 404
    return send_from_directory(DIST, 'index.html')


def absorb_insights(
    d: Device, extra: dict[str, list[dict] | None], asked: float,
) -> None:
    """Keep what a refresh read besides the ACL: the network tables, the
    live leases, and the registrations, leases and wifi log as a poll
    would ingest them; asked is the time.monotonic() before the router was
    asked.
    A failure here never fails the refresh."""
    for tag in NET_KEYS:
        rows = extra[tag]
        if rows is not None:
            net_rows.setdefault(d.name, {})[tag] = rows
    now = datetime.now()
    failed = sorted(
        t for t in ('reg', 'lease', 'log', *NET_KEYS)
        if extra[t] is None
    )
    if failed:
        logger.log(
            'error', d.name, 'partial: ' + ', '.join(failed), stdout=True,
        )
    try:
        leases_now[d.name] = None if extra['lease'] is None else (
            insights.lease_rows(extra['lease'], d.name, now)
        )
        credit_connects(
            d.name, sightings.ingest(
                store, d.name,
                {t: extra[t] for t in ('reg', 'lease', 'log')},
                now, asked,
            ),
        )
    except Exception as e:
        logger.log(
            'error', d.name, f'insight ingest failed: {e!r}', stdout=True,
        )


def lists_read(name: str) -> bool:
    """Whether the tables that map an AP interface to its interface list
    were read; without them a rule on an interface list cannot match."""
    return all(t in net_rows.get(name, {}) for t in ('ap', 'apcfg', 'dp'))


def credit_connects(name: str, events: list[dict]) -> None:
    """Credit the accept rules that the connects of a poll or refresh fell
    on, against the last ACL read of the device. Errors are logged only."""
    if not events or name in failed or name not in acl or not lists_read(name):
        return
    try:
        rules = acl[name]
        lastused.save(
            store, name, rules, lastused.credit(
                rules, insights.interface_lists(net_rows.get(name, {})),
                lastused.connect_hits(events), 'accept',
            ), datetime.now(),
        )
    except Exception as e:
        logger.log(
            'error', name, f'last-used failed: {e!r}', stdout=True,
        )


def clean_rule_use(name: str, rules: list[dict], now: datetime) -> None:
    """Drop the stored times of rules gone or edited after a good ACL read.
    Errors are logged only."""
    try:
        lastused.save(store, name, rules, {}, now)
    except Exception as e:
        logger.log(
            'error', name, f'last-used failed: {e!r}', stdout=True,
        )


def refresh_device(d: Device) -> None:
    """One SSH exec: the ACL, the rejection log and the insight
    sections."""
    asked = time.monotonic()
    now = datetime.now()
    since = {
        'log': (store.get_setting(sightings.CURSOR) or {}).get(d.name),
        'rej': None,
    }
    try:
        since['rej'] = lastused.rej_bound(store, d.name, now)
    except Exception as e:
        logger.log(
            'error', d.name, f'last-used failed: {e!r}', stdout=True,
        )
    try:
        rules, entries, extra = d.refresh(since)
    except Exception as e:
        failed.add(d.name)
        net_failed.add(d.name)
        leases_now[d.name] = None
        logger.log('error', d.name, f'refresh failed: {e}', stdout=True)
        return
    unread = any(extra[t] is None for t in NET_KEYS)
    try:
        if rules is None:
            raise RouterError('the ACL section failed on the router')
        validate_rules(rules)
    except Exception as e:
        failed.add(d.name)
        unread = True
        logger.log('error', d.name, f'refresh failed: {e}', stdout=True)
    else:
        acl[d.name] = rules
        failed.discard(d.name)
        clean_rule_use(d.name, rules, now)
    if unread:
        net_failed.add(d.name)
    else:
        net_failed.discard(d.name)
    absorb_insights(d, extra, asked)
    if entries is None:
        logger.log(
            'error', d.name,
            'log read failed: section failed on the router', stdout=True,
        )
    else:
        logs.ingest(d.name, entries)
    if (
        entries is not None and d.name not in failed and
        lists_read(d.name)
    ):
        try:
            lastused.refresh(
                store, d.name, acl[d.name],
                insights.interface_lists(net_rows.get(d.name, {})),
                entries, now,
            )
        except Exception as e:
            logger.log(
                'error', d.name, f'last-used failed: {e!r}', stdout=True,
            )


def refresh_all() -> None:
    for d in devices:
        refresh_device(d)
    rebuild_candidates()


def explicit_macs() -> set[str]:
    """MACs with a rule on any router or in the master list."""
    return {
        r['mac'] for rules in [*acl.values(), master.load(store) or []]
        for r in rules if r['mac']
    }


def found_networks() -> dict[str, dict | None]:
    """The interface lists of every router from the last refresh; None for a
    router whose network tables were never read."""
    labels = insights.topology(net_rows, [d.name for d in devices]).labels
    return {
        d.name: networks.discover(
            net_rows.get(
                d.name,
            ), acl.get(d.name), labels,
        )
        for d in devices
    }


def device_views(rules: list[dict], names: list[str]) -> dict[str, list[dict]]:
    """The master in each router's own vocabulary (network tokens replaced
    by that router's interface lists)."""
    lists = networks.lists(networks.load(store)[1])
    return {n: networks.localize(rules, lists.get(n, {})) for n in names}


def twin_conflict(old: list[dict], new: list[dict]) -> str | None:
    """Why `new` may not replace the master `old`: it holds two rules that
    are one rule on some router, compared per router, and `old` did not have
    them as one rule on that router (they could not be edited or deleted
    there without hitting their twin), or, for two rules that are one on a
    configured router already, `new` gives them different `disabled` values
    (one router rule cannot be both). A pair that already differed may be
    made to agree."""
    lists = networks.lists(networks.load(store)[1])
    made = networks.twin_pairs(new, lists) - networks.twin_pairs(old, lists)
    if made:
        names = [d.name for d in devices]
        ids = [m['id'] for m in new]
        name, pair = min(
            made, key=lambda p: (
                p[0] not in names, p[0], sorted(map(ids.index, p[1])),
            ),
        )
        a, b = (master.key_str(key_of(m)) for m in new if m['id'] in pair)
        where = name if name in names else f'{name} (not configured)'
        return f'on {where}, {a} and {b} would be the same rule'
    was = {m['id']: m['disabled'] for m in old}
    for d in devices:
        for _, pair in networks.twin_pairs(
            new, {d.name: lists.get(d.name, {})},
        ):
            a, b = (m for m in new if m['id'] in pair)
            if a['disabled'] != b['disabled'] and was[a['id']] == was[b['id']]:
                return (
                    f'on {d.name}, {master.key_str(key_of(a))} and '
                    f'{master.key_str(key_of(b))} are the same rule; link '
                    'them on the Networks page first'
                )
    return None


def insight_ctx() -> insights.Ctx:
    return insights.Ctx(
        store, history, OUI, net_rows, leases_now,
        [d.name for d in devices], logger,
        networks.vlan_names(found_networks(), *networks.load(store)),
    )


def candidate_list() -> list[dict]:
    return insights.enrich(candidates.get_candidates(), insight_ctx())


def rebuild_candidates() -> None:
    candidates.rebuild(logs.get_candidate_data(), exclude=explicit_macs())


def refetch_acl(d: Device) -> None:
    try:
        rules = d.get_acl()
        validate_rules(rules)
    except Exception:
        failed.add(d.name)
        g.setdefault('fetch_failed', set()).add(d.name)
        raise
    acl[d.name] = rules
    failed.discard(d.name)
    g.setdefault('fresh', {})[d.name] = rules


def snapshot_rules(rules: list[dict]) -> list[dict]:
    return [{k: r[k] for k in SNAPSHOT_FIELDS} for r in rules]


def ensure_snapshot() -> None:
    """Device.before_write hook: store the pre-write state, once per request.
    Devices already fetched in this request are not read again."""
    if g.get('snapshotted'):
        return
    fresh = g.get('fresh', {})
    state: dict[str, list[dict] | dict] = {}
    for d in devices:
        if d.name in g.get('fetch_failed', ()) and d.name not in fresh:
            state[d.name] = {'error': 'router error'}
            continue
        try:
            if d.name not in fresh:
                refetch_acl(d)
            state[d.name] = snapshot_rules(acl[d.name])
        except Exception as e:
            logger.log('error', d.name, f'snapshot fetch failed: {e!r}')
            state[d.name] = {'error': 'router error'}
    trigger = {
        'action': request.endpoint,
        'summary': g.get('summary', request.path),
    }
    try:
        history.save(
            state, master.snapshot_payload(master.load(store)), trigger,
        )
    except (sqlite3.Error, ValueError) as e:
        logger.log('error', 'backend', f'snapshot failed: {e!r}', stdout=True)
        raise RouterError('snapshot failed') from e
    g.snapshotted = True


def put_devices(new: list[Device]) -> None:
    """The only code that changes `devices`."""
    for d in new:
        d.before_write = ensure_snapshot
    devices[:] = new  # in place: the poller holds this list object


put_devices(list(devices))


def fetch_missing() -> None:
    for d in devices:
        if d.name in g.get('fresh', {}) or d.name in g.get('fetch_failed', ()):
            continue
        try:
            refetch_acl(d)
        except Exception as e:
            logger.log('error', d.name, f'refetch failed: {e!r}')


def save_master(rules: list[dict], router_comments: bool = False) -> None:
    """The only path that changes the master: fetch the routers first (SSH,
    outside the transaction), then write the snapshot of the old state and
    the new master together."""
    fetch_missing()
    with store.transaction():
        ensure_snapshot()
        master.save(store, rules, router_comments)
        master.record_origin(
            store, rules, g.get('origin') or {'kind': 'manual'},
            g.get('origin_by_id', {}),
        )


def locked(fn: Callable) -> Callable:
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        # a slow body read under the lock would yield to a second writer,
        # whose acquire() then blocks the only OS thread for good
        request.get_data()
        with write_lock:
            return fn(*args, **kwargs)
    return wrapper


def after_write(changed: list[Device]) -> None:
    """The router is the source of truth: reload what we changed."""
    for d in changed:
        try:
            refetch_acl(d)
        except Exception as e:
            logger.log('error', d.name, f'refetch failed: {e}', stdout=True)
    rebuild_candidates()
    socketio.emit('acl_update', all_rules())
    socketio.emit('candidates_update', candidate_list())
    socketio.emit('master_update', master_body())


def router_error():
    return jsonify({'success': False, 'error': 'router error'}), 502


def bad(field: str, msg: str):
    return jsonify({'success': False, 'error': msg, 'field': field}), 400


def not_found(error: str = 'rule not found'):
    return jsonify({'success': False, 'error': error}), 404


def all_rules() -> list[dict]:
    return lastused.decorate(
        store, [*acl.get(d.name, []) for d in devices],
    )


def find_rule(device: str | None, rule_id: str | None) -> dict | None:
    for r in acl.get(device or '', []):
        if r['id'] == rule_id:
            return r
    return None


refresh_all()

# TODO: udelat/rozpoznat ACL sekce? mozna podle "reject-all" pravidel?
# TODO: tady obohatit o hostname a dalsi informace, nez se bude prezentovat?
# TODO: udelat separatni stranku na Allow, ktera bude obsahovat vsechny
#       potrebne detaily - comment, kid control device, ACL sekci...


@app.route('/api/candidates', methods=['GET'])
def get_candidates():
    return jsonify(candidate_list())


@app.route('/api/candidates/refresh', methods=['GET'])
@locked
def refresh_candidates():
    logger.log(
        'info',
        'backend',
        'Refreshing Logs',
        stdout=True,
    )
    refresh_all()
    listed = candidate_list()
    socketio.emit('acl_update', all_rules())
    socketio.emit('candidates_update', listed)
    socketio.emit('master_update', master_body())
    return jsonify(listed)


def json_body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


CANDIDATE_LABELS: dict[str, str] = {
    'added': 'add', 'unchanged': 'exists', 'updated': 'enable',
    'moved': 'move',
}


def master_candidate(rules: list[dict], mac: str, action: str, comment: str):
    """Allow/Reject with an initialised master: the master changes first
    (plan_mac_rule on the master list, so the decision is the one the
    routers used to get), then change_master pushes and verifies it. A
    conflict writes nothing."""
    result, target = plan_mac_rule(rules, mac, action)
    if result == 'conflict':
        results = [{'device': d.name, 'result': 'conflict'} for d in devices]
        for r in results:
            logger.log(
                'error', r['device'], f'{g.summary} -> conflict', stdout=True,
            )
        return jsonify(
            {'success': False, 'results': results, 'error': 'conflict'},
        ), 409
    new = list(rules)
    if result == 'add':
        rule = {
            'id': uuid.uuid4().hex, 'mac': mac, 'interface': '',
            'action': action, 'comment': comment, 'disabled': False,
        }
        new.insert(sync.insert_index(rules, rule), rule)
    else:
        old = next(m for m in rules if key_of(m) == (mac, '', action))
        rule = {**old, 'disabled': False}
        new = [m for m in rules if m is not old]
        if result == 'move' or result == 'move_enable':
            before = cast(tuple[str, str], target)[1]
            new.insert(
                next(
                    i for i, m in enumerate(
                        new,
                    ) if m['id'] == before
                ), rule,
            )
        else:
            new.insert(rules.index(old), rule)
    labels = {
        **CANDIDATE_LABELS,
        'moved': 'move_enable' if result == 'move_enable' else 'move',
    }
    return change_master(new, key_of(rule), rule, labels=labels)


def enable_op(rule_id: str) -> dict:
    return {'op': 'set', 'id': rule_id, 'fields': {'disabled': False}}


@locked
def apply_mac_action(action: str):
    require_devices()
    data = json_body()
    try:
        mac = validators.mac(data.get('mac'))
    except ValueError as e:
        return bad('mac', str(e))
    try:
        comment = validators.comment(data.get('comment'))
    except ValueError as e:
        return bad('comment', str(e))
    g.summary = f'{action} {mac}'
    rules = master.load(store)
    if rules is not None:
        found: dict = next(
            (c for c in candidates.candidates if c['mac'] == mac), {},
        )
        g.origin = {
            'kind': 'candidate_allow' if action == 'accept'
            else 'candidate_reject',
            'device': found.get('device'),
            'interface': found.get('interface'),
            'rejected_at': str(found['timestamp']) if found else None,
        }
        return master_candidate(rules, mac, action, comment)

    plans: list[tuple[Device, str, str | tuple[str, str] | None]] = []
    results: list[dict] = []
    changed: list[Device] = []
    for d in devices:
        try:
            refetch_acl(d)
            plans.append((d, *plan_mac_rule(acl[d.name], mac, action)))
        except Exception as e:
            logger.log('error', d.name, f'refetch failed: {e!r}')
            results.append({'device': d.name, 'error': 'router error'})
    if any(p[1] == 'conflict' for p in plans):
        status = 409
        results += [
            {
                'device': p[0].name,
                'result': p[1] if p[1] == 'conflict' else 'skipped',
            } for p in plans
        ]
    elif results:
        status = 502
        results += [{'device': p[0].name, 'result': 'skipped'} for p in plans]
    else:
        status = 200
        for d, result, target in plans:
            if result == 'exists':
                results.append({'device': d.name, 'result': result})
                continue
            if result == 'enable':
                ops = [enable_op(cast(str, target))]
            elif result in ('move', 'move_enable'):
                rule_id, before = cast(tuple[str, str], target)
                ops = [{'op': 'move', 'id': rule_id, 'before': before}]
                if result == 'move_enable':
                    ops.append(enable_op(rule_id))
            else:
                new_rule = {
                    'mac': mac, 'interface': '', 'action': action,
                    'comment': comment, 'disabled': False,
                }
                ops = [{'op': 'add', 'rule': new_rule, 'before': target}]
            try:
                d.execute(ops)
            except RouterError as e:
                logger.log('error', d.name, f'write failed: {e}')
                status = 502
                changed.append(d)
                results.append({'device': d.name, 'error': 'router error'})
                continue
            changed.append(d)
            results.append({'device': d.name, 'result': result})
    for r in results:
        logger.log(
            'info' if 'result' in r else 'error',
            r['device'],
            f"{action} mac={mac} -> {r.get('result') or r.get('error')}",
            stdout=True,
        )
    after_write(changed)
    body = {'success': status == 200, 'results': results}
    if status != 200:
        body['error'] = 'conflict' if status == 409 else 'router error'
    return jsonify(body), status


@app.route('/api/candidate/reject', methods=['POST'])
def candidate_reject():
    return apply_mac_action('reject')


@app.route('/api/candidate/allow', methods=['POST'])
def candidate_allow():
    return apply_mac_action('accept')


@app.route('/api/configuration', methods=['GET'])
def get_configuration():
    config = store.config_dict()
    gl = config['global']
    return jsonify(
        {
            'global': {
                'log_dir': gl.get('log_dir'),
                'username': gl.get('username'),
                'port': gl.get('port'),
            },
            'devices': [routers.view(d) for d in config['devices']],
        },
    )


@app.errorhandler(routers.DeviceError)
def device_error(e: routers.DeviceError):
    body = {'success': False, 'error': e.error}
    if e.field:
        body['field'] = e.field
    return jsonify(body), e.status


def device_body(*keys: str) -> Callable:
    """The body check of every device route, before any lock. Insisting on a
    JSON content type is what blocks cross-origin posts."""
    def wrap(fn: Callable) -> Callable:
        @functools.wraps(fn)
        def wrapper():
            if not request.is_json:
                raise routers.DeviceError(415, 'JSON body required')
            data = request.get_json(silent=True)
            if not isinstance(data, dict):
                raise routers.DeviceError(400, 'JSON object required')
            unknown = sorted(data.keys() - set(keys))
            if unknown:
                raise routers.DeviceError(400, 'unknown field', unknown[0])
            return fn(data)
        return wrapper
    return wrap


def probe_device(row: dict) -> Device:
    """A Device for a test: not in `devices`, so it can never write."""
    d = cm.build({**row, 'name': row.get('name') or 'new device'})
    if d is None:
        raise routers.username_required()
    return d


def probe(d: Device) -> tuple[str, int]:
    """(`ok`, rule count) or (why the ACL could not be read, 0). One SSH
    session, no write. Only the category may reach a response."""
    try:
        rules = d.get_acl()
        validate_rules(rules)
    except Exception as e:
        logger.log('error', d.name, f'test failed: {e!r}', stdout=True)
        if isinstance(e, RouterUnreachable):
            return e.reason, 0
        known = isinstance(e, (RouterError, ValueError))
        return 'read_failed' if known else 'error', 0
    return 'ok', len(rules)


def require_working(row: dict) -> None:
    category, _ = probe(probe_device(row))
    if category != 'ok':
        raise routers.DeviceError(502, category)


def move_caches(old: str, new: str | None) -> None:
    """Move what memory holds under device `old` to `new`, or drop it."""
    caches: tuple[dict, ...] = (
        acl, net_rows, leases_now, logs.logs, poller.states, store.reg_read,
    )
    for cache in caches:
        if old in cache:
            value = cache.pop(old)
            if new is not None:
                cache[new] = value
    for names in (failed, net_failed):
        if old in names:
            names.remove(old)
            if new is not None:
                names.add(new)
    if new is None:
        return
    for row in [*acl.get(new, []), *(leases_now.get(new) or [])]:
        row['device'] = new
    if new in logs.logs:
        logs.logs[new].device = new


def change_devices(
    write: Callable[[], None], old: str | None = None,
    new: str | None = None, keep: bool = False,
) -> None:
    """Commit the DB change, then make `devices` match it. The device named
    `old` gets a new object (or none); `keep` moves what memory holds about
    it to `new` instead of dropping it."""
    with store.lock:
        with store.transaction():
            write()
            known = {d.name: d for d in devices if d.name != old}
            fresh = [
                known.get(r['name']) or cm.build(r)
                for r in store.config_dict()['devices']
            ]
        if old is not None:
            move_caches(old, new if keep else None)
        put_devices([d for d in fresh if d])


def device_named(name: str) -> Device:
    return next(d for d in devices if d.name == name)


@app.route('/api/devices/test', methods=['POST'])
@device_body('device', 'address', 'port', 'username', 'type')
def device_test(data: dict):
    row = None
    if 'device' in data:
        row = routers.get(store, data['device'])
        if row is None:
            raise routers.DeviceError(404, 'device not found')
    new = routers.check(store, history, data, row, ('address', 'type'))
    category, count = probe(probe_device(new))
    if category != 'ok':
        return jsonify({'success': False, 'result': category})
    return jsonify({'success': True, 'result': category, 'rules': count})


@app.route('/api/devices', methods=['POST'])
@device_body('name', 'address', 'port', 'username', 'type')
@locked
def device_add(data: dict):
    row = routers.check(store, history, data, None)
    require_working(row)
    in_history = row['name'] in history.device_names()
    try:
        change_devices(lambda: routers.add(store, row))
    except sqlite3.Error as e:
        return storage_error('device add', e)
    refresh_device(device_named(row['name']))
    logger.log('info', 'backend', f"device added: {row['name']}", stdout=True)
    after_write([])
    return jsonify(
        {
            'success': True, 'device': routers.view(row),
            'in_history': in_history,
            'loaded': row['name'] not in net_failed,
        },
    )


@app.route('/api/devices/update', methods=['POST'])
@device_body('device', 'name', 'address', 'port', 'username', 'type')
@locked
def device_update(data: dict):
    row = routers.get(store, data.get('device'))
    if row is None:
        raise routers.DeviceError(404, 'device not found')
    new = routers.check(store, history, data, row)
    old, name = row['name'], new['name']
    loaded = True
    if new != row:
        # anything but the name changes how the router is reached or read
        connection = {**routers.view(new), 'name': old} != routers.view(row)
        if connection:
            require_working(new)
        try:
            change_devices(
                lambda: routers.update(store, history, old, new),
                old, name, keep=not connection,
            )
        except sqlite3.Error as e:
            return storage_error('device update', e)
        if connection:
            refresh_device(device_named(name))
            loaded = name not in net_failed
        what = f'changed: {name}' if name == old else (
            f'renamed: {old} -> {name}'
        )
        logger.log('info', 'backend', f'device {what}', stdout=True)
        after_write([])
    return jsonify(
        {'success': True, 'device': routers.view(new), 'loaded': loaded},
    )


@app.route('/api/devices/delete', methods=['POST'])
@device_body('device', 'confirm')
@locked
def device_delete(data: dict):
    if data.get('confirm') is not True:
        raise routers.DeviceError(400, 'confirm must be true', 'confirm')
    row = routers.get(store, data.get('device'))
    if row is None:
        raise routers.DeviceError(404, 'device not found')
    name = row['name']
    try:
        change_devices(lambda: routers.remove(store, name), name)
    except sqlite3.Error as e:
        return storage_error('device delete', e)
    logger.log('info', 'backend', f'device removed: {name}', stdout=True)
    after_write([])
    return jsonify({'success': True})


@app.route('/api/acl', methods=['GET'])
def get_acl():
    return jsonify(all_rules())


@app.route('/api/acl/rule/<device>/<rule_id>', methods=['GET'])
def get_rule(device, rule_id):
    rule = find_rule(device, rule_id)
    if rule is None:
        return not_found()
    return jsonify(rule)


def lookup(data: dict) -> tuple[Device, dict] | None:
    device = data.get('device')
    rule_id = data.get('id')
    try:
        validators.rule_id(rule_id)
    except ValueError:
        return None
    if not isinstance(device, str):
        return None
    rule = find_rule(device, rule_id)
    d = next((d for d in devices if d.name == device), None)
    if rule is None or d is None:
        return None
    return d, rule


@locked
def set_disabled(disabled: bool):
    data = json_body()
    found = lookup(data)
    if found is None:
        return not_found()
    d, rule = found
    try:
        d.set_disabled(rule['id'], disabled)
    except RouterError as e:
        logger.log('error', d.name, f"set id={rule['id']} failed: {e}")
        after_write([d])
        return router_error()
    logger.log(
        'info', d.name, f"disabled={disabled} id={rule['id']} -> ok",
    )
    after_write([d])
    return jsonify({'success': True})


@app.route('/api/acl/disable', methods=['POST'])
def disable_rule():
    return set_disabled(True)


@app.route('/api/acl/enable', methods=['POST'])
def enable_rule():
    return set_disabled(False)


@app.route('/api/acl/rule/update', methods=['POST'])
@locked
def update_rule():
    data = json_body()
    found = lookup(data)
    if found is None:
        return not_found()
    d, rule = found
    fields: dict[str, str] = {}
    checks = (
        ('mac', lambda v: validators.mac(v) if v else ''),
        ('interface', validators.interface),
        ('action', validators.action),
        ('comment', lambda v: validators.comment(v, allow_empty=True)),
    )
    for field, check in checks:
        if field not in data or data[field] == rule[field]:
            continue
        try:
            value = check(data[field])
        except ValueError as e:
            return bad(field, str(e))
        if value == rule[field]:
            continue
        if not value and field in ('mac', 'interface'):
            return bad(field, f'clearing {field} not supported')
        fields[field] = value
    if fields:
        try:
            d.update_rule(rule['id'], fields)
        except RouterError as e:
            logger.log('error', d.name, f"edit id={rule['id']} failed: {e}")
            after_write([d])
            return router_error()
        logger.log('info', d.name, f"edit id={rule['id']} {fields} -> ok")
        after_write([d])
    return jsonify({'success': True})


@app.route('/api/acl/interfaces', methods=['GET'])
def get_interfaces():
    return jsonify(
        sorted(
            {
                r['interface']
                for r in [*all_rules(), *(master.load(store) or [])]
                if r['interface']
            },
        ),
    )


def verdict_entry(name: str, rules: list[dict], mac: str, interface: str):
    verdict, index, reason = evaluate(rules, mac, interface)
    rule = None if index is None else {
        k: rules[index][k]
        for k in ('id', 'number', 'mac', 'interface', 'action', 'comment')
    }
    return {
        'device': name, 'verdict': verdict, 'reason': reason, 'rule': rule,
    }


@app.route('/api/acl/check', methods=['POST'])
def check_mac():
    data = json_body()
    try:
        mac = validators.mac(data.get('mac'))
    except ValueError as e:
        return bad('mac', str(e))
    try:
        interface = validators.master_interface(data.get('interface', ''))
    except ValueError as e:
        return bad('interface', str(e))
    lists = networks.lists(networks.load(store)[1])
    results: list[dict] = []
    for d in devices:
        if d.name not in acl or d.name in failed:
            results.append({'device': d.name, 'error': 'router error'})
            continue
        local = networks.local_iface(interface, lists.get(d.name, {}))
        if local is None:
            results.append(
                {'device': d.name, 'error': 'network not on this router'},
            )
            continue
        results.append(verdict_entry(d.name, acl[d.name], mac, local))
    rules = master.load(store)
    if rules is not None:
        numbered = [{**r, 'number': i} for i, r in enumerate(rules)]
        results.append(verdict_entry('master', numbered, mac, interface))
    return jsonify({'results': results})


@app.route('/api/master', methods=['GET'])
def get_master():
    return jsonify(master_body())


def master_body() -> dict:
    rules = master.load(store)
    status: dict[str, dict] = {m['id']: {} for m in rules or []}
    extra: dict[str, list[dict]] = {}
    order_drift: dict[str, bool] = {}
    errors: dict[str, str] = {}
    views = device_views(rules or [], [d.name for d in devices])
    lists = networks.lists(networks.load(store)[1])
    for d in devices:
        order_drift[d.name] = False
        mine = acl.get(d.name)
        if mine is None or d.name in failed:
            errors[d.name] = 'router error'
            extra[d.name] = []
            for state in status.values():
                state[d.name] = {'state': 'unknown'}
            continue
        if rules is None:
            extra[d.name] = []
            continue
        view = views[d.name]
        states, extra[d.name] = sync.status(view, mine)
        order_drift[d.name] = sync.order_drift(view, mine)
        used = {key_of(r): r for r in lastused.decorate(store, mine)}
        local = {m['id']: m for m in view}
        kept = {key_of(m): m['id'] for m in view}
        for m in rules:
            if m['id'] not in local:
                key = networks.local_key(key_of(m), lists.get(d.name, {}))
                if key is None:
                    status[m['id']][d.name] = {'state': 'no_network'}
                    continue
                live = [r['disabled'] for r in mine if key_of(r) == key]
                status[m['id']][d.name] = {
                    'state': 'twin', 'of': kept[key],
                    'disagrees': m['disabled'] != local[kept[key]]['disabled'],
                    # the router's own value: it may differ from both
                    'router_disabled': all(live) if live else None,
                }
                continue
            state = states[m['id']]
            if state['state'] in ('in_sync', 'differs'):
                state.update(
                    {
                        f: used[key_of(local[m['id']])][f]
                        for f in lastused.FIELDS
                    },
                )
            status[m['id']][d.name] = state
    return {
        'initialised': rules is not None,
        'rules': rules or [],
        'devices': [d.name for d in devices],
        'status': status,
        'extra': extra,
        'order_drift': order_drift,
        'errors': errors,
    }


def storage_error(what: str, e: sqlite3.Error):
    logger.log('error', 'backend', f'{what} failed: {e!r}', stdout=True)
    return jsonify({'success': False, 'error': 'storage error'}), 502


def commit_master(rules: list[dict], router_comments: bool = False):
    """Validate and store the master with its snapshot; an error response,
    or None on success."""
    try:
        master.validate(rules, router_comments, tokens=True)
    except ValueError as e:
        return bad('rules', str(e))
    try:
        save_master(rules, router_comments)
    except RouterError:
        return router_error()
    except sqlite3.Error as e:
        return storage_error('master write', e)
    return None


def import_preview() -> dict | None:
    """Merge of the devices' fresh ACLs, or None if a fetch failed."""
    for d in devices:
        try:
            refetch_acl(d)
        except Exception as e:
            logger.log('error', d.name, f'refetch failed: {e!r}')
            return None
    return master.merge_import(
        {d.name: acl[d.name] for d in devices}, [d.name for d in devices],
    )


def require_devices() -> None:
    """With no router there is nothing to read; an import would store an
    empty master."""
    if not devices:
        raise routers.DeviceError(409, 'no_devices')


@app.route('/api/master/import/preview', methods=['POST'])
@locked
def master_import_preview():
    require_devices()
    preview = import_preview()
    if preview is None:
        return router_error()
    return jsonify(preview)


@app.route('/api/master/import', methods=['POST'])
@locked
def master_import():
    require_devices()
    data = json_body()
    if master.load(store) is not None and data.get('replace') is not True:
        return jsonify(
            {'success': False, 'error': 'master already initialised'},
        ), 409
    preview = import_preview()
    if preview is None:
        return router_error()
    try:
        rules = master.apply_choices(preview, data.get('choices', {}))
    except ValueError as e:
        return bad('choices', str(e))
    if rules is None:
        return jsonify(
            {'success': False, 'error': 'unresolved conflicts'},
        ), 409
    g.summary = 'import master list'
    # A rule that survives a replace keeps its id, so its origin row stays.
    old_ids = {key_of(r): r['id'] for r in master.load(store) or []}
    rules = [{**r, 'id': old_ids.get(key_of(r), r['id'])} for r in rules]
    sources = {key_of(r): r['sources'] for r in preview['rules']}
    g.origin = {'kind': 'import'}
    g.origin_by_id = {r['id']: {'sources': sources[key_of(r)]} for r in rules}
    failure = commit_master(rules, router_comments=True)
    if failure is not None:
        return failure
    socketio.emit('master_update', master_body())
    return jsonify({'success': True, 'count': len(rules)})


def master_iface(value: object) -> str:
    """A master rule's interface: a plain one, or the token of a network
    that exists."""
    interface = validators.master_interface(value)
    network = networks.network_of(interface)
    if network is not None and network not in {
        n['id'] for n in networks.load(store)[0]
    }:
        raise ValueError('unknown network')
    return interface


MASTER_CHECKS: dict[str, Callable] = {
    'mac': lambda v: v if v == '' else validators.mac(v),
    'interface': master_iface,
    'action': validators.action,
    'comment': lambda v: validators.comment(v, allow_empty=True),
    'disabled': lambda v: validators.flag(v, 'disabled'),
}


def master_rule_fields(data: dict, names: tuple[str, ...], required: bool):
    """(validated fields, None) or (None, 400 response)."""
    fields: dict = {}
    for name in names:
        if name not in data:
            if required:
                return None, bad(name, f'{name} is required')
            continue
        try:
            fields[name] = MASTER_CHECKS[name](data[name])
        except ValueError as e:
            return None, bad(name, str(e))
    return fields, None


def master_conflict(error: str):
    return jsonify({'success': False, 'error': error}), 409


def next_present(
    rules: list[dict], rule: dict, device_rules: list[dict],
) -> dict | None:
    """The earliest device rule that belongs to any master rule after
    `rule`: where `rule` goes before. Not the next master rule's own
    device rule, as a drifted device can hold a later one first."""
    position = next(i for i, m in enumerate(rules) if m['id'] == rule['id'])
    later = {key_of(m) for m in rules[position + 1:]}
    return next((r for r in device_rules if key_of(r) in later), None)


def move_target(
    rules: list[dict], rule: dict, device_rules: list[dict],
) -> dict | None:
    """The device rule that the device's rule for `rule` has to move before,
    or None if it already sits before it."""
    anchor = next_present(rules, rule, device_rules)
    mine = next(
        i for i, r in enumerate(device_rules)
        if key_of(r) == key_of(rule)
    )
    if anchor is None or mine < device_rules.index(anchor):
        return None
    return anchor


def rule_ops(
    d: Device, rules: list[dict], old_key: tuple | None, rule: dict | None,
    previous_key: tuple | None = None, move: bool = False,
) -> tuple[str, list[dict]]:
    """The result and the ops that make device `d` match the master change,
    using its fresh ACL (acl[d.name]). `rule` is the new master rule, None
    for a delete. A device rule already holding the new key is adopted and
    the old-key rules are removed. `previous_key` is the key before an
    earlier failed key change; its rules count as old-key rules too. With
    `move`, an existing rule that sits after the next master rule the device
    has is moved before it."""
    if rule is None:
        on_device = [r for r in acl[d.name] if key_of(r) == old_key]
        return (
            'removed' if on_device else 'unchanged',
            [{'op': 'remove', 'id': r['id']} for r in on_device],
        )
    new_key = key_of(rule)
    on_device = [
        r for r in acl[d.name]
        if key_of(r) in (old_key, previous_key) and key_of(r) != new_key
    ]
    adopted = [r for r in acl[d.name] if key_of(r) == new_key]
    ops: list[dict] = []
    removed = False
    if adopted:
        ops += [{'op': 'remove', 'id': r['id']} for r in on_device]
        removed = bool(on_device)
        on_device = adopted
    elif len(on_device) > 1:
        ops += [{'op': 'remove', 'id': r['id']} for r in on_device[1:]]
        on_device = on_device[:1]
    if not on_device:
        anchor = next_present(rules, rule, acl[d.name])
        new_rule = {
            k: rule[k]
            for k in ('mac', 'interface', 'action', 'comment', 'disabled')
        }
        before = anchor and anchor['id']
        ops.append({'op': 'add', 'rule': new_rule, 'before': before})
        return 'added', ops
    updated = removed
    for r in on_device:
        fields = {f: rule[f] for f in sync.RULE_FIELDS if r[f] != rule[f]}
        if fields:
            ops.append({'op': 'set', 'id': r['id'], 'fields': fields})
            updated = True
    target = move_target(rules, rule, acl[d.name]) if move else None
    if target is not None:
        ops.append(
            {'op': 'move', 'id': on_device[0]['id'], 'before': target['id']},
        )
        return 'moved', ops
    return 'updated' if updated else 'unchanged', ops


def verified(
    d: Device, rules: list[dict], old_key: tuple | None, rule: dict | None,
    previous_key: tuple | None = None, move: bool = False,
):
    """After the refetch: a delete left no rule with the key, any other
    change left the rule in_sync (and, with `move`, before the next master
    rule the device has) and no rule with `previous_key`. With `move`
    (candidates) the device must also give the rule's MAC its verdict on
    every interface it or the master knows."""
    if d.name in failed:
        return False
    if rule is None:
        return all(key_of(r) != old_key for r in acl[d.name])
    if any(key_of(r) == previous_key for r in acl[d.name]):
        return False
    state = sync.status(rules, acl[d.name])[0][rule['id']]['state']
    if not move or state != 'in_sync':
        return state == 'in_sync'
    interfaces = {
        '', *(r['interface'] for r in [*rules, *acl[d.name]]),
    }
    return move_target(rules, rule, acl[d.name]) is None and all(
        evaluate(acl[d.name], rule['mac'], i)[0] == rule['action']
        for i in interfaces
    )


def local_args(
    rules: list[dict], old_key: tuple, rule: dict | None,
    previous_key: tuple | None,
) -> dict[
    str, tuple[list[dict], tuple | None, dict | None, tuple | None],
]:
    """Per device, what rule_ops and verified get: the master and the keys
    in the device's vocabulary, and the rule as the device has it. A rule
    whose network the device lacks is None, which removes the device's rule
    of the old key (and does nothing when that has no network either). A
    device whose old or previous key is also the local key of another master
    rule (a twin) has that key dropped: the router's rule stays for the twin
    and the new rule is added or adopted beside it."""
    lists = networks.lists(networks.load(store)[1])
    views = device_views(rules, [d.name for d in devices])
    out: dict = {}
    for name, view in views.items():
        mine = rule and next((r for r in view if r['id'] == rule['id']), None)
        others = {
            networks.local_key(key_of(m), lists.get(name, {}))
            for m in rules if not rule or m['id'] != rule['id']
        }

        def local(key):
            k = networks.local_key(key, lists.get(name, {}))
            return None if k in others else k
        out[name] = (view, local(old_key), mine, local(previous_key))
    return out


def change_master(
    rules: list[dict], old_key: tuple, rule: dict | None,
    previous_key: tuple | None = None, labels: dict[str, str] | None = None,
):
    """Store `rules` as the master (unless it is already stored, as on a
    retry), then push the one rule to every device and verify by refetch.
    200, or 502 if a device failed or did not verify; the master change is
    kept either way. `labels` renames the per-device results and also has
    existing rules moved into the master's order (candidates)."""
    stored = master.load(store)
    if rules == stored:
        fetch_missing()
    else:
        why = twin_conflict(stored or [], rules)
        if why is not None:
            return master_conflict(why)
        failure = commit_master(rules, router_comments=True)
        if failure is not None:
            return failure
    fresh = g.get('fresh', {})
    local = local_args(rules, old_key, rule, previous_key)
    results: list[dict] = []
    changed: list[Device] = []
    for d in devices:
        if d.name not in fresh:
            results.append({'device': d.name, 'error': 'router error'})
            continue
        try:
            result, ops = rule_ops(d, *local[d.name], labels is not None)
            d.execute(ops)
        except (RouterError, ValueError) as e:
            logger.log('error', d.name, f'master write failed: {e}')
            changed.append(d)
            results.append({'device': d.name, 'error': 'router error'})
            continue
        if result != 'unchanged':
            changed.append(d)
        results.append(
            {
                'device': d.name, 'result': (labels or {}).get(result, result),
                'verified': None,
            },
        )
    after_write(changed)
    for r in results:
        if 'result' in r and r['verified'] is None:
            r['verified'] = verified(
                next(d for d in devices if d.name == r['device']),
                *local[r['device']], labels is not None,
            )
        logger.log(
            'info' if r.get('verified') else 'error', r['device'],
            f"{g.summary} -> {r.get('result') or r.get('error')}",
            stdout=True,
        )
    ok = all(r.get('verified') for r in results)
    body: dict = {'success': ok, 'rule': rule, 'results': results}
    if not ok:
        body['error'] = 'router error'
    return jsonify(body), 200 if ok else 502


def master_target(data: dict):
    """(rules, the rule data['id'] names, None) or (None, None, error)."""
    rules = master.load(store)
    if rules is None:
        return None, None, master_conflict('master not initialised')
    rule = next((m for m in rules if m['id'] == data.get('id')), None)
    if rule is None:
        return None, None, not_found()
    return rules, rule, None


def edit_master_rule(
    rules: list[dict], old: dict, new: dict,
    previous_key: tuple | None = None,
):
    """Replace `old` by `new` (409 if the key is taken) and push it."""
    if any(
        key_of(m) == key_of(new) and m['id'] != new['id'] for m in rules
    ):
        return master_conflict(
            'a rule with this MAC, interface and action already exists',
        )
    g.summary = f'edit master rule {master.key_str(key_of(old))}'
    return change_master(
        [new if m['id'] == new['id'] else m for m in rules],
        key_of(old), new, previous_key,
    )


@app.route('/api/master/rule', methods=['POST'])
@locked
def master_rule_create():
    data = json_body()
    rules = master.load(store)
    if rules is None:
        return master_conflict('master not initialised')
    fields, failure = master_rule_fields(
        data, ('mac', 'interface', 'action', 'comment'), required=True,
    )
    if failure is not None:
        return failure
    optional, failure = master_rule_fields(
        data, ('disabled',), required=False,
    )
    if failure is not None:
        return failure
    rule = {'id': uuid.uuid4().hex, 'disabled': False, **fields, **optional}
    if any(key_of(m) == key_of(rule) for m in rules):
        return master_conflict(
            'a rule with this MAC, interface and action already exists',
        )
    rules.insert(sync.insert_index(rules, rule), rule)
    g.summary = f'add master rule {master.key_str(key_of(rule))}'
    return change_master(rules, key_of(rule), rule)


@app.route('/api/master/rule/update', methods=['POST'])
@locked
def master_rule_update():
    data = json_body()
    rules, old, failure = master_target(data)
    if failure is not None:
        return failure
    fields, failure = master_rule_fields(
        data, tuple(MASTER_CHECKS), required=False,
    )
    if failure is not None:
        return failure
    for name in ('mac', 'interface'):
        if old[name] and name in fields and not fields[name]:
            return bad(name, f'clearing {name} not supported')
    new = {**old, **fields}
    previous_key, failure = previous_key_of(
        data, [m for m in rules if m is not old],
    )
    if failure is not None:
        return failure
    if previous_key == key_of(new):
        previous_key = None
    return edit_master_rule(rules, old, new, previous_key)


def previous_key_of(data: dict, rules: list[dict]):
    """(the optional `previous_key` of a retried key change, None) or
    (None, 400). It must not be the key of any of `rules`."""
    if 'previous_key' not in data:
        return None, None
    fields, failure = master_rule_fields(
        data['previous_key'] if isinstance(data['previous_key'], dict) else {},
        ('mac', 'interface', 'action'), required=True,
    )
    if failure is not None:
        return None, bad('previous_key', 'previous_key is invalid')
    key = key_of(fields)
    if any(key_of(m) == key for m in rules):
        return None, bad('previous_key', 'previous_key is in use')
    return key, None


@app.route('/api/master/rule/delete', methods=['POST'])
@locked
def master_rule_delete():
    rules, rule, failure = master_target(json_body())
    if failure is not None:
        return failure
    g.summary = f'delete master rule {master.key_str(key_of(rule))}'
    return change_master(
        [m for m in rules if m is not rule], key_of(rule), None,
    )


@locked
def set_master_disabled(disabled: bool):
    rules, rule, failure = master_target(json_body())
    if failure is not None:
        return failure
    return edit_master_rule(rules, rule, {**rule, 'disabled': disabled})


@app.route('/api/master/rule/disable', methods=['POST'])
def master_rule_disable():
    return set_master_disabled(True)


@app.route('/api/master/rule/enable', methods=['POST'])
def master_rule_enable():
    return set_master_disabled(False)


PLAN_FLAGS = ('dry_run', 'remove_extras', 'accept_verdict_changes')


def plan_options(data: dict, allow_empty: bool = False):
    """({dry_run, remove_extras, accept_verdict_changes, names}, None) or
    (None, 400 response). Applying needs confirm and the preview's state."""
    opts: dict = {}
    for name in PLAN_FLAGS:
        try:
            opts[name] = validators.flag(data.get(name, False), name)
        except ValueError as e:
            return None, bad(name, str(e))
    known = [d.name for d in devices]
    names = data.get('devices', known)
    if not (
        isinstance(names, list) and (names or allow_empty)
        and all(n in known for n in names)
    ):
        return None, bad(
            'devices', 'devices must be a non-empty list of device names',
        )
    opts['names'] = names
    if not opts['dry_run']:
        if data.get('confirm') is not True:
            return None, bad('confirm', 'confirm must be true')
        if not isinstance(data.get('state'), str):
            return None, bad('state', 'state from the preview is required')
        opts['state'] = data['state']
    return opts, None


def plan_ops(
    current: list[dict], target: list[dict], kinds: frozenset | None,
) -> list[dict]:
    return [
        op for op in sync.plan(current, target, remove_extra=True)
        if kinds is None or op['op'] in kinds
    ]


def towards(new_master: list[dict], opts: dict, kinds: frozenset | None):
    """ops_for of reorder and sync: plan to `new_master`, keeping the
    device's extras unless remove_extras."""
    views = device_views(new_master, [d.name for d in devices])

    def ops_for(name: str, current: list[dict]) -> list[dict]:
        target = (
            views[name] if opts['remove_extras']
            else sync.merge_extras(views[name], current)
        )
        return plan_ops(current, target, kinds)
    return ops_for


def fetch_all() -> dict[str, list[dict]]:
    """Every router's fresh ACL; a router that fails is left out."""
    fetched: dict[str, list[dict]] = {}
    for d in devices:
        try:
            refetch_acl(d)
            fetched[d.name] = acl[d.name]
        except Exception as e:
            logger.log('error', d.name, f'refetch failed: {e!r}')
    return fetched


def build_plan(
    old_master: list[dict], new_master: list[dict], opts: dict,
    ops_for: Callable[[str, list[dict]], list[dict]],
    fetched: dict[str, list[dict]],
):
    """Plan the selected routers with `ops_for` on their fresh ACLs.
    Returns (preview, {device: (Device, ops, expected list)})."""
    work: dict[str, tuple[Device, list[dict], list[dict]]] = {}
    entries: list[dict] = []
    for d in devices:
        if d.name not in opts['names']:
            continue
        if d.name not in fetched:
            entries.append({'device': d.name, 'error': 'router error'})
            continue
        current = fetched[d.name]
        ops = ops_for(d.name, current)
        try:
            cmds = [{**op, 'cmd': d.command(op)} for op in ops]
        except ValueError as e:
            logger.log('error', d.name, f'{g.summary} not possible: {e}')
            entries.append({'device': d.name, 'error': 'router error'})
            continue
        expected = sync.simulate(current, ops)
        work[d.name] = (d, ops, expected)
        entries.append(
            {
                'device': d.name, 'ops': cmds,
                'verdict_changes': sync.verdict_changes(current, expected),
            },
        )
    changed = new_master != old_master
    preview = {
        # binds what apply may do to what was shown: flow, options, ops
        'state': sync.state_hash(
            old_master,
            {n: fetched[n] for n in opts['names'] if n in fetched}, {
                'flow': g.summary, 'target': new_master,
                'remove_extras': opts['remove_extras'],
                'names': sorted(opts['names']), 'devices': entries,
                'configured': [
                    [d.name, d.address, d.port, d.username, d.capsman]
                    for d in devices
                ],
            },
        ),
        'master_changes': ['master order changes'] if changed else [],
        'verdict_changes': (
            sync.verdict_changes(old_master, new_master) if changed else []
        ),
        'devices': entries,
    }
    return preview, work


def run_plan(
    old_master: list[dict], new_master: list[dict], opts: dict,
    ops_for: Callable[[str, list[dict]], list[dict]],
    fetched: dict[str, list[dict]], extra: dict | None = None,
):
    """The preview/apply flow shared by reorder, sync and the fixes (and
    later rollback). Preview on dry_run; otherwise apply only if the state
    is unchanged since the preview and every verdict change was accepted,
    then write and refetch: the router's list must equal the one the
    preview simulated. A new master that apply would refuse is refused in
    the preview too."""
    if new_master != old_master:
        try:
            master.validate(new_master, True, tokens=True)
        except ValueError as e:
            return bad('rules', str(e))
        why = twin_conflict(old_master, new_master)
        if why is not None:
            return master_conflict(why)
    preview, work = build_plan(old_master, new_master, opts, ops_for, fetched)
    preview.update(extra or {})
    if opts['dry_run']:
        return jsonify(preview)
    if opts['state'] != preview['state']:
        return jsonify(
            {'success': False, 'error': 'stale', 'preview': preview},
        ), 409
    if not opts['accept_verdict_changes'] and (
        preview['verdict_changes'] or any(
            e.get('verdict_changes') for e in preview['devices']
        )
    ):
        return jsonify(
            {
                'success': False, 'error': 'verdict changes',
                'preview': preview,
            },
        ), 409
    if new_master != old_master:
        failure = commit_master(new_master, router_comments=True)
        if failure is not None:
            return failure
    results: list[dict] = []
    changed: list[Device] = []
    for entry in preview['devices']:
        name = entry['device']
        if name not in work:
            results.append(entry)
            continue
        d, ops, _ = work[name]
        if not ops:
            results.append(
                {'device': name, 'result': 'unchanged', 'verified': True},
            )
            continue
        changed.append(d)
        try:
            d.execute(ops)
        except RouterError as e:
            logger.log('error', name, f'{g.summary} failed: {e}')
            results.append({'device': name, 'error': 'router error'})
            continue
        results.append({'device': name, 'result': 'ok', 'verified': None})
    after_write(changed)
    for r in results:
        if r.get('verified') is None and 'result' in r:
            r['verified'] = r['device'] not in failed and sync.same_rules(
                acl[r['device']], work[r['device']][2],
            )
        logger.log(
            'info' if r.get('verified') else 'error', r['device'],
            f"{g.summary} -> {r.get('result') or r.get('error')}",
            stdout=True,
        )
    ok = all(r.get('verified') for r in results)
    body: dict = {'success': ok, 'results': results}
    if not ok:
        body['error'] = 'router error'
    return jsonify(body), 200 if ok else 502


@app.route('/api/master/order', methods=['POST'])
@locked
def master_order():
    data = json_body()
    opts, failure = plan_options(data)
    if failure is not None:
        return failure
    rules = master.load(store)
    if rules is None:
        return master_conflict('master not initialised')
    if 'order' in data:
        try:
            wanted = validators.order(data['order'])
        except ValueError as e:
            return bad('order', str(e))
        by_id = {r['id']: r for r in rules}
        if set(wanted) != set(by_id):
            return master_conflict('stale order')
        g.summary = 'reorder master (manual)'
        ordered = [by_id[i] for i in wanted]
    else:
        g.summary = 'reorder master'
        ordered = sync.order(rules)
    kinds = frozenset(
        {'move', 'remove'} if opts['remove_extras'] else {'move'},
    )
    return run_plan(
        rules, ordered, opts, towards(ordered, opts, kinds), fetch_all(),
        extra={
            'proposed': [r['id'] for r in ordered],
            'moves': sync.plan(rules, ordered),
        },
    )


@app.route('/api/master/sync', methods=['POST'])
@locked
def master_sync():
    opts, failure = plan_options(json_body())
    if failure is not None:
        return failure
    rules = master.load(store)
    if rules is None:
        return master_conflict('master not initialised')
    g.summary = 'sync devices to master'
    return run_plan(
        rules, rules, opts, towards(rules, opts, None), fetch_all(),
    )


@app.route('/api/networks/link', methods=['POST'])
@locked
def networks_link():
    """Replace the list names of master rules that belong to one network by
    the network's token. A router whose list differs gets the rule under its
    own name in the same previewed plan."""
    opts, failure = plan_options(json_body())
    if failure is not None:
        return failure
    rules = master.load(store)
    if rules is None:
        return master_conflict('master not initialised')
    nets, members = networks.load(store)
    found = networks.links(rules, members)
    if not found:
        return master_conflict('nothing to link')
    chosen = {r['id']: n for r, n in found}
    names = {n['id']: n['name'] for n in nets}
    new_master: list[dict] = []
    merged: list[str] = []
    kept: dict[tuple, dict] = {}
    for r in rules:
        was = r['interface']
        if r['id'] in chosen:
            r = {**r, 'interface': networks.token(chosen[r['id']])}
        first = kept.get(key_of(r))
        if first is None:
            kept[key_of(r)] = r
            new_master.append(r)
            continue
        label = f"{r['interface']}|{r['action']} (was {was})"
        if first['disabled'] != r['disabled']:
            return master_conflict(
                f"cannot merge {first['mac']}|{first['action']} rules "
                f"{first['interface']} and {label}: one is disabled and "
                'the other is not; make them equal first',
            )
        merged.append(
            f"{label} merged into {first['interface']}"
            + (
                f" (comment {r['comment']!r} dropped)"
                if r['comment'] != first['comment'] else ''
            ),
        )
    g.summary = 'link master rules to networks'
    return run_plan(
        rules, new_master, opts, towards(new_master, opts, None), fetch_all(),
        extra={
            # tokens against list names are not a change of any verdict
            'verdict_changes': [],
            'master_changes': [
                f"{r['interface']} -> network {names[n]}" for r, n in found
            ] + merged,
        },
    )


def current_findings(rules: list[dict]) -> list[dict]:
    """Findings from the cached ACLs; a router that failed is left out."""
    cached = {
        d.name: acl[d.name] for d in devices
        if d.name in acl and d.name not in failed
    }
    return sync.findings(rules, cached, device_views(rules, list(cached)))


@app.route('/api/master/inconsistencies', methods=['GET'])
def master_inconsistencies():
    rules = master.load(store)
    found = [] if rules is None else current_findings(rules)
    counts: dict[str, int] = {}
    for f in found:
        counts[f['type']] = counts.get(f['type'], 0) + 1
    return jsonify(
        {
            'findings': found, 'counts': counts,
            'safe': sum(f['type'] in sync.SAFE_TYPES for f in found),
        },
    )


@app.route('/api/master/fix', methods=['POST'])
@locked
def master_fix():
    data = json_body()
    opts, failure = plan_options(data)
    if failure is not None:
        return failure
    if not isinstance(data.get('finding_id'), str):
        return bad('finding_id', 'finding_id is required')
    if not isinstance(data.get('option'), str):
        return bad('option', 'option is required')
    rules = master.load(store)
    if rules is None:
        return master_conflict('master not initialised')
    fetched = fetch_all()
    views = device_views(rules, list(fetched))
    finding = next(
        (
            f for f in sync.findings(rules, fetched, views)
            if f['id'] == data['finding_id']
        ), None,
    )
    if finding is None:
        return master_conflict('stale finding')
    if data['option'] not in [o['id'] for o in finding['options']]:
        return not_found('option not found')
    if (
        finding['device'] and data['option'] != 'remove_from_master'
        and 'devices' not in data
    ):
        opts['names'] = [finding['device']]
    g.summary = f"fix {finding['id']} {data['option']}"
    if data['option'] == 'adopt':
        g.origin = {
            'kind': 'fix_adopt', 'device': finding['device'],
            'interface': finding['rule']['interface'],
        }
    chosen = finding
    if data['option'] == 'adopt':
        # the router's list name becomes its network, if it has one
        lists = networks.lists(networks.load(store)[1])
        chosen = {
            **finding, 'rule': {
                **finding['rule'], 'interface': networks.globalize(
                    finding['rule']['interface'],
                    lists.get(finding['device'], {}),
                ),
            },
        }
    new_master, ops_for = sync.resolve(
        rules, chosen, data['option'],
        uuid.uuid5(uuid.NAMESPACE_OID, finding['id']).hex, views,
    )
    label = next(
        o['label'] for o in finding['options'] if o['id'] == data['option']
    )
    return run_plan(
        rules, new_master, opts, ops_for, fetched,
        extra={
            'master_changes': (
                [f"{finding['description']}: {label}"]
                if new_master != rules else []
            ),
            'finding': finding,
        },
    )


@app.route('/api/master/fix-all', methods=['POST'])
@locked
def master_fix_all():
    opts, failure = plan_options(json_body())
    if failure is not None:
        return failure
    rules = master.load(store)
    if rules is None:
        return master_conflict('master not initialised')
    fetched = fetch_all()
    views = device_views(rules, list(fetched))
    g.summary = 'apply all safe fixes'
    return run_plan(
        rules, rules, opts,
        sync.fix_all(rules, sync.findings(rules, fetched, views), views),
        fetched,
    )


def net_error(e: networks.NetError):
    return jsonify({'success': False, 'error': str(e)}), e.status


def after_network_change(what: str) -> None:
    logger.log('info', 'backend', f'network: {what}', stdout=True)
    socketio.emit('master_update', master_body())
    socketio.emit('candidates_update', candidate_list())


NO_LIST: dict = {'vlan_ids': [], 'ssids': [], 'interfaces': [], 'label': None}


def member_view(m: dict, found: dict[str, dict | None]) -> dict:
    """A member row with what its list shows on the router now: `gone` (the
    device is no longer configured), `unknown` (its tables were never
    read), `stale` (the list is not on the router) or `ok`."""
    lists = (found.get(m['device']) or {'lists': []})['lists']
    item = next((i for i in lists if i['list'] == m['list']), None)
    state = (
        'gone' if m['device'] not in found
        else 'unknown' if found[m['device']] is None
        else 'ok' if item else 'stale'
    )
    return {
        'device': m['device'], 'list': m['list'], 'state': state,
        **{k: (item or NO_LIST)[k] for k in NO_LIST},
    }


def device_view(
    name: str, found: dict | None, members: list[dict],
) -> dict:
    """A router's lists, each with its network id and `mapped`: True,
    False or `ignored`; `state` `unknown`, `new` (no member row yet) or
    `ok`; `read_failed` when the last refresh did not read all of it."""
    mine = {m['list']: m for m in members if m['device'] == name}
    return {
        'name': name,
        'state': 'unknown' if found is None else 'ok' if mine else 'new',
        'lists': [
            {
                **i, 'network': mine[i['list']]['network']
                if i['list'] in mine else None,
                'mapped': (
                    'ignored' if i['list'] in mine
                    and mine[i['list']]['network'] is None
                    else i['list'] in mine
                ),
            } for i in (found or {'lists': []})['lists']
        ],
        'unlisted': (found or {'unlisted': []})['unlisted'],
        'read_failed': name in net_failed,
    }


def networks_body() -> dict:
    found = found_networks()
    nets, members = networks.load(store)
    rules = master.load(store) or []
    proposals = networks.propose(
        found, [d.name for d in devices], nets, members,
    )
    return {
        'networks': [
            {
                'id': n['id'], 'token': networks.token(n['id']),
                'name': n['name'],
                'rules': sum(
                    r['interface'] == networks.token(n['id']) for r in rules
                ),
                'members': [
                    member_view(m, found) for m in members
                    if m['network'] == n['id']
                ],
                'missing_on': [
                    d for d, f in found.items() if f is not None
                    and not any(
                        m['device'] == d and m['network'] == n['id']
                        for m in members
                    )
                ],
            } for n in nets
        ],
        'devices': [
            device_view(name, f, members) for name, f in found.items()
        ],
        'proposals': proposals, 'pending': len(proposals),
        'links': [
            {'rule': r['id'], 'interface': r['interface'], 'network': n}
            for r, n in networks.links(rules, members)
        ],
        'unknown_tokens': sorted(
            {
                r['interface'] for r in rules
                if (n := networks.network_of(r['interface'])) is not None
                and n not in {x['id'] for x in nets}
            },
        ),
    }


@app.route('/api/networks', methods=['GET'])
def get_networks():
    return jsonify(networks_body())


def network_write(what: str, change: Callable[[dict], dict | None]):
    """Run one DB-only network change under the write lock, in one store
    transaction with the twin check; `change` raises NetError and returns
    extra response fields. A change that makes two master rules the same rule
    on a router (a twin pair there that was not) is refused with
    `makes_twin_rules` and rolled back whole."""
    data = json_body()
    with write_lock:
        try:
            with store.transaction():
                rules = master.load(store) or []
                before = networks.lists(networks.load(store)[1])
                extra = change(data)
                after = networks.lists(networks.load(store)[1])
                if networks.twin_pairs(rules, after) - networks.twin_pairs(
                    rules, before,
                ):
                    raise networks.NetError(409, 'makes_twin_rules')
        except networks.NetError as e:
            return net_error(e)
    after_network_change(what)
    return jsonify({'success': True, **(extra or {})})


@app.route('/api/networks', methods=['POST'])
def network_create():
    return network_write(
        'create', lambda data: {
            'network': networks.create(store, data.get('name')),
        },
    )


@app.route('/api/networks/update', methods=['POST'])
def network_update():
    return network_write(
        'rename', lambda data: networks.rename(
            store, data.get('id'), data.get('name'),
        ),
    )


def delete_network(data: dict) -> None:
    nid = networks.require(store, data.get('id'))
    if any(
        r['interface'] == networks.token(nid) for r in master.load(store) or []
    ):
        raise networks.NetError(409, 'network_in_use')
    networks.delete(store, nid)


@app.route('/api/networks/delete', methods=['POST'])
def network_delete():
    return network_write('delete', delete_network)


@app.route('/api/networks/member', methods=['POST'])
def network_member():
    return network_write(
        'member', lambda data: networks.confirm(
            store, [{
                'device': data.get('device'), 'list': data.get('list'),
                'network': data.get('network'),
            }], found_networks(),
        ),
    )


@app.route('/api/networks/member/delete', methods=['POST'])
def network_member_delete():
    return network_write(
        'unassign', lambda data: networks.delete_member(
            store, data.get('device'), data.get('list'),
        ),
    )


@app.route('/api/networks/confirm', methods=['POST'])
def network_confirm():
    return network_write(
        'confirm', lambda data: networks.confirm(
            store, data.get('items'), found_networks(),
        ),
    )


HISTORY_PAGE = 50  # int: snapshots per page unless `limit` is given
HISTORY_MAX_PAGE = 200  # int: largest allowed `limit`


def page_arg(name: str, default: int, low: int, high: int | None = None):
    """(int, None) from the query string or (None, 400 response)."""
    raw = request.args.get(name, str(default))
    if not (raw.isascii() and raw.isdigit()) or not (
        low <= int(raw) and (high is None or int(raw) <= high)
    ):
        bound = f'between {low} and {high}' if high else f'>= {low}'
        return None, bad(name, f'{name} must be a whole number {bound}')
    return int(raw), None


@app.route('/api/history', methods=['GET'])
def list_history():
    limit, failure = page_arg('limit', HISTORY_PAGE, 1, HISTORY_MAX_PAGE)
    if failure is not None:
        return failure
    offset, failure = page_arg('offset', 0, 0)
    if failure is not None:
        return failure
    summaries = history.list()
    response = jsonify(summaries[offset:offset + limit])
    response.headers['X-Total-Count'] = str(len(summaries))
    return response


def snapshot_or_404(snapshot_id: str):
    snapshot = history.get(snapshot_id)
    if snapshot is None or not isinstance(snapshot['devices'], dict):
        return None, not_found('snapshot not found')
    return snapshot, None


def readable_rules(rules: Any) -> bool:
    """A snapshot list the diff can read: dicts with every snapshot field
    and string id, mac, interface and action."""
    return isinstance(rules, list) and all(
        isinstance(r, dict) and all(f in r for f in SNAPSHOT_FIELDS)
        and all(
            isinstance(r[f], str) for f in ('id', 'mac', 'interface', 'action')
        ) for r in rules
    )


def device_rules_ok(rules: Any) -> bool:
    """A snapshot list that is safe to write back to a router: readable,
    and every rule has valid mac, interface, action, id, comment and
    disabled."""
    if not readable_rules(rules):
        return False
    try:
        for r in rules:
            validators.rule_id(r['id'])
            master.validate([r], router_comments=True)
    except ValueError:
        return False
    return True


def snapshot_master(snapshot: dict) -> dict | None:
    """The snapshot's master, or None if it has none or is unreadable."""
    try:
        master.validate(
            snapshot['master']['rules'], router_comments=True, tokens=True,
        )
    except (KeyError, TypeError, ValueError):
        return None
    return snapshot['master']


@app.route('/api/history/<snapshot_id>', methods=['GET'])
def get_history(snapshot_id):
    snapshot, failure = snapshot_or_404(snapshot_id)
    return failure or jsonify(snapshot)


@app.route('/api/history/<snapshot_id>/diff', methods=['GET'])
@locked
def history_diff(snapshot_id):
    """Snapshot against the routers and the master as they are now."""
    snapshot, failure = snapshot_or_404(snapshot_id)
    if failure is not None:
        return failure
    fetched = fetch_all()
    known = {d.name for d in devices}
    entries: list[dict] = []
    for name, rules in snapshot['devices'].items():
        if name not in known:
            entries.append({'device': name, 'warning': 'no longer configured'})
        elif not readable_rules(rules):
            entries.append({'device': name, 'warning': 'not read in snapshot'})
        elif name not in fetched:
            entries.append({'device': name, 'error': 'router error'})
        else:
            entries.append(
                {
                    'device': name,
                    **sync.diff(rules, snapshot_rules(fetched[name])),
                },
            )
    old = snapshot_master(snapshot)
    return jsonify(
        {
            'id': snapshot['id'], 'devices': entries,
            'master': None if old is None else sync.diff(
                old['rules'], master.load(store) or [],
            ),
        },
    )


@app.route('/api/history/<snapshot_id>/rollback', methods=['POST'])
@locked
def history_rollback(snapshot_id):
    """Make the selected routers (and, if asked, the master) equal to the
    snapshot: content and order, extras removed. Router ids and properties
    Patyk does not model are not restored."""
    snapshot, failure = snapshot_or_404(snapshot_id)
    if failure is not None:
        return failure
    data = json_body()
    saved = snapshot['devices']
    old_master = snapshot_master(snapshot)
    try:
        restore = validators.flag(
            data.get('restore_master', old_master is not None),
            'restore_master',
        )
    except ValueError as e:
        return bad('restore_master', str(e))
    configured = [d.name for d in devices]
    usable = [n for n in configured if device_rules_ok(saved.get(n))]
    asked = data.get('devices', usable)
    if not isinstance(asked, list) or not all(
        isinstance(n, str) for n in asked
    ):
        return bad('devices', 'devices must be a list of device names')
    # names that are not configured (any more) are skipped, not an error
    gone = [n for n in dict.fromkeys([*saved, *asked]) if n not in configured]
    warnings = [
        {'device': name, 'warning': 'no longer configured'} for name in gone
    ] + [
        {
            'device': name, 'warning': (
                'not safe to write back' if readable_rules(saved.get(name))
                else 'not usable in the snapshot'
            ),
        } for name in asked if name in configured and name not in usable
    ]
    data['devices'] = [n for n in asked if n in usable]
    master_only = restore and old_master is not None and not data['devices']
    if not master_only:
        require_devices()
    opts, failure = plan_options(data, allow_empty=master_only)
    if failure is not None:
        return failure
    rules = master.load(store) or []
    target = rules
    if restore and old_master is None:
        warnings.append(
            {'device': None, 'warning': 'snapshot has no master, kept'},
        )
    elif restore:
        target = old_master['rules']
        g.origin = {'kind': 'rollback'}
    g.summary = f'rollback to {snapshot_id}' + (
        '' if restore else ' (master kept)'
    )
    return run_plan(
        rules, target, opts,
        lambda name, current: plan_ops(current, saved[name], None),
        fetch_all(), extra={
            'warnings': warnings,
            'master_changes': (
                ['restore master from the snapshot']
                if target != rules else []
            ),
        },
    )


DETAIL_SNAPSHOTS = 20  # int: snapshots listed in the details of a rule
RULE_FIELDS = ('id', 'mac', 'interface', 'action', 'comment', 'disabled')


def insights_of(mac: str, listed: dict | None) -> dict | None:
    """The insight fields of a MAC for the drawer: those of its candidate
    row, or of a bare MAC that is no candidate."""
    if not mac:
        return None
    (one,) = insights.enrich(
        [listed or {'mac': mac, 'device': None, 'interface': None}],
        insight_ctx(),
    )
    return {k: v for k, v in one.items() if k not in insights.BASE_KEYS}


def details_body(mac: str, focus: str | None) -> dict:
    """Everything the details drawer shows about one MAC, or about one
    master rule that has no MAC (`mac` empty, `focus` its id)."""
    rules = master.load(store) or []
    chosen = [
        (i, m) for i, m in enumerate(rules)
        if (m['mac'] == mac if mac else m['id'] == focus)
    ]
    views = device_views(rules, [d.name for d in devices])
    chosen_ids = {m['id'] for _, m in chosen}
    chosen_keys = {
        n: {key_of(m) for m in v if m['id'] in chosen_ids}
        for n, v in views.items()
    }
    master_keys = {n: {key_of(m) for m in v} for n, v in views.items()}
    status = master_body()['status']
    number = {m['id']: i for i, m in enumerate(rules)}
    # the other twin of a rule without a MAC is not among `chosen`
    for _, m in chosen:
        for state in status[m['id']].values():
            if state['state'] == 'twin':
                i = number[state['of']]
                state['other'] = {
                    'number': i,
                    'rule': {k: rules[i][k] for k in RULE_FIELDS},
                }
    origin = master.origins(store, [m['id'] for _, m in chosen])
    listed = next(
        (c for c in candidates.get_candidates() if mac and c['mac'] == mac),
        None,
    )
    return {
        'mac': mac,
        'focus': focus,
        'rules': [
            {
                'rule': {k: m[k] for k in RULE_FIELDS}, 'number': i,
                'origin': origin.get(m['id']), 'status': status[m['id']],
            } for i, m in chosen
        ],
        'device_rules': [
            {
                'device': r['device'], 'number': r['number'],
                'in_master': key_of(r) in master_keys[r['device']],
                **{k: r[k] for k in RULE_FIELDS},
            } for r in all_rules()
            if (
                r['mac'] == mac if mac
                else key_of(r) in chosen_keys[r['device']]
            )
        ],
        **details(store, mac),
        'findings': [
            {k: f[k] for k in ('id', 'type', 'device', 'description')}
            for f in current_findings(rules)
            if f['rule'] and (
                f['rule']['mac'] == mac if mac else f['rule']['id'] == focus
            )
        ],
        'snapshots': history.mentioning(mac, DETAIL_SNAPSHOTS),
        'candidate': listed and {
            k: listed[k]
            for k in ('device', 'interface', 'detail', 'timestamp')
        },
        'poll': poller.status(),
        'insights': insights_of(mac, listed),
    }


@app.route('/api/master/rule/<rule_id>/details', methods=['GET'])
def master_rule_details(rule_id):
    rule = next(
        (m for m in master.load(store) or [] if m['id'] == rule_id), None,
    )
    if rule is None:
        return not_found()
    return jsonify(details_body(rule['mac'], rule_id))


@app.route('/api/mac/<mac>/details', methods=['GET'])
def mac_details(mac):
    try:
        mac = validators.mac(mac)
    except ValueError as e:
        return bad('mac', str(e))
    return jsonify(details_body(mac, None))


@app.route('/api/poll', methods=['POST'])
def poll_now():
    """Queue a poll on the poller thread; it runs there, not in this
    request."""
    if not poller.interval:
        return jsonify({'success': False, 'error': 'poller is off'}), 409
    ticket = poller.request()
    return jsonify({'success': True, 'queued': True, 'ticket': ticket}), 202


@app.route('/api/poll/status', methods=['GET'])
def poll_status():
    return jsonify(poller.status())


@app.route('/healthcheck', methods=['GET'])
def healthcheck():
    return 'OK'


@socketio.on('connect')
def handle_connect():
    # The Socket.IO middleware bypasses before_request.
    if not authorized(request.authorization):
        return False
    emit('acl_update', all_rules())
    emit('candidates_update', candidate_list())


if __name__ == '__main__':
    if poller.interval:
        poller.start()
    socketio.run(app, host='0.0.0.0', port=5000, use_reloader=False)
