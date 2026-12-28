"""Device management: the runtime plumbing and the /api/devices routes."""
import io
import json
import sqlite3
import threading

import pytest
from backend_libs.device import Device
from backend_libs.device import RouterError
from backend_libs.device import RouterUnreachable
from backend_libs.sightings import CURSOR
from backend_libs.sightings import POLL_STATUS
from conftest import AUTH
from conftest import binary_key
from conftest import CONFIG
from conftest import load_backend
from conftest import MAC
from conftest import post
from conftest import row as acl_row
from samples import CAPS_CONNECTED
from samples import CCR_REG
from samples import LEASE
from samples import log_row

REAL_RUN = Device.run  # before load_backend replaces it with the fake
NEW = {
    'name': 'r3', 'address': '192.0.2.3', 'capsman': False, 'wifi': True,
}  # dict: a devices row in config.yaml's shape


class SpyLock:
    """write_lock that notes each acquire in `events`."""

    def __init__(self, events):
        self.events = events
        self.lock = threading.Lock()

    def __enter__(self):
        self.events.append('lock')
        self.lock.acquire()

    def __exit__(self, *exc):
        self.lock.release()


class SpyBody(io.BytesIO):
    def __init__(self, events):
        super().__init__(b'{}')
        self.events = events

    def read(self, *args):
        self.events.append('read')
        return super().read(*args)

    def readinto(self, buffer):
        self.events.append('read')
        return super().readinto(buffer)


@pytest.mark.parametrize('url', ['/api/acl/disable', '/api/networks'])
def test_the_body_is_read_before_the_write_lock(mod, monkeypatch, url):
    events: list[str] = []
    monkeypatch.setattr(mod, 'write_lock', SpyLock(events))
    mod.app.test_client().post(
        url, input_stream=SpyBody(events), content_length=2,
        content_type='application/json', headers=AUTH,
    )
    assert 'read' in events and 'lock' in events
    assert events.index('read') < events.index('lock')
    assert events[events.index('lock'):] == ['lock']


@pytest.mark.parametrize(
    'method, url', [
        ('get', '/api/candidates/refresh'),
        ('post', '/api/master/import/preview'),
        ('get', '/api/history/{id}/diff'),
    ],
)
def test_routes_that_read_routers_take_the_write_lock(
    mod, monkeypatch, method, url,
):
    client = mod.app.test_client()
    events: list[str] = []
    saved = mod.history.save(
        {'r1': []}, None, {'action': 'x', 'summary': 'x'},
    )
    monkeypatch.setattr(mod, 'write_lock', SpyLock(events))
    r = getattr(client, method)(url.format(id=saved), headers=AUTH)
    assert r.status_code == 200
    assert events == ['lock']


def test_a_device_put_at_runtime_is_hooked_and_seen_by_the_poller(mod):
    new = mod.cm.build(NEW)
    mod.put_devices([*mod.devices, new])
    assert new.before_write is mod.ensure_snapshot
    assert mod.poller.devices is mod.devices
    assert mod.poller.devices[-1] is new


def test_build_returns_none_for_a_row_patyk_skips(mod):
    assert mod.cm.build({'name': 'r3', 'address': '192.0.2.3'}) is None


def test_refresh_device_reads_only_that_router(mod):
    before = len(mod.fake.read_attempts)
    mod.acl.clear()
    mod.refresh_device(mod.devices[1])
    assert mod.fake.read_attempts[before:] == ['r2']
    assert list(mod.acl) == ['r2']


def test_a_plan_is_stale_after_the_device_configuration_changed(env, mod):
    client, fake = env
    fake.acl['r2'] = []
    body = {
        'devices': ['r2'], 'remove_extras': False,
        'accept_verdict_changes': True,
    }
    r = post(
        client, '/api/candidate/allow', {'mac': MAC, 'comment': 'c'},
    )
    assert r.status_code == 200
    r = post(client, '/api/master/import', {})
    assert r.status_code == 200, r.get_json()
    fake.acl['r2'] = []
    state = post(
        client, '/api/master/sync', {**body, 'dry_run': True},
    ).get_json()['state']
    writes = len(fake.writes)
    other = mod.cm.build(
        {**mod.store.config_dict()['devices'][0], 'address': '192.0.2.9'},
    )
    mod.put_devices([other, mod.devices[1]])
    r = post(
        client, '/api/master/sync',
        {**body, 'confirm': True, 'state': state},
    )
    assert (r.status_code, r.get_json()['error']) == (409, 'stale')
    assert len(fake.writes) == writes


ADD = {'name': 'r3', 'address': '192.0.2.3', 'type': 'wifi'}
RULE = acl_row(**{'.id': '*7', 'action': 'reject', 'interface': 'guest'})
ROUTES = [
    '/api/devices/test', '/api/devices', '/api/devices/update',
    '/api/devices/delete',
]  # list[str]: every device POST route


@pytest.fixture
def client(mod):
    mod.fake.acl['r3'] = [RULE]
    mod.fake.acl['new device'] = [RULE]
    return mod.app.test_client()


def config(client):
    return client.get('/api/configuration', headers=AUTH).get_json()


def names(client):
    return [d['name'] for d in config(client)['devices']]


def failing(monkeypatch, exc):
    def run(self, cmd):
        raise exc
    monkeypatch.setattr(Device, 'run', run)


