"""The poller against the Fake router: one exec per device, read-only, no
sleeping (the wait is stubbed), and a real thread for the store."""
import json
import pathlib
import threading
import time
from datetime import datetime

import pytest
from backend_libs import sightings
from backend_libs.sightings import Poller
from conftest import AUTH
from conftest import CONFIG
from conftest import Fake
from conftest import load_backend
from conftest import post
from samples import AX3_MAC
from samples import AX3_REG
from samples import CAPS_CONNECTED
from samples import CAPS_DISCONNECTED
from samples import CCR_MAC
from samples import CCR_REG
from samples import LEASE
from samples import log_row

NOW = datetime(2026, 12, 14, 12, 0, 0)


class StopLoop(BaseException):
    pass


def sessions(mod):
    return [
        dict(r) for r in mod.store.query(
            'SELECT * FROM sessions ORDER BY id',
        )
    ]


def log_text():
    return (pathlib.Path('logs') / 'patyk.log').read_text()


@pytest.fixture
def polled(mod):
    mod.fake.regs = {
        'r1': [json.dumps(CCR_REG)], 'r2': [json.dumps(AX3_REG)],
    }
    mod.fake.leases = {'r1': [json.dumps(LEASE)]}
    mod.poller.clock = lambda: NOW
    return mod


def test_one_exec_per_device_and_nothing_written_to_a_router(polled):
    before = len(polled.fake.read_attempts)
    result = polled.poller.run_once()
    assert result == {'r1': 'ok', 'r2': 'ok'}
    assert [n for n, _ in polled.fake.polls] == ['r1', 'r2']
    assert polled.fake.writes == []
    assert polled.fake.read_attempts[before:] == []
    assert {s['mac'] for s in sessions(polled)} == {CCR_MAC, AX3_MAC}
    assert polled.store.get_setting('_poll_status') == {
        'time': '2026-12-14 12:00:00', 'devices': result,
    }


def test_a_device_that_is_down_does_not_stop_the_others(polled):
    polled.fake.poll_fail = {'r1'}
    assert polled.poller.run_once() == {'r1': 'router error', 'r2': 'ok'}
    assert [s['mac'] for s in sessions(polled)] == [AX3_MAC]


def test_a_numeric_log_message_does_not_stop_the_poll(polled):
    polled.fake.wifilog = {
        'r1': [
            json.dumps({'time': '2026-12-14 10:00:00', 'message': 7}),
            json.dumps(log_row(CAPS_CONNECTED, '2026-12-14 11:00:00')),
        ],
    }
    assert polled.poller.run_once() == {'r1': 'ok', 'r2': 'ok'}
    assert [s['started'] for s in sessions(polled) if s['mac'] == CCR_MAC] == [
        '2026-12-14 11:00:00',
    ]


def test_a_device_that_crashes_is_marked_and_the_others_still_poll(polled):
    def boom(*args):
        raise ValueError('oops')
    real = polled.poller.devices[0].poll
    polled.poller.devices[0].poll = boom
    try:
        result = polled.poller.run_once()
    finally:
        polled.poller.devices[0].poll = real
    assert result == {'r1': 'error', 'r2': 'ok'}
    assert [s['mac'] for s in sessions(polled)] == [AX3_MAC]
    assert polled.poller.status()['devices'] == result
    assert "r1 - poll crashed: ValueError('oops')" in log_text()


def test_a_down_device_keeps_its_open_sessions(polled):
    polled.poller.run_once()
    polled.fake.poll_fail = {'r1'}
    polled.poller.run_once()
    open_ones = {s['mac'] for s in sessions(polled) if s['ended'] is None}
    assert open_ones == {CCR_MAC, AX3_MAC}


def test_a_failed_registration_section_keeps_sessions_but_ingests_the_rest(
    polled,
):
    polled.poller.run_once()
    polled.fake.poll_err = {('r1', 'reg')}
    polled.fake.regs['r1'] = []
    result = polled.poller.run_once()
    assert result['r1'] == 'partial: reg'
    assert [s['ended'] for s in sessions(polled)] == [None, None]
    lease = polled.store.query(
        'SELECT * FROM sightings WHERE hostname IS NOT NULL',
    )
    assert len(lease) == 1


def test_partial_sections_are_listed_in_order(polled):
    polled.fake.poll_err = {('r1', 'log'), ('r1', 'lease')}
    assert polled.poller.run_once()['r1'] == 'partial: lease, log'


