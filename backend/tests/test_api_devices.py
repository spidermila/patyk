"""Device management: the runtime plumbing and the /api/devices routes."""
import io
import threading

import pytest
from conftest import AUTH
from conftest import MAC
from conftest import post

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