def test_the_device_list(client):
    assert config(client)['devices'][0] == {
        'name': 'r1', 'address': '192.0.2.1', 'port': None, 'username': None,
        'type': 'capsman',
    }
    assert config(client)['devices'][1]['type'] == 'wifi'


def test_an_added_device_is_last_and_loaded(client, mod):
    r = post(client, '/api/devices', ADD)
    assert (r.status_code, r.get_json()) == (
        200, {
            'success': True, 'in_history': False, 'loaded': True,
            'device': {**ADD, 'port': None, 'username': None},
        },
    )
    assert names(client) == ['r1', 'r2', 'r3']
    rules = client.get('/api/acl', headers=AUTH).get_json()
    assert [(x['device'], x['id']) for x in rules][-1] == ('r3', '*7')
    assert mod.fake.writes == []
    assert mod.poller.devices[-1].name == 'r3'
    assert 'r3' in mod.net_rows


def test_a_device_added_at_runtime_is_snapshotted_before_a_write(client, mod):
    post(client, '/api/devices', ADD)
    mod.fake.events.clear()
    r = post(client, '/api/acl/disable', {'device': 'r3', 'id': '*7'})
    assert r.status_code == 200
    events = mod.fake.events
    assert events.index(('read', 'r3')) < events.index(('write', 'r3'))
    snap = mod.history.get(mod.history.list()[0]['id'])
    assert snap['devices']['r3'][0]['disabled'] is False


def test_the_next_poll_includes_an_added_device(client, mod):
    post(client, '/api/devices', ADD)
    assert mod.poller.run_once() == {'r1': 'ok', 'r2': 'ok', 'r3': 'ok'}


def test_adding_does_not_change_the_master(client, mod):
    assert post(client, '/api/master/import', {}).status_code == 200
    before = mod.master.load(mod.store), mod.networks.load(mod.store)
    mod.fake.acl['r3'] = []
    post(client, '/api/devices', ADD)
    assert (mod.master.load(mod.store), mod.networks.load(mod.store)) == before
    found = client.get(
        '/api/master/inconsistencies', headers=AUTH,
    ).get_json()['findings']
    assert any(f['device'] == 'r3' for f in found)


def test_a_test_stores_nothing(client, mod):
    before = mod.store.config_dict()
    r = post(
        client, '/api/devices/test',
        {'address': '192.0.2.3', 'type': 'wifi', 'port': 2222},
    )
    assert r.get_json() == {'success': True, 'result': 'ok', 'rules': 1}
    assert mod.store.config_dict() == before
    assert [d.name for d in mod.devices] == ['r1', 'r2']
    assert mod.fake.writes == []


def test_a_test_of_a_stored_device_uses_its_values(client, mod):
    r = post(client, '/api/devices/test', {'device': 'r2'})
    assert r.get_json()['result'] == 'ok'
    assert mod.fake.read_attempts[-1] == 'r2'
    assert post(
        client, '/api/devices/test', {'device': 'nope'},
    ).status_code == 404


FAILURES = [
    (RouterUnreachable('unreachable: /secret/key'), 'unreachable'),
    (RouterUnreachable('x /secret/key', 'auth_failed'), 'auth_failed'),
    (RouterUnreachable('x', 'host_key_rejected'), 'host_key_rejected'),
    (RouterUnreachable('x', 'read_failed'), 'read_failed'),
    (RouterUnreachable('x /secret/key', 'error'), 'error'),
    (RouterError('no such command /secret/key'), 'read_failed'),
    (json.JSONDecodeError('/secret/key', '', 0), 'read_failed'),
    (PermissionError('/secret/key'), 'error'),
]


@pytest.mark.parametrize('exc, category', FAILURES)
def test_each_failure_has_a_category_and_no_detail(
    client, mod, monkeypatch, exc, category,
):
    failing(monkeypatch, exc)
    r = post(
        client, '/api/devices/test',
        {'address': '192.0.2.3', 'type': 'wifi'},
    )
    assert (r.status_code, r.get_json()) == (
        200, {'success': False, 'result': category},
    )
    r = post(client, '/api/devices', ADD)
    assert (r.status_code, r.get_json()) == (
        502, {'success': False, 'error': category},
    )
    assert names(client) == ['r1', 'r2']
    assert [d.name for d in mod.devices] == ['r1', 'r2']


INVALID = [
    ('name', 'master'), ('name', 'a/b'), ('name', 7), ('port', 0),
    ('port', 65536), ('port', '22'), ('port', True), ('username', 'admin+ct'),
    ('address', '999.1.1.1'), ('type', 'both'),
]


@pytest.mark.parametrize('field, value', INVALID)
def test_an_invalid_value_is_refused_before_ssh(client, mod, field, value):
    before = len(mod.fake.read_attempts)
    r = post(client, '/api/devices', {**ADD, field: value})
    assert (r.status_code, r.get_json()['field']) == (400, field)
    assert len(mod.fake.read_attempts) == before
    assert names(client) == ['r1', 'r2']