def test_a_failure_is_logged_once_and_the_recovery_once(polled):
    polled.fake.poll_fail = {'r1'}
    polled.poller.run_once()
    polled.poller.run_once()
    assert log_text().count(
        '- error - r1 - poll failed: router unreachable',
    ) == 1
    polled.fake.poll_fail = set()
    polled.poller.run_once()
    polled.poller.run_once()
    assert log_text().count('- info - r1 - poll ok again') == 1
    assert 'r2 - poll' not in log_text()


def test_an_ingest_that_keeps_crashing_is_logged_once_and_never_as_ok(
    polled, monkeypatch,
):
    def boom(*args):
        raise ValueError('oops')
    monkeypatch.setattr('backend_libs.sightings.ingest', boom)
    for _ in range(3):
        assert polled.poller.run_once()['r1'] == 'error'
    assert log_text().count("r1 - poll crashed: ValueError('oops')") == 1
    assert 'poll ok again' not in log_text()


def test_a_partial_poll_is_logged_when_it_starts_and_when_it_ends(polled):
    polled.fake.poll_err = {('r1', 'lease')}
    polled.poller.run_once()
    polled.poller.run_once()
    polled.fake.poll_err = set()
    polled.poller.run_once()
    text = log_text()
    assert text.count('- error - r1 - poll partial: lease') == 1
    assert text.count('r1 - poll ok again') == 1


def test_a_log_line_is_ingested_once_across_polls(polled):
    polled.fake.wifilog = {
        'r1': [json.dumps(log_row(CAPS_CONNECTED, '2026-12-14 11:00:00'))],
    }
    polled.poller.run_once()
    polled.poller.run_once()
    mine = [s for s in sessions(polled) if s['mac'] == CCR_MAC]
    assert [s['started'] for s in mine] == ['2026-12-14 11:00:00']


class At(datetime):
    now_value = datetime(2026, 12, 14, 12, 10, 0)

    @classmethod
    def now(cls, tz=None):
        return cls.now_value


def ccr_sessions(mod):
    return [
        (s['started'], s['ended']) for s in sessions(mod)
        if s['mac'] == CCR_MAC
    ]


def reg_with_uptime(uptime):
    return json.dumps({**CCR_REG, 'uptime': uptime})


def test_a_refresh_between_polls_does_not_duplicate_a_connect(
    polled, monkeypatch,
):
    monkeypatch.setattr(polled, 'datetime', At)
    polled.fake.regs = {'r1': []}
    polled.poller.run_once()
    polled.fake.regs = {'r1': [reg_with_uptime('00:05:00')]}
    polled.fake.wifilog = {
        'r1': [json.dumps(log_row(CAPS_CONNECTED, '2026-12-14 12:05:00'))],
    }
    client = polled.app.test_client()
    assert client.get(
        '/api/candidates/refresh',
        headers=AUTH,
    ).status_code == 200
    assert ccr_sessions(polled) == [('2026-12-14 12:05:00', None)]
    polled.poller.clock = lambda: datetime(2026, 12, 14, 12, 15, 0)
    polled.fake.regs = {'r1': [reg_with_uptime('00:10:00')]}
    polled.poller.run_once()
    assert ccr_sessions(polled) == [('2026-12-14 12:05:00', None)]


def test_a_refresh_between_polls_keeps_the_real_end_of_a_session(
    polled, monkeypatch,
):
    monkeypatch.setattr(polled, 'datetime', At)
    polled.fake.regs = {'r1': [reg_with_uptime('01:00:00')]}
    polled.fake.wifilog = {
        'r1': [json.dumps(log_row(CAPS_CONNECTED, '2026-12-14 11:00:00'))],
    }
    polled.poller.run_once()
    polled.fake.regs = {'r1': []}
    polled.fake.wifilog['r1'].append(
        json.dumps(log_row(CAPS_DISCONNECTED, '2026-12-14 11:30:00')),
    )
    client = polled.app.test_client()
    client.get('/api/candidates/refresh', headers=AUTH)
    assert ccr_sessions(polled) == [
        ('2026-12-14 11:00:00', '2026-12-14 11:30:00'),
    ]
    polled.poller.clock = lambda: datetime(2026, 12, 14, 12, 15, 0)
    polled.poller.run_once()
    assert ccr_sessions(polled) == [
        ('2026-12-14 11:00:00', '2026-12-14 11:30:00'),
    ]


def test_status_before_and_after_a_poll(polled):
    assert polled.poller.status() == {
        'enabled': True, 'interval': 900, 'running': False, 'served': 0,
        'time': None, 'next': None, 'devices': {},
    }
    polled.poller.run_once()
    status = polled.poller.status()
    assert status['time'] == '2026-12-14 12:00:00'
    assert status['devices'] == {'r1': 'ok', 'r2': 'ok'}