@pytest.mark.parametrize(
    'data, error', [
        ({'name': 'R1'}, 'name_taken'),
        ({'address': '192.0.2.1'}, 'address_taken'),
    ],
)
def test_a_duplicate_is_refused(client, mod, data, error):
    before = len(mod.fake.read_attempts)
    r = post(client, '/api/devices', {**ADD, **data})
    assert (r.status_code, r.get_json()['error']) == (409, error)
    assert len(mod.fake.read_attempts) == before
    assert names(client) == ['r1', 'r2']


@pytest.mark.parametrize('url', ROUTES)
@pytest.mark.parametrize('key', ['private_key_file', 'password'])
def test_secret_fields_are_unknown(client, mod, url, key):
    r = post(client, url, {'zz': 1, key: 'x'})
    assert (r.status_code, r.get_json()) == (
        400, {'success': False, 'error': 'unknown field', 'field': key},
    )
    assert names(client) == ['r1', 'r2']


@pytest.mark.parametrize('url', ROUTES)
def test_the_body_must_be_a_json_object_with_auth(client, mod, url):
    r = client.post(
        url, data=json.dumps(ADD), content_type='text/plain', headers=AUTH,
    )
    assert (r.status_code, r.get_json()['error']) == (
        415, 'JSON body required',
    )
    for body in ('[1]', 'junk'):
        r = client.post(
            url, data=body, content_type='application/json', headers=AUTH,
        )
        assert (r.status_code, r.get_json()['error']) == (
            400, 'JSON object required',
        )
    assert client.post(url, json=ADD).status_code == 401
    wrong = {'Authorization': 'Basic dTpubw=='}
    assert client.post(url, json=ADD, headers=wrong).status_code == 401
    assert names(client) == ['r1', 'r2']


def test_no_response_holds_the_key_path_or_password(tmp_path, monkeypatch):
    text = CONFIG.replace(
        'private_key_file: x', 'private_key_file: /k/id, password: s3cret',
    )
    mod = load_backend(
        tmp_path, monkeypatch, config_text=text, password=None,
    )
    client = mod.app.test_client()
    auth = {'Authorization': 'Basic dTpzM2NyZXQ='}
    failing(monkeypatch, RouterUnreachable('FileNotFoundError /k/id', 'error'))
    answers = [
        client.get('/api/configuration', headers=auth),
        client.post(
            '/api/devices/test',
            json={'address': '192.0.2.3', 'type': 'wifi'}, headers=auth,
        ),
        client.post('/api/devices', json=ADD, headers=auth),
    ]
    monkeypatch.setattr(Device, 'run', lambda s, c: [])
    answers += [
        client.post(
            '/api/devices/test',
            json={'address': '192.0.2.3', 'type': 'wifi'}, headers=auth,
        ),
        client.post('/api/devices', json=ADD, headers=auth),
    ]
    answers += [
        client.post(
            '/api/devices/update', json={'device': 'r3', 'port': 2},
            headers=auth,
        ),
        client.post(
            '/api/devices/delete', json={'device': 'r3', 'confirm': True},
            headers=auth,
        ),
    ]
    assert [a.status_code for a in answers] == [200, 200, 502] + [200] * 4
    for a in answers:
        assert b'/k/id' not in a.data and b's3cret' not in a.data
        assert b'private_key_file' not in a.data


class FailCommit:
    """The connection with every COMMIT failing."""

    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, *args):
        if sql == 'COMMIT':
            raise sqlite3.OperationalError('disk I/O error')
        return self.conn.execute(sql, *args)

    def __getattr__(self, name):
        return getattr(self.conn, name)


def state(mod):
    """What a failed device change must leave as it was."""
    tables = (
        'devices', 'network_members', 'rule_use', 'settings',
        'sessions', 'sightings', 'snapshots',
    )
    return (
        {
            t: [tuple(r) for r in mod.store.query(f'SELECT * FROM {t}')]
            for t in tables
        },
        list(mod.devices), dict(mod.acl), dict(mod.logs.logs),
    )


def test_a_failed_commit_of_an_add_changes_nothing(client, mod, monkeypatch):
    before = state(mod)
    monkeypatch.setattr(mod.store, 'conn', FailCommit(mod.store.conn))
    r = post(client, '/api/devices', ADD)
    assert (r.status_code, r.get_json()) == (
        502, {'success': False, 'error': 'storage error'},
    )
    assert state(mod) == before


def test_add_reports_history_and_a_failed_load(client, mod, monkeypatch):
    mod.history.save({'r3': []}, None, {'summary': 'x'})
    real = mod.fake.run_on

    def run(dev, cmd):
        if ':put ("' in cmd:
            raise RouterUnreachable('down')
        return real(dev, cmd)
    monkeypatch.setattr(mod.fake, 'run_on', run)
    body = post(client, '/api/devices', ADD).get_json()
    assert (body['in_history'], body['loaded']) == (True, False)
    assert names(client) == ['r1', 'r2', 'r3']


def test_without_a_global_username_a_skipped_row_needs_one(
    tmp_path, monkeypatch,
):
    text = CONFIG.replace('username: u, ', '').replace(
        'wifi: false}', 'wifi: false, username: u}',
    )
    mod = load_backend(tmp_path, monkeypatch, config_text=text)
    client = mod.app.test_client()
    assert names(client) == ['r1', 'r2']
    assert [d.name for d in mod.devices] == ['r1']
    r = post(client, '/api/devices/test', {'device': 'r2'})
    assert (r.status_code, r.get_json()['field']) == (400, 'username')
    r = post(client, '/api/devices', ADD)
    assert (r.status_code, r.get_json()['field']) == (400, 'username')


def update(client, device, **fields):
    return post(client, '/api/devices/update', {'device': device, **fields})


def test_a_rename_alone_needs_no_router(client, mod, monkeypatch):
    failing(monkeypatch, RouterUnreachable('down'))
    r = update(client, 'r1', name='r9', port=None, type='capsman')
    assert (r.status_code, r.get_json()) == (
        200, {
            'success': True, 'loaded': True, 'device': {
                'name': 'r9', 'address': '192.0.2.1', 'port': None,
                'username': None, 'type': 'capsman',
            },
        },
    )
    assert names(client) == ['r9', 'r2']
    assert [d.name for d in mod.devices] == ['r9', 'r2']
    assert mod.devices[0].before_write is mod.ensure_snapshot


def test_a_rename_moves_what_memory_and_the_db_hold(client, mod):
    mod.fake.regs = {'r1': [json.dumps(CCR_REG)]}
    mod.fake.leases = {'r1': [json.dumps(LEASE)]}
    mod.fake.wifilog = {
        'r1': [json.dumps(log_row(CAPS_CONNECTED, '2026-12-14 11:00:00'))],
    }
    mod.refresh_all()
    mod.poller.run_once()
    mod.poller.states['r1'] = 'ok'
    mod.failed.add('r1')
    mod.net_failed.add('r1')
    mod.net_rows['r1'] = {'vlan': []}
    old = mod.devices[0]
    reg_read = mod.store.reg_read['r1']
    assert mod.acl['r1'] and mod.leases_now['r1'] and mod.logs.logs['r1']
    assert update(client, 'r1', name='r9').status_code == 200
    for cache in (
        mod.acl, mod.net_rows, mod.leases_now, mod.logs.logs,
        mod.poller.states, mod.store.reg_read,
    ):
        assert 'r9' in cache and 'r1' not in cache
    assert mod.failed == mod.net_failed == {'r9'}
    assert {x['device'] for x in mod.acl['r9']} == {'r9'}
    assert {x['device'] for x in mod.leases_now['r9']} == {'r9'}
    assert mod.logs.logs['r9'].device == 'r9'
    assert mod.store.reg_read['r9'] == reg_read
    assert mod.devices[0] is not old
    candidates = client.get('/api/candidates', headers=AUTH).get_json()
    assert [c['device'] for c in candidates] == ['r9']
    assert 'r9' in mod.store.get_setting(CURSOR)
    assert 'r1' not in mod.store.get_setting(POLL_STATUS)['devices']
    for table in ('sessions', 'sightings'):
        rows = mod.store.query(f'SELECT device FROM {table}')
        assert {x['device'] for x in rows if x['device']} == {'r9'}


@pytest.mark.parametrize(
    'fields', [
        {'address': '192.0.2.9'}, {'port': 22}, {'username': 'u'},
        {'type': 'wifi'},
    ],
)
def test_a_failing_test_keeps_the_old_values(client, mod, monkeypatch, fields):
    before = mod.store.config_dict(), list(mod.devices), dict(mod.acl)
    failing(monkeypatch, RouterUnreachable('x', 'auth_failed'))
    r = update(client, 'r1', **fields)
    assert (r.status_code, r.get_json()['error']) == (502, 'auth_failed')
    assert (mod.store.config_dict(), mod.devices, mod.acl) == before


def test_a_type_change_uses_the_other_path_at_once(client, mod, monkeypatch):
    old = mod.devices[0]
    mod.acl['r1'].append({'id': 'stale'})
    mod.poller.states['r1'] = 'ok'
    commands: list[tuple[str, str]] = []
    real = mod.fake.run_on

    def run(dev, cmd):
        commands.append((dev.name, cmd))
        return real(dev, cmd)
    monkeypatch.setattr(mod.fake, 'run_on', run)
    r = update(client, 'r1', type='wifi', name='r3')
    assert r.get_json()['loaded'] is True
    assert mod.devices[0] is not old
    assert commands and all(
        '/interface/wifi/' in c and 'caps-man' not in c
        for n, c in commands
    )
    assert mod.store.config_dict()['devices'][0] == {
        'name': 'r3', 'address': '192.0.2.1', 'capsman': False, 'wifi': True,
    }
    assert [x['id'] for x in mod.acl['r3']] == ['*7']
    assert 'r1' not in mod.acl and not mod.poller.states


def test_a_snapshot_rolls_back_onto_the_renamed_device(client, mod):
    assert post(
        client, '/api/acl/disable', {'device': 'r1', 'id': '*1'},
    ).status_code == 200
    snap = mod.history.list()[0]['id']
    assert update(client, 'r1', name='r9').status_code == 200
    mod.fake.acl['r9'] = mod.fake.acl.pop('r1')
    body = {'devices': ['r9'], 'accept_verdict_changes': True}
    url = f'/api/history/{snap}/rollback'
    preview = post(client, url, {**body, 'dry_run': True}).get_json()
    assert [e['device'] for e in preview['devices']] == ['r9']
    r = post(
        client, url, {**body, 'confirm': True, 'state': preview['state']},
    )
    assert r.status_code == 200
    assert mod.acl['r9'][0]['disabled'] is False