def test_running_is_true_during_a_poll_and_next_is_unknown(polled):
    seen = []

    def run_once():
        seen.append((polled.poller.running, polled.poller.status()['next']))
        return {}
    polled.poller.next_at = NOW
    polled.poller.run_once = run_once
    polled.poller.poll()
    assert seen == [(True, None)]
    assert polled.poller.running is False


def test_a_crashing_poll_is_logged_and_does_not_stay_running(polled):
    def boom():
        raise ValueError('oops')
    polled.poller.run_once = boom
    polled.poller.poll()
    assert polled.poller.running is False
    assert "poll crashed: ValueError('oops')" in log_text()


class Wake:
    """Stands in for the Event: records the waits, stops after `stops`."""

    def __init__(self, stops):
        self.calls = []
        self.stops = stops

    def clear(self):
        self.calls.append('clear')

    def wait(self, timeout):
        self.calls.append(('wait', timeout))
        if len([c for c in self.calls if c != 'clear']) >= self.stops:
            raise StopLoop

    def set(self):
        self.calls.append('set')


def test_the_loop_polls_then_waits_the_interval_then_polls_again(polled):
    polled.poller.wake = Wake(stops=2)
    with pytest.raises(StopLoop):
        polled.poller.loop()
    assert polled.poller.wake.calls == [
        'clear', ('wait', 900), 'clear', ('wait', 900),
    ]
    assert [n for n, _ in polled.fake.polls] == ['r1', 'r2', 'r1', 'r2']
    assert polled.poller.next_at == datetime(2026, 12, 14, 12, 15, 0)
    assert polled.poller.status()['next'] == '2026-12-14 12:15:00'


def test_the_loop_survives_a_crashing_poll(polled):
    calls = []

    def run_once():
        calls.append(1)
        raise ValueError('x')
    polled.poller.run_once = run_once
    polled.poller.wake = Wake(stops=3)
    with pytest.raises(StopLoop):
        polled.poller.loop()
    assert len(calls) == 3


def test_a_request_wakes_the_loop(polled):
    assert not polled.poller.wake.is_set()
    polled.poller.request()
    assert polled.poller.wake.is_set()


def test_a_request_is_served_by_a_poll_that_starts_after_it(polled):
    assert [polled.poller.request(), polled.poller.request()] == [1, 2]
    polled.poller.wake = Wake(stops=1)
    with pytest.raises(StopLoop):
        polled.poller.loop()
    assert polled.poller.status()['served'] == 2


def test_a_request_during_a_poll_is_not_served_by_it(polled):
    polled.poller.request()

    def run_once():
        polled.poller.request()
        return {}
    polled.poller.run_once = run_once
    polled.poller.wake = Wake(stops=1)
    with pytest.raises(StopLoop):
        polled.poller.loop()
    assert polled.poller.status()['served'] == 1


def test_a_real_thread_can_poll_and_write_the_store(polled):
    errors = []

    def work():
        try:
            polled.poller.poll()
        except BaseException as e:
            errors.append(e)
    thread = threading.Thread(target=work)
    thread.start()
    thread.join(timeout=5)
    assert not thread.is_alive() and errors == []
    assert {s['mac'] for s in sessions(polled)} == {CCR_MAC, AX3_MAC}


def test_start_runs_the_loop_on_a_daemon_thread(polled):
    ran = threading.Event()
    polled.poller.loop = ran.set
    thread = polled.poller.start()
    assert ran.wait(timeout=5)
    thread.join(timeout=5)
    assert thread.daemon is True


def test_poll_now_queues_and_returns_at_once(mod):
    client = mod.app.test_client()
    reads = len(mod.fake.polls)
    r = post(client, '/api/poll', {})
    assert r.status_code == 202
    assert r.get_json() == {'success': True, 'queued': True, 'ticket': 1}
    assert mod.poller.wake.is_set()
    assert len(mod.fake.polls) == reads
    assert post(client, '/api/poll', {}).get_json()['ticket'] == 2


def test_poll_status_route(mod):
    client = mod.app.test_client()
    body = client.get('/api/poll/status', headers=AUTH).get_json()
    assert body == {
        'enabled': True, 'interval': 900, 'running': False, 'served': 0,
        'time': None, 'next': None, 'devices': {},
    }


def test_poll_routes_need_auth(env):
    client, _ = env
    assert client.post('/api/poll').status_code == 401
    assert client.get('/api/poll/status').status_code == 401


def test_the_default_interval_is_fifteen_minutes(mod):
    assert mod.poller.interval == 900
    assert isinstance(mod.poller, Poller)