def test_a_name_in_history_is_refused(client, mod):
    mod.history.save({'gone': []}, None, {'summary': 'x'})
    r = update(client, 'r1', name='gone')
    assert (r.status_code, r.get_json()['error']) == (409, 'name_in_history')
    assert names(client) == ['r1', 'r2']


@pytest.mark.parametrize(
    'device, fields, status', [
        ('nope', {}, 404),
        (None, {}, 404),
        ('r1', {'name': 'R2'}, 409),
        ('r1', {'address': '192.0.2.2'}, 409),
        ('r1', {'port': '22'}, 400),
    ],
)
def test_update_refusals(client, mod, device, fields, status):
    before = len(mod.fake.read_attempts)
    assert update(client, device, **fields).status_code == status
    assert len(mod.fake.read_attempts) == before


def test_an_unchanged_edit_does_nothing(client, mod, monkeypatch):
    failing(monkeypatch, AssertionError('no SSH'))
    sent: list[str] = []
    monkeypatch.setattr(mod.socketio, 'emit', lambda e, d: sent.append(e))
    old = mod.devices[0]
    r = update(
        client, 'r1', name='r1', address='192.0.2.1', port=None,
        username=None, type='capsman',
    )
    assert r.status_code == 200
    assert mod.devices[0] is old and sent == []


def test_a_change_is_announced_and_logged(client, mod, monkeypatch):
    sent: list[str] = []
    monkeypatch.setattr(mod.socketio, 'emit', lambda e, d: sent.append(e))
    update(client, 'r1', name='r9')
    assert sent == ['acl_update', 'candidates_update', 'master_update']
    mod.fake.acl['r9'] = mod.fake.acl['r1']
    update(client, 'r9', port=2)
    post(client, '/api/devices', ADD)
    log = mod.logger.log_file.read_text()
    for line in (
        'device renamed: r1 -> r9', 'device changed: r9', 'device added: r3',
    ):
        assert line in log


@pytest.mark.parametrize('fields', [{'name': 'r9'}, {'port': 2}])
def test_a_failed_commit_of_an_edit_changes_nothing(
    client, mod, monkeypatch, fields,
):
    post(client, '/api/acl/disable', {'device': 'r1', 'id': '*1'})
    before = state(mod)
    monkeypatch.setattr(mod.store, 'conn', FailCommit(mod.store.conn))
    r = update(client, 'r1', **fields)
    assert (r.status_code, r.get_json()['error']) == (502, 'storage error')
    assert state(mod) == before


def test_a_skipped_row_becomes_active_with_a_username(tmp_path, monkeypatch):
    text = CONFIG.replace('username: u, ', '').replace(
        'wifi: false}', 'wifi: false, username: u}',
    )
    mod = load_backend(tmp_path, monkeypatch, config_text=text)
    client = mod.app.test_client()
    assert [d.name for d in mod.devices] == ['r1']
    assert update(client, 'r2', username='x').status_code == 200
    assert [d.name for d in mod.devices] == ['r1', 'r2']
    assert 'r2' in mod.acl


def test_a_rename_keeps_twin_pairs_and_clears_leftovers(client, mod):
    mod.store.execute(
        'INSERT INTO network_members (device, list) VALUES (?, ?)',
        ('r9', 'private'),
    )
    mod.store.execute(
        'INSERT INTO network_members (device, list) VALUES (?, ?)',
        ('r1', 'private'),
    )
    assert update(client, 'r1', name='r9').status_code == 200
    rows = mod.store.query('SELECT device, list FROM network_members')
    assert [tuple(x) for x in rows] == [('r9', 'private')]


def test_a_connection_edit_drops_the_failed_mark(client, mod):
    mod.failed.add('r1')
    mod.net_failed.add('r1')
    mod.fake.fail_log.add('r1')
    assert update(client, 'r1', port=2).status_code == 200
    assert 'r1' not in mod.failed and 'r1' not in mod.net_failed
    assert 'r1' not in mod.logs.logs


def test_a_router_that_never_answered_can_be_renamed(client, mod):
    del mod.logs.logs['r1'], mod.acl['r1'], mod.leases_now['r1']
    mod.failed.add('r1')
    assert update(client, 'r1', name='r9').status_code == 200
    assert mod.failed == {'r9'}
    assert 'r9' not in mod.acl and 'r9' not in mod.logs.logs


def delete(client, device, confirm=True):
    return post(
        client, '/api/devices/delete',
        {'device': device, 'confirm': confirm},
    )


def rows_of(mod, table):
    return [tuple(r) for r in mod.store.query(f'SELECT * FROM {table}')]


@pytest.fixture
def used(client, mod):
    """r1 with every kind of state a device can have, and a master."""
    mod.fake.regs = {'r1': [json.dumps(CCR_REG)]}
    mod.fake.leases = {'r1': [json.dumps(LEASE)]}
    mod.fake.wifilog = {
        'r1': [json.dumps(log_row(CAPS_CONNECTED, '2026-12-14 11:00:00'))],
    }
    assert post(client, '/api/master/import', {}).status_code == 200
    post(client, '/api/acl/disable', {'device': 'r1', 'id': '*1'})
    mod.refresh_all()
    mod.poller.run_once()
    mod.poller.states['r1'] = 'ok'
    mod.failed.add('r1')
    mod.net_failed.add('r1')
    mod.net_rows['r1'] = {'vlan': []}
    mod.store.execute(
        'INSERT INTO network_members (device, list) VALUES (?, ?)',
        ('r1', 'private'),
    )
    mod.store.execute(
        'INSERT OR REPLACE INTO rule_use VALUES (?, ?, ?, ?, ?, ?)',
        ('r1', '*1', '', 'private', 'reject', '2026-01-01 00:00:00'),
    )
    return client


def test_removing_a_device(used, mod, monkeypatch):
    kept = {
        t: rows_of(mod, t)
        for t in ('master_rules', 'snapshots', 'rule_origin', 'sightings')
    }
    open_before = mod.store.query(
        "SELECT * FROM sessions WHERE device='r1' AND ended IS NULL",
    )
    assert all(kept.values()) and open_before
    failing(monkeypatch, AssertionError('no SSH'))
    reads = len(mod.fake.read_attempts)
    assert all((mod.acl['r1'], mod.leases_now['r1'], mod.logs.logs['r1']))
    r = delete(used, 'r1')
    assert (r.status_code, r.get_json()) == (200, {'success': True})
    assert len(mod.fake.read_attempts) == reads
    assert {t: rows_of(mod, t) for t in kept} == kept
    assert [d.name for d in mod.devices] == ['r2']
    for table in ('network_members', 'rule_use'):
        assert not mod.store.query(f"SELECT 1 FROM {table} WHERE device='r1'")
    sessions = mod.store.query("SELECT * FROM sessions WHERE device='r1'")
    assert len(sessions) >= len(open_before)
    assert all(s['ended'] is not None for s in sessions)
    assert 'r1' not in mod.store.get_setting('_rule_use')
    assert 'r1' not in mod.store.get_setting(CURSOR)
    assert 'r1' not in mod.store.get_setting(POLL_STATUS)['devices']
    for cache in (
        mod.acl, mod.net_rows, mod.leases_now, mod.logs.logs,
        mod.poller.states, mod.store.reg_read, mod.failed, mod.net_failed,
    ):
        assert 'r1' not in cache
    assert 'device removed: r1' in mod.logger.log_file.read_text()


def test_a_removed_device_is_absent_everywhere(used, mod):
    mod.failed.discard('r1')
    assert delete(used, 'r1').status_code == 200

    def get(url):
        return used.get(url, headers=AUTH).get_json()
    assert {x['device'] for x in get('/api/acl')} == {'r2'}
    assert get('/api/master')['devices'] == ['r2']
    checked = post(used, '/api/acl/check', {'mac': MAC}).get_json()
    assert [x['device'] for x in checked['results']] == ['r2', 'master']
    assert [d['name'] for d in get('/api/networks')['devices']] == ['r2']
    assert get('/api/candidates') == []
    assert 'r1' not in {
        x['device'] for x in get(f'/api/mac/{MAC}/details')['device_rules']
    }
    preview = post(used, '/api/master/sync', {'dry_run': True}).get_json()
    assert [e['device'] for e in preview['devices']] == ['r2']


@pytest.mark.parametrize(
    'body, status', [
        ({'device': 'r1'}, 400),
        ({'device': 'r1', 'confirm': 1}, 400),
        ({'device': 'nope'}, 400),
        ({'device': 'nope', 'confirm': True}, 404),
        ({'confirm': True}, 404),
    ],
)
def test_delete_refusals(client, mod, body, status):
    assert post(client, '/api/devices/delete', body).status_code == status
    assert names(client) == ['r1', 'r2']


def test_a_failed_commit_of_a_delete_changes_nothing(used, mod, monkeypatch):
    before = state(mod)
    monkeypatch.setattr(mod.store, 'conn', FailCommit(mod.store.conn))
    r = delete(used, 'r1')
    assert (r.status_code, r.get_json()['error']) == (502, 'storage error')
    assert state(mod) == before


@pytest.mark.parametrize('change', ['delete', 'rename'])
def test_a_poll_in_flight_stores_nothing_under_the_old_name(
    client, mod, monkeypatch, change,
):
    mod.fake.regs = {'r1': [json.dumps(CCR_REG)]}
    device = mod.devices[0]
    real = device.poll

    def poll(cursor):
        found = real(cursor)
        if change == 'delete':
            assert delete(client, 'r1').status_code == 200
        else:
            assert update(client, 'r1', name='r9').status_code == 200
        return found
    monkeypatch.setattr(device, 'poll', poll)
    assert 'r1' not in mod.poller.run_once()
    for table in ('sessions', 'sightings'):
        assert not mod.store.query(f"SELECT 1 FROM {table} WHERE device='r1'")
    assert 'r1' not in mod.poller.states
    assert 'r1' not in mod.store.get_setting(POLL_STATUS)['devices']