def test_the_interval_comes_from_the_config(tmp_path, monkeypatch):
    mod = load_backend(
        tmp_path, monkeypatch, Fake(),
        config_text=CONFIG.replace(
            'private_key_file: x', 'poll_interval: 120',
        ),
    )
    assert mod.poller.interval == 120


def test_zero_turns_the_poller_off_and_poll_now_says_so(tmp_path, monkeypatch):
    mod = load_backend(
        tmp_path, monkeypatch, Fake(),
        config_text=CONFIG.replace('private_key_file: x', 'poll_interval: 0'),
    )
    client = mod.app.test_client()
    r = post(client, '/api/poll', {})
    assert (r.status_code, r.get_json()['error']) == (409, 'poller is off')
    assert not mod.poller.wake.is_set()
    assert client.get(
        '/api/poll/status', headers=AUTH,
    ).get_json()['enabled'] is False


@pytest.mark.parametrize(
    'value', ['-1', '30', '59', '"x"', 'true', 'false', '1.5', 'null'],
)
def test_an_invalid_interval_stops_startup(tmp_path, monkeypatch, value):
    cfg = CONFIG.replace('private_key_file: x', f'poll_interval: {value}')
    with pytest.raises(AssertionError, match='poll_interval'):
        load_backend(tmp_path, monkeypatch, config_text=cfg)


@pytest.mark.parametrize('value', ['0', '60', '900', '86400'])
def test_a_valid_interval_starts(tmp_path, monkeypatch, value):
    cfg = CONFIG.replace('private_key_file: x', f'poll_interval: {value}')
    mod = load_backend(tmp_path, monkeypatch, config_text=cfg)
    assert mod.poller.interval == int(value)


def test_a_poll_is_stamped_before_the_router_is_asked(polled, monkeypatch):
    seen = []
    monkeypatch.setattr(
        sightings, 'ingest', lambda *a: seen.append(a[3:]),
    )
    asking = []
    for d in polled.poller.devices:
        real = d.poll

        def poll(since, real=real):
            time.sleep(0.01)
            asking.append(time.monotonic())
            return real(since)

        monkeypatch.setattr(d, 'poll', poll)
    polled.poller.run_once()
    assert seen[0][1] < asking[0]


def only(mod, name):
    return next(d for d in mod.devices if d.name == name)


def during_poll(monkeypatch, device, change):
    """Run `change` while the poll of `device` is in flight."""
    real = device.poll

    def poll(cursor):
        try:
            return real(cursor)
        finally:
            change()
    monkeypatch.setattr(device, 'poll', poll)


@pytest.mark.parametrize('failure', [False, True])
def test_a_poll_of_a_device_removed_meanwhile_stores_nothing(
    polled, monkeypatch, failure,
):
    r1, r2 = polled.devices
    if failure:
        polled.fake.poll_fail = {'r1'}
    events: list[str] = []
    monkeypatch.setattr(
        polled.poller, 'on_events', lambda name, e: events.append(name),
    )
    during_poll(monkeypatch, r1, lambda: polled.put_devices([r2]))
    assert polled.poller.run_once() == {'r2': 'ok'}
    assert [s['device'] for s in sessions(polled)] == ['r2']
    assert list(polled.store.get_setting('_poll_cursor') or {}) in ([], ['r2'])
    assert 'r1' not in polled.poller.states
    assert events == ['r2']


def test_a_poll_of_a_replaced_device_does_not_set_the_new_ones_status(
    polled, monkeypatch,
):
    polled.poller.run_once()
    r1 = only(polled, 'r1')
    again = polled.cm.build(polled.store.config_dict()['devices'][0])
    polled.fake.poll_fail = {'r1'}
    during_poll(
        monkeypatch, r1,
        lambda: polled.put_devices([again, only(polled, 'r2')]),
    )
    assert polled.poller.run_once() == {'r1': 'ok', 'r2': 'ok'}
    assert polled.store.get_setting('_poll_status')['devices'] == {
        'r1': 'ok', 'r2': 'ok',
    }


def test_a_device_added_during_a_poll_has_no_status_yet(polled, monkeypatch):
    new = polled.cm.build(
        {'name': 'r3', 'address': '192.0.2.3', 'capsman': True, 'wifi': False},
    )
    during_poll(
        monkeypatch, only(polled, 'r1'),
        lambda: polled.put_devices([*polled.devices[:2], new]),
    )
    assert polled.poller.run_once() == {'r1': 'ok', 'r2': 'ok'}
    assert [n for n, _ in polled.fake.polls] == ['r1', 'r2']