def test_removing_a_device_lifts_its_twin_conflict(client, mod):
    assert post(client, '/api/master/import', {}).status_code == 200
    net = post(client, '/api/networks', {'name': 'n'}).get_json()['network']
    mod.store.execute(
        'INSERT INTO network_members (device, list, network) '
        'VALUES (?, ?, ?)', ('r1', 'guest', net),
    )
    rule = {'mac': MAC, 'action': 'accept', 'comment': 'c'}
    assert post(
        client, '/api/master/rule', {**rule, 'interface': 'guest'},
    ).status_code == 200
    body = {**rule, 'interface': f'@{net}'}
    r = post(client, '/api/master/rule', body)
    assert r.status_code == 409, r.get_json()
    assert delete(client, 'r1').status_code == 200
    assert post(client, '/api/master/rule', body).status_code == 200


@pytest.mark.parametrize('change', ['add', 'address'])
@pytest.mark.parametrize('flow', ['sync', 'rollback'])
def test_a_plan_previewed_before_a_device_change_is_not_applied(
    client, mod, change, flow,
):
    assert post(client, '/api/master/import', {}).status_code == 200
    post(client, '/api/acl/disable', {'device': 'r1', 'id': '*1'})
    body = {'accept_verdict_changes': True}
    if flow == 'sync':
        url = '/api/master/sync'
    else:
        url = f"/api/history/{mod.history.list()[0]['id']}/rollback"
        body |= {'devices': ['r1'], 'restore_master': False}
    preview = post(client, url, {**body, 'dry_run': True}).get_json()
    if change == 'add':
        assert post(client, '/api/devices', ADD).status_code == 200
    else:
        assert update(client, 'r1', address='192.0.2.9').status_code == 200
    writes = len(mod.fake.writes)
    r = post(
        client, url, {**body, 'confirm': True, 'state': preview['state']},
    )
    assert r.status_code == 409 and r.get_json()['error'] == 'stale'
    assert len(mod.fake.writes) == writes


def test_an_added_again_name_meets_its_history(client, mod):
    post(client, '/api/acl/disable', {'device': 'r1', 'id': '*1'})
    snap = mod.history.list()[0]['id']
    delete(client, 'r1')
    diff = client.get(f'/api/history/{snap}/diff', headers=AUTH).get_json()
    assert diff['devices'][0]['warning'] == 'no longer configured'
    r = post(
        client, '/api/devices',
        {'name': 'r1', 'address': '192.0.2.1', 'type': 'capsman'},
    )
    assert r.get_json()['in_history'] is True
    diff = client.get(f'/api/history/{snap}/diff', headers=AUTH).get_json()
    entry = next(e for e in diff['devices'] if e['device'] == 'r1')
    assert 'warning' not in entry and 'error' not in entry


@pytest.fixture
def empty(client, mod):
    assert delete(client, 'r1').status_code == 200
    assert delete(client, 'r2').status_code == 200
    assert mod.devices == []
    return client


@pytest.mark.parametrize(
    'url, body', [
        ('/api/master/import/preview', {}),
        ('/api/master/import', {'replace': True}),
        ('/api/candidate/allow', {'mac': MAC, 'comment': 'c'}),
        ('/api/candidate/reject', {'mac': MAC, 'comment': 'c'}),
    ],
)
@pytest.mark.parametrize('initialised', [False, True])
def test_no_devices(client, mod, url, body, initialised):
    if initialised:
        assert post(client, '/api/master/import', {}).status_code == 200
    delete(client, 'r1')
    delete(client, 'r2')
    before = mod.master.load(mod.store)
    r = post(client, url, body)
    assert (r.status_code, r.get_json()) == (
        409, {'success': False, 'error': 'no_devices'},
    )
    assert mod.master.load(mod.store) == before


def test_pages_work_with_no_devices(client, mod):
    assert post(client, '/api/master/import', {}).status_code == 200
    post(client, '/api/acl/disable', {'device': 'r1', 'id': '*1'})
    snap = mod.history.list()[0]['id']
    delete(client, 'r1')
    delete(client, 'r2')
    for url in (
        '/api/configuration', '/api/acl', '/api/candidates',
        '/api/candidates/refresh', '/api/acl/interfaces', '/api/master',
        '/api/master/inconsistencies', '/api/networks', '/api/history',
        f'/api/history/{snap}', f'/api/history/{snap}/diff',
        '/api/poll/status', f'/api/mac/{MAC}/details',
    ):
        assert client.get(url, headers=AUTH).status_code == 200, url
    assert client.get('/api/acl', headers=AUTH).get_json() == []
    assert client.get('/api/master', headers=AUTH).get_json()['devices'] == []
    assert post(client, '/api/acl/check', {'mac': MAC}).status_code == 200
    assert post(
        client, '/api/acl/disable', {'device': 'r1', 'id': '*1'},
    ).status_code == 404
    r = post(
        client, '/api/master/rule',
        {'mac': MAC, 'interface': '', 'action': 'accept', 'comment': 'c'},
    )
    assert (r.status_code, r.get_json()['results']) == (200, [])
    assert post(
        client, '/api/master/sync', {'dry_run': True},
    ).get_json()['field'] == 'devices'
    body = {'devices': [], 'dry_run': True}
    r = post(client, f'/api/history/{snap}/rollback', body)
    assert r.status_code == 200
    assert mod.poller.run_once() == {}
    assert mod.fake.writes == [
        ('r1', '/caps-man/access-list/set *1 disabled=yes'),
    ]
    socket = mod.socketio.test_client(mod.app, headers=AUTH)
    assert [m['args'][0] for m in socket.get_received()] == [[], []]


def test_a_restart_with_no_devices(empty, mod, tmp_path, monkeypatch):
    again = load_backend(tmp_path, monkeypatch, config_text=None)
    client = again.app.test_client()
    assert again.devices == []
    assert client.get('/api/acl', headers=AUTH).get_json() == []
    assert names(client) == []


@pytest.mark.parametrize('flag', [None, '1'])
def test_edits_survive_a_restart_with_an_unchanged_config(
    client, mod, tmp_path, monkeypatch, flag,
):
    delete(client, 'r1')
    post(client, '/api/devices', ADD)
    if flag:
        monkeypatch.setenv('PATYK_REIMPORT_CONFIG', flag)
    again = load_backend(tmp_path, monkeypatch, config_text=None)
    assert [d.name for d in again.devices] == ['r2', 'r3']


def test_a_changed_config_with_the_flag_replaces_edits(
    client, mod, tmp_path, monkeypatch,
):
    post(client, '/api/devices', ADD)
    monkeypatch.setenv('PATYK_REIMPORT_CONFIG', '1')
    again = load_backend(
        tmp_path, monkeypatch,
        config_text=CONFIG.replace('192.0.2.2', '192.0.2.22'),
    )
    assert [d.name for d in again.devices] == ['r1', 'r2']


def test_a_binary_key_never_reaches_a_log(
    client, mod, monkeypatch, tmp_path, ssh_server, capsys,
):
    key = binary_key()
    (tmp_path / 'key.der').write_bytes(key)
    post(client, '/api/acl/disable', {'device': 'r1', 'id': '*1'})
    snap = mod.history.list()[0]['id']
    port = ssh_server()
    monkeypatch.setattr(Device, 'run', REAL_RUN)
    mod.cm.cfg.private_key_file = str(tmp_path / 'key.der')
    for d in mod.devices:
        d.address, d.port = '127.0.0.1', port
    r = post(
        client, '/api/devices/test',
        {'address': '127.0.0.1', 'port': port, 'type': 'wifi'},
    )
    assert r.get_json() == {'success': False, 'result': 'error'}
    assert mod.poller.run_once() == {
        'r1': 'router error', 'r2': 'router error',
    }
    mod.refresh_all()
    client.get(f'/api/history/{snap}/diff', headers=AUTH)
    logged = mod.logger.log_file.read_text() + capsys.readouterr().out
    for line in (
        'new device - test failed', 'r1 - poll failed',
        'r1 - refresh failed', 'r1 - refetch failed',
    ):
        assert line in logged
    assert 'UnicodeDecodeError' in logged
    for start in range(0, len(key) - 16, 16):
        assert repr(key[start:start + 16])[2:-1] not in logged


def test_a_rule_on_a_network_shows_no_network_on_an_added_router(client, mod):
    assert post(client, '/api/master/import', {}).status_code == 200
    net = post(client, '/api/networks', {'name': 'n'}).get_json()['network']
    r = post(
        client, '/api/master/rule', {
            'mac': MAC, 'interface': f'@{net}', 'action': 'accept',
            'comment': 'c',
        },
    )
    rule = r.get_json()['rule']['id']
    mod.fake.acl['r3'] = []
    assert post(client, '/api/devices', ADD).status_code == 200
    master = client.get('/api/master', headers=AUTH).get_json()
    assert master['status'][rule]['r3'] == {'state': 'no_network'}
    findings = client.get(
        '/api/master/inconsistencies', headers=AUTH,
    ).get_json()['findings']
    missing = [f for f in findings if f['device'] == 'r3']
    assert missing and all(
        f['rule']['interface'] != f'@{net}' for f in missing
    )


@pytest.mark.parametrize(
    'url', ['/api/devices', '/api/devices/update', '/api/devices/delete'],
)
def test_a_stalled_device_body_does_not_hold_the_write_lock(
    mod, monkeypatch, url,
):
    events: list[str] = []
    monkeypatch.setattr(mod, 'write_lock', SpyLock(events))
    mod.app.test_client().post(
        url, input_stream=SpyBody(events), content_length=2,
        content_type='application/json', headers=AUTH,
    )
    assert events.index('read') < events.index('lock')
    assert events[events.index('lock'):] == ['lock']


def test_a_stalled_test_body_takes_no_lock_at_all(mod, monkeypatch):
    events: list[str] = []
    monkeypatch.setattr(mod, 'write_lock', SpyLock(events))
    mod.app.test_client().post(
        '/api/devices/test', input_stream=SpyBody(events), content_length=2,
        content_type='application/json', headers=AUTH,
    )
    assert 'read' in events and 'lock' not in events


@pytest.mark.parametrize(
    'saved_master, restore', [(False, True), (True, False)],
)
def test_a_rollback_that_needs_a_router_says_there_is_none(
    client, mod, saved_master, restore,
):
    if saved_master:
        assert post(client, '/api/master/import', {}).status_code == 200
    post(client, '/api/acl/disable', {'device': 'r1', 'id': '*1'})
    snap = mod.history.list()[0]['id']
    delete(client, 'r1')
    delete(client, 'r2')
    r = post(
        client, f'/api/history/{snap}/rollback',
        {'dry_run': True, 'restore_master': restore},
    )
    assert (r.status_code, r.get_json()['error']) == (409, 'no_devices')
