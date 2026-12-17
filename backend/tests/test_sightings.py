from datetime import datetime
from datetime import timedelta

import pytest
from backend_libs import sightings
from backend_libs.sightings import duration
from backend_libs.sightings import events
from backend_libs.sightings import ingest
from backend_libs.sightings import merge
from backend_libs.sightings import parse_event
from backend_libs.sightings import signal
from samples import AX3_MAC
from samples import AX3_REG
from samples import CAPS_CONNECTED
from samples import CAPS_DISCONNECTED
from samples import CCR_MAC
from samples import CCR_REG
from samples import LEASE
from samples import LEASE_MAC
from samples import LEASE_NEVER
from samples import LEASE_OLD
from samples import log_row
from samples import OLD_MAC
from samples import WIFI_CONNECTED
from samples import WIFI_DISCONNECTED
from samples import WIFI_ROAMED

NOW = datetime(2026, 12, 14, 12, 0, 0)
STAMP = '2026-12-14 12:00:00'
DAY = 86400


@pytest.mark.parametrize(
    'value, seconds', [
        ('00:00:00', 0),
        ('07:15:42', 7 * 3600 + 15 * 60 + 42),
        ('1970-01-01 00:00:00', 0),
        ('1970-01-03 07:15:42', 2 * DAY + 26142),
        ('1970-01-19 13:20:36', 18 * DAY + 48036),
        ('1970-01-31 23:59:59', 30 * DAY + 86399),
        ('1970-02-03 01:02:03', 33 * DAY + 3723),
        ('1970-03-01 00:00:00', 59 * DAY),
        ('19h7m11s', 68831),
        ('57w7h12m50s', 57 * 7 * DAY + 7 * 3600 + 12 * 60 + 50),
        ('1w2d03:04:05', 9 * DAY + 11045),
        ('2d03:04:05', 2 * DAY + 11045),
        ('1w2d3h4m5s', 9 * DAY + 11045),
        ('4m5s300ms', 245),
        ('1500ms', 1),
        ('300ms', 0),
        ('7s', 7),
    ],
)
def test_duration_forms(value, seconds):
    assert duration(value) == seconds


@pytest.mark.parametrize(
    'value', [
        'never', '', 'abc', '12:34', '1970-01-00 00:00:00',
        '1970-13-01 00:00:00', '1971-01-01 00:00:00', '3h junk', 5, None,
        ['00:00:01'],
    ],
)
def test_duration_junk_is_none(value):
    assert duration(value) is None


@pytest.mark.parametrize(
    'value, dbm', [
        (-58, -58), (0, 0), ('-75', -75), ('-75dBm@6Mbps', -75),
        ('64', 64),
    ],
)
def test_signal_forms(value, dbm):
    assert signal(value) == dbm


@pytest.mark.parametrize('value', ['n/a', '', None, True, [], 1.5])
def test_signal_junk_is_none(value):
    assert signal(value) is None


def event(message, time='2026-12-14 11:00:00'):
    return parse_event((datetime.fromisoformat(time), message))


def test_wifi_lines_carry_the_ssid():
    assert event(WIFI_CONNECTED) == {
        'time': '2026-12-14 11:00:00', 'mac': AX3_MAC, 'event': 'connected',
        'ap': 'wifi131-2g', 'ssid': 'net-2g', 'signal': None,
    }
    assert event(WIFI_DISCONNECTED)['event'] == 'disconnected'
    assert event(WIFI_DISCONNECTED)['ssid'] == 'net-2g'


def test_a_roam_names_the_new_interface_and_ssid():
    got = event(WIFI_ROAMED)
    assert (got['event'], got['ap'], got['ssid']) == (
        'roamed', 'wifi190-5g', 'net-5g',
    )


def test_a_roam_without_an_ssid_has_an_empty_one():
    got = event(f'{AX3_MAC}@w1 roamed to {AX3_MAC}@w2')
    assert (got['ap'], got['ssid']) == ('w2', '')


def test_legacy_lines_have_no_ssid_and_a_signal():
    got = event(CAPS_CONNECTED)
    assert (got['mac'], got['ap'], got['ssid'], got['signal']) == (
        CCR_MAC, 'ap-room-1-2g', '', -75,
    )
    got = event(CAPS_DISCONNECTED)
    assert (got['event'], got['ap'], got['signal']) == (
        'disconnected', 'ap-room-1-2g', -91,
    )


def test_a_lower_case_mac_is_upper_cased():
    assert event(WIFI_CONNECTED.lower().replace('wifi', 'WIFI'))['mac'] == (
        AX3_MAC
    )


@pytest.mark.parametrize(
    'message', [
        'system started', f'{AX3_MAC}@wifi131-2g(net-2g) rejected, forbidden',
        'not-a-mac@wifi131-2g connected',
    ],
)
def test_other_lines_are_not_events(message):
    assert event(message) is None


def test_events_are_newer_than_the_cursor_and_oldest_first():
    rows = [
        log_row(WIFI_DISCONNECTED, '2026-12-14 11:30:00'),
        log_row(WIFI_CONNECTED, '2026-12-14 11:00:00'),
        log_row('unrelated', '2026-12-14 11:45:00'),
        log_row(WIFI_CONNECTED, 'nonsense'),
        {'time': '2026-12-14 11:50:00'},
    ]
    assert [e['time'] for e in events(rows, None)] == [
        '2026-12-14 11:00:00', '2026-12-14 11:30:00',
    ]
    assert [e['time'] for e in events(rows, '2026-12-14 11:00:00')] == [
        '2026-12-14 11:30:00',
    ]
    assert events(rows, '2026-12-14 11:30:00') == []


def empty(**data):
    return {'reg': None, 'lease': None, 'log': [], **data}


def session(
    mac=CCR_MAC, ap='ap-room-1-2g', started='2026-12-14 10:00:00',
    last_seen='2026-12-14 11:45:00', **kw,
):
    return {
        'id': 7, 'mac': mac, 'device': 'r1', 'ap': ap, 'ssid': 'net-iot',
        'started': started, 'ended': None, 'last_seen': last_seen,
        'signal': -70, **kw,
    }


SEEN_LEASE = {**LEASE_NEVER, 'last-seen': '1h'}


def run(open_sessions=(), cursor=None, **data):
    return merge('r1', list(open_sessions), empty(**data), STAMP, cursor)


def test_a_registration_without_a_log_line_starts_at_now_minus_uptime():
    touched, seen, cursor = run(reg=[CCR_REG])
    start = NOW - timedelta(seconds=2 * DAY + 26142)
    (s,) = touched
    assert s == {
        'id': None, 'mac': CCR_MAC, 'device': 'r1', 'ap': 'ap-room-1-2g',
        'ssid': 'net-iot', 'started': start.strftime(sightings.TIME_FORMAT),
        'ended': None, 'last_seen': STAMP, 'signal': -58,
    }
    assert seen[CCR_MAC]['wifi'] == {
        'time': STAMP, 'device': 'r1', 'ap': 'ap-room-1-2g',
        'ssid': 'net-iot', 'signal': -58,
    }
    assert seen[CCR_MAC]['times'][0] == s['started']
    assert cursor is None


def test_the_wifi_registration_uses_signal_not_rx_signal():
    (s,), _, _ = run(reg=[AX3_REG])
    assert (s['mac'], s['signal'], s['ap'], s['ssid']) == (
        AX3_MAC, -41, 'wifi131-2g', 'net-2g',
    )
    assert s['started'] == '2026-11-25 22:39:24'


def test_an_unreadable_uptime_starts_the_session_now():
    (s,), _, _ = run(reg=[{**CCR_REG, 'uptime': 'junk'}])
    assert s['started'] == STAMP


def test_the_same_ap_keeps_the_open_session():
    (s,), seen, _ = run([session()], reg=[CCR_REG])
    assert (s['id'], s['started'], s['last_seen'], s['signal']) == (
        7, '2026-12-14 10:00:00', STAMP, -58,
    )
    assert s['ended'] is None


def test_the_same_ap_updates_the_ssid():
    (s,), _, _ = run([session()], reg=[{**CCR_REG, 'ssid': 'net-main'}])
    assert s['ssid'] == 'net-main'


def test_another_ap_closes_the_old_session_at_its_last_seen():
    old, new = run([session(ap='ap-room-2-2g')], reg=[CCR_REG])[0]
    assert (old['id'], old['ended']) == (7, '2026-12-14 11:45:00')
    assert (new['id'], new['ap'], new['ended']) == (
        None, 'ap-room-1-2g', None,
    )


def test_a_session_that_is_no_longer_registered_ends_at_its_last_seen():
    (s,), _, _ = run([session()], reg=[])
    assert (s['id'], s['ended']) == (7, '2026-12-14 11:45:00')


def test_a_failed_registration_section_closes_and_opens_nothing():
    touched, seen, _ = run([session()], lease=[LEASE])
    assert touched == []
    assert list(seen) == [LEASE_MAC]


def test_registrations_with_a_bad_mac_or_no_interface_or_twice():
    twice = {**CCR_REG, 'interface': 'ap-room-9-2g'}
    touched, _, _ = run(
        reg=[
            {**CCR_REG, 'mac-address': 'nope'},
            {k: v for k, v in CCR_REG.items() if k != 'interface'},
            {**CCR_REG, 'interface': 7},
            CCR_REG, twice,
        ],
    )
    assert [(s['mac'], s['ap']) for s in touched] == [
        (CCR_MAC, 'ap-room-1-2g'),
    ]


def test_connect_and_disconnect_in_one_poll_window_make_a_closed_session():
    touched, seen, cursor = run(
        reg=[],
        log=[
            log_row(CAPS_CONNECTED, '2026-12-14 11:00:00'),
            log_row(CAPS_DISCONNECTED, '2026-12-14 11:30:00'),
        ],
    )
    (s,) = touched
    assert (s['started'], s['ended'], s['last_seen'], s['signal']) == (
        '2026-12-14 11:00:00', '2026-12-14 11:30:00',
        '2026-12-14 11:30:00', -75,
    )
    assert seen[CCR_MAC]['wifi']['time'] == '2026-12-14 11:30:00'
    assert seen[CCR_MAC]['times'] == [
        '2026-12-14 11:00:00', '2026-12-14 11:30:00',
    ]
    assert cursor == '2026-12-14 11:30:00'


def test_a_connect_the_router_no_longer_shows_ends_at_the_poll():
    (s,), _, _ = run(
        reg=[], log=[log_row(CAPS_CONNECTED, '2026-12-14 11:00:00')],
    )
    assert (s['ended'], s['last_seen']) == (
        '2026-12-14 11:00:00', '2026-12-14 11:00:00',
    )


def test_a_connect_the_router_still_shows_continues_in_the_same_session():
    log = [log_row(CAPS_CONNECTED, '2026-12-14 11:00:00')]
    (s,), _, cursor = run(reg=[CCR_REG], log=log)
    assert (s['id'], s['started'], s['ended'], s['last_seen']) == (
        None, '2026-12-14 11:00:00', None, STAMP,
    )
    assert cursor == '2026-12-14 11:00:00'


def test_a_disconnect_without_an_open_session_only_updates_the_sighting():
    touched, seen, _ = run(
        reg=[], log=[log_row(WIFI_DISCONNECTED, '2026-12-14 11:30:00')],
    )
    assert touched == []
    assert seen[AX3_MAC]['wifi']['ap'] == 'wifi131-2g'


def test_a_disconnect_closes_the_open_session_at_the_event():
    (s,), _, _ = run(
        [session(mac=AX3_MAC, ap='wifi131-2g')], reg=[],
        log=[log_row(WIFI_DISCONNECTED, '2026-12-14 11:30:00')],
    )
    assert (s['id'], s['ended'], s['last_seen']) == (
        7, '2026-12-14 11:30:00', '2026-12-14 11:30:00',
    )


def test_a_roam_closes_the_session_and_opens_one_on_the_new_ap():
    old, new = run(
        [session(mac=AX3_MAC, ap='wifi131-2g')],
        log=[log_row(WIFI_ROAMED, '2026-12-14 11:10:00')],
    )[0]
    assert (old['id'], old['ended'], old['last_seen']) == (
        7, '2026-12-14 11:10:00', '2026-12-14 11:45:00',
    )
    assert (new['ap'], new['ssid'], new['started'], new['ended']) == (
        'wifi190-5g', 'net-5g', '2026-12-14 11:10:00', None,
    )


def test_a_reconnect_closes_the_previous_session_at_the_connect():
    old, new = run(
        [session()], log=[log_row(CAPS_CONNECTED, '2026-12-14 11:50:00')],
    )[0]
    assert (old['id'], old['ended']) == (7, '2026-12-14 11:50:00')
    assert (new['id'], new['started'], new['signal']) == (
        None, '2026-12-14 11:50:00', -75,
    )


def test_log_lines_at_or_before_the_cursor_are_skipped():
    log = [
        log_row(CAPS_CONNECTED, '2026-12-14 11:00:00'),
        log_row(CAPS_DISCONNECTED, '2026-12-14 11:30:00'),
    ]
    touched, seen, cursor = run(
        cursor='2026-12-14 11:30:00', reg=[], log=log,
    )
    assert (touched, seen, cursor) == ([], {}, '2026-12-14 11:30:00')


def test_a_failed_log_section_keeps_the_cursor():
    assert run(cursor='x', reg=[])[2] == 'x'


def test_a_router_clock_ahead_of_ours_keeps_its_newer_event_as_the_sighting():
    _, seen, _ = run(
        reg=[CCR_REG], log=[log_row(CAPS_CONNECTED, '2026-12-14 12:30:00')],
    )
    assert seen[CCR_MAC]['wifi']['time'] == '2026-12-14 12:30:00'
    assert seen[CCR_MAC]['wifi']['signal'] == -75


def test_registered_now_is_the_sighting_when_the_log_line_is_older():
    _, seen, _ = run(
        reg=[CCR_REG], log=[log_row(CAPS_CONNECTED, '2026-12-14 11:00:00')],
    )
    assert seen[CCR_MAC]['wifi']['time'] == STAMP
    assert seen[CCR_MAC]['wifi']['signal'] == -58


def test_leases_give_ip_hostname_status_and_a_last_seen_time():
    _, seen, _ = run(lease=[LEASE])
    assert seen[LEASE_MAC]['lease'] == {
        'ip': '192.0.2.15', 'hostname': 'host-a', 'status': 'waiting',
        'server': 'private-dhcp', 'class_id': 'udhcp 1.24.1',
        'seen': '2026-12-13 16:52:49',
    }
    assert seen[LEASE_MAC]['times'] == ['2026-12-13 16:52:49']
    assert seen[LEASE_MAC]['wifi'] is None


def test_a_lease_never_seen_is_no_evidence():
    assert run(lease=[LEASE_NEVER])[1] == {}


def test_a_lease_older_than_the_retention_is_ignored():
    assert run(lease=[LEASE_OLD])[1] == {}
    just_inside = {**LEASE_OLD, 'last-seen': f'{sightings.FORGET_DAYS}d'}
    assert OLD_MAC in run(lease=[just_inside])[1]
    just_outside = {**LEASE_OLD, 'last-seen': f'{sightings.FORGET_DAYS}d1s'}
    assert OLD_MAC not in run(lease=[just_outside])[1]


def test_the_newer_of_two_leases_for_a_mac_wins():
    older = {**LEASE, 'address': '192.0.2.99', 'last-seen': '3d'}
    newer = {**LEASE, 'address': '192.0.2.98', 'last-seen': '1h'}
    for order in ([older, newer], [newer, older]):
        assert run(lease=order)[1][LEASE_MAC]['lease']['ip'] == '192.0.2.98'


def test_lease_values_that_are_not_text_are_dropped():
    odd = {
        **LEASE, 'host-name': 5, 'address': 7, 'status': ['x'],
        'server': {}, 'class-id': True,
    }
    seen = run(lease=[odd, {**LEASE, 'mac-address': 'junk'}])[1]
    assert list(seen) == [LEASE_MAC]
    lease = seen[LEASE_MAC]
    assert lease['lease']['hostname'] is None
    assert lease['lease']['ip'] is None
    assert lease['lease']['status'] is None
    assert lease['lease']['server'] is None
    assert lease['lease']['class_id'] is None


def test_a_lease_without_server_or_class_id_gives_none():
    bare = {
        k: v for k, v in LEASE.items() if k not in ('server', 'class-id')
    }
    lease = run(lease=[bare])[1][LEASE_MAC]['lease']
    assert (lease['server'], lease['class_id']) == (None, None)


def rows(store, table, order='mac'):
    sql = f'SELECT * FROM {table} ORDER BY {order}'
    return [dict(r) for r in store.query(sql)]


def test_ingest_returns_only_the_events_newer_than_the_cursor(store):
    data = empty(
        log=[
            log_row(CAPS_CONNECTED, '2026-12-14 11:00:00'),
            log_row(CAPS_DISCONNECTED, '2026-12-14 11:30:00'),
        ],
    )
    first = ingest(store, 'r1', data, NOW)
    assert [(e['time'], e['event']) for e in first] == [
        ('2026-12-14 11:00:00', 'connected'),
        ('2026-12-14 11:30:00', 'disconnected'),
    ]
    assert ingest(store, 'r1', data, NOW) == []
    assert ingest(store, 'r1', empty(log=None), NOW) == []


def test_ingest_writes_sessions_sightings_and_the_cursor(store):
    ingest(
        store, 'r1', empty(
            reg=[CCR_REG], lease=[LEASE, LEASE_NEVER],
            log=[log_row(CAPS_CONNECTED, '2026-12-14 11:00:00')],
        ), NOW,
    )
    (s,) = rows(store, 'sessions')
    assert (s['mac'], s['device'], s['started'], s['ended']) == (
        CCR_MAC, 'r1', '2026-12-14 11:00:00', None,
    )
    ccr, lease = rows(store, 'sightings')
    assert ccr == {
        'mac': CCR_MAC, 'first_seen': '2026-12-12 04:44:18',
        'last_seen': STAMP, 'device': 'r1', 'ap': 'ap-room-1-2g',
        'ssid': 'net-iot', 'signal': -58, 'ip': None,
        'hostname': None, 'lease_status': None, 'lease_seen': None,
        'lease_server': None, 'class_id': None,
    }
    assert (lease['last_seen'], lease['hostname']) == (None, 'host-a')
    assert (lease['lease_server'], lease['class_id']) == (
        'private-dhcp', 'udhcp 1.24.1',
    )
    assert store.get_setting('_poll_cursor') == {
        'r1': '2026-12-14 11:00:00',
    }


def test_a_second_poll_updates_the_open_session_and_keeps_first_seen(store):
    ingest(store, 'r1', empty(reg=[CCR_REG]), NOW)
    first = rows(store, 'sightings')[0]['first_seen']
    later = NOW + timedelta(minutes=15)
    ingest(store, 'r1', empty(reg=[{**CCR_REG, 'rx-signal': -50}]), later)
    (s,) = rows(store, 'sessions')
    assert (s['last_seen'], s['signal'], s['ended']) == (
        '2026-12-14 12:15:00', -50, None,
    )
    (site,) = rows(store, 'sightings')
    assert (site['first_seen'], site['signal']) == (first, -50)


def test_first_seen_moves_back_for_older_evidence_never_forward(store):
    ingest(store, 'r1', empty(reg=[{**CCR_REG, 'uptime': '01:00:00'}]), NOW)
    assert rows(store, 'sightings')[0]['first_seen'] == '2026-12-14 11:00:00'
    ingest(store, 'r1', empty(reg=[{**CCR_REG, 'uptime': '00:10:00'}]), NOW)
    assert rows(store, 'sightings')[0]['first_seen'] == '2026-12-14 11:00:00'
    ingest(store, 'r1', empty(reg=[{**CCR_REG, 'uptime': '03:00:00'}]), NOW)
    assert rows(store, 'sightings')[0]['first_seen'] == '2026-12-14 09:00:00'


def test_lease_fields_are_kept_when_a_poll_has_no_lease_for_the_mac(store):
    ingest(store, 'r1', empty(lease=[LEASE]), NOW)
    ingest(store, 'r1', empty(lease=[]), NOW + timedelta(minutes=15))
    ingest(store, 'r1', empty(reg=[]), NOW + timedelta(minutes=30))
    (site,) = rows(store, 'sightings')
    assert (site['ip'], site['hostname'], site['lease_status']) == (
        '192.0.2.15', 'host-a', 'waiting',
    )


def test_an_older_log_line_does_not_overwrite_the_newer_wifi_fields(store):
    ingest(store, 'r1', empty(reg=[CCR_REG]), NOW)
    other = f'{CCR_MAC}@ap-room-9-2g connected, signal strength -90'
    ingest(
        store, 'r1', empty(log=[log_row(other, '2026-12-14 11:00:00')]),
        NOW + timedelta(minutes=15),
    )
    (site,) = rows(store, 'sightings')
    assert (site['ap'], site['signal'], site['last_seen']) == (
        'ap-room-1-2g', -58, STAMP,
    )


def test_a_poll_without_a_lease_keeps_the_lease_of_a_mac_it_saw_by_wifi(store):
    ingest(store, 'r1', empty(lease=[SEEN_LEASE]), NOW)
    ingest(
        store, 'r1', empty(reg=[CCR_REG], lease=[]),
        NOW + timedelta(minutes=15),
    )
    (site,) = rows(store, 'sightings')
    assert (site['ip'], site['lease_status'], site['ap']) == (
        '192.0.2.16', 'bound', 'ap-room-1-2g',
    )


def test_each_device_keeps_its_own_cursor(store):
    ingest(
        store, 'r1', empty(
            log=[log_row(CAPS_CONNECTED, '2026-12-14 11:00:00')],
        ),
        NOW,
    )
    ingest(
        store, 'r2', empty(
            log=[log_row(WIFI_CONNECTED, '2026-12-14 11:20:00')],
        ),
        NOW,
    )
    assert store.get_setting('_poll_cursor') == {
        'r1': '2026-12-14 11:00:00', 'r2': '2026-12-14 11:20:00',
    }


def test_a_changed_ssid_is_stored_on_the_open_session(store):
    ingest(store, 'r1', empty(reg=[CCR_REG]), NOW)
    ingest(
        store, 'r1', empty(reg=[{**CCR_REG, 'ssid': 'net-main'}]),
        NOW + timedelta(minutes=15),
    )
    assert rows(store, 'sessions')[0]['ssid'] == 'net-main'


def test_ingest_prunes_sessions_beyond_the_limit_oldest_first(store):
    base = datetime(2026, 12, 1)
    for i in range(sightings.SESSIONS_PER_MAC + 1):
        store.execute(
            'INSERT INTO sessions (mac, device, ap, started, ended, '
            'last_seen) VALUES (?, ?, ?, ?, ?, ?)',
            (
                CCR_MAC, 'r1', f'ap{i}',
                (base + timedelta(hours=i)).strftime(sightings.TIME_FORMAT),
                '2026-12-02 00:00:00', '2026-12-02 00:00:00',
            ),
        )
    store.execute(
        'INSERT INTO sessions (mac, device, ap, started, ended, last_seen) '
        "VALUES (?, 'r1', 'other', '2026-11-01 00:00:00', "
        "'2026-11-01 01:00:00', '2026-11-01 01:00:00')", (AX3_MAC,),
    )
    store.execute(
        'INSERT INTO sightings (mac, first_seen, last_seen) VALUES (?, ?, ?)',
        (CCR_MAC, '2026-12-01 00:00:00', '2026-12-02 00:00:00'),
    )
    ingest(store, 'r1', empty(reg=[AX3_REG]), NOW)
    aps = [
        r['ap']
        for r in rows(store, 'sessions', 'id') if r['mac'] == CCR_MAC
    ]
    assert len(aps) == sightings.SESSIONS_PER_MAC
    assert 'ap0' not in aps
    assert 'ap1' in aps and f'ap{sightings.SESSIONS_PER_MAC}' in aps
    assert len([
        r for r in rows(store, 'sessions')
        if r['mac'] == AX3_MAC
    ]) == 2


def test_the_limit_is_fifty_per_mac():
    assert sightings.SESSIONS_PER_MAC == 50
    assert sightings.FORGET_DAYS == 365


def seed_sighting(
    store, mac, last_seen=None, lease_seen=None,
    first_seen='2020-01-01 00:00:00',
):
    store.execute(
        'INSERT INTO sightings (mac, first_seen, last_seen, lease_seen) '
        'VALUES (?, ?, ?, ?)', (mac, first_seen, last_seen, lease_seen),
    )
    store.execute(
        'INSERT INTO sessions (mac, device, ap, started, ended, last_seen) '
        "VALUES (?, 'r1', 'ap', ?, ?, ?)", (
            mac,
            first_seen, first_seen, first_seen,
        ),
    )


def test_a_mac_is_forgotten_after_a_year_without_evidence(store):
    cutoff = NOW - timedelta(days=sightings.FORGET_DAYS)
    inside = (cutoff + timedelta(seconds=1)).strftime(sightings.TIME_FORMAT)
    outside = (cutoff - timedelta(seconds=1)).strftime(sightings.TIME_FORMAT)
    seed_sighting(store, '02:00:00:00:00:21', last_seen=inside)
    seed_sighting(store, '02:00:00:00:00:22', last_seen=outside)
    seed_sighting(store, '02:00:00:00:00:23', lease_seen=inside)
    seed_sighting(store, '02:00:00:00:00:24', lease_seen=outside)
    seed_sighting(store, '02:00:00:00:00:25', first_seen=inside)
    seed_sighting(store, '02:00:00:00:00:26', first_seen=outside)
    seed_sighting(
        store, '02:00:00:00:00:27',
        last_seen=outside, lease_seen=inside,
    )
    seed_sighting(
        store, '02:00:00:00:00:28',
        last_seen=inside, lease_seen=outside,
    )
    ingest(store, 'r1', empty(), NOW)
    kept = {r['mac'][-2:] for r in rows(store, 'sightings')}
    assert kept == {'21', '23', '25', '27', '28'}
    assert {r['mac'][-2:] for r in rows(store, 'sessions')} == kept


def test_nothing_changes_when_the_poll_had_no_data(store):
    ingest(store, 'r1', empty(), NOW)
    assert rows(store, 'sessions') == rows(store, 'sightings') == []
    assert store.get_setting('_poll_cursor') is None


def test_details_of_an_unknown_mac_are_empty(store):
    assert sightings.details(store, CCR_MAC) == {
        'sighting': None, 'connected': [], 'sessions': [],
    }


def test_details_hold_the_sighting_the_open_sessions_and_the_newest_fifty(
    store,
):
    ingest(store, 'r1', empty(reg=[CCR_REG], lease=[SEEN_LEASE]), NOW)
    for i in range(sightings.SESSIONS_PER_MAC + 5):
        store.execute(
            'INSERT INTO sessions (mac, device, ap, started, ended, '
            'last_seen) VALUES (?, ?, ?, ?, ?, ?)',
            (
                CCR_MAC, 'r2', f'old{i}', f'2026-01-01 00:{i:02d}:00',
                '2026-01-02 00:00:00', '2026-01-02 00:00:00',
            ),
        )
    store.execute(
        "INSERT INTO sessions (mac, device, ap, started, ended, last_seen) "
        "VALUES (?, 'r1', 'other', '2026-12-14 12:00:00', NULL, 'x')",
        (AX3_MAC,),
    )
    got = sightings.details(store, CCR_MAC)
    assert got['sighting'] == {
        'first_seen': '2026-12-12 04:44:18', 'last_seen': STAMP,
        'device': 'r1', 'ap': 'ap-room-1-2g', 'ssid': 'net-iot',
        'signal': -58, 'ip': '192.0.2.16', 'hostname': None,
        'lease_status': 'bound', 'lease_seen': '2026-12-14 11:00:00',
        'lease_server': 'private-dhcp', 'class_id': None,
    }
    assert got['connected'] == [
        {
            'device': 'r1', 'ap': 'ap-room-1-2g', 'ssid': 'net-iot',
            'signal': -58, 'since': '2026-12-12 04:44:18',
        },
    ]
    assert len(got['sessions']) == sightings.SESSIONS_PER_MAC
    assert got['sessions'][0]['ap'] == 'ap-room-1-2g'
    assert got['sessions'][1]['ap'] == f'old{sightings.SESSIONS_PER_MAC + 4}'
    assert got['sessions'][0].keys() == {
        'device', 'ap', 'ssid', 'started', 'ended', 'last_seen', 'signal',
    }


def reg_at(uptime):
    return [{**CCR_REG, 'uptime': uptime}]


def spans(store):
    return [(r['started'], r['ended']) for r in rows(store, 'sessions')]


def test_a_poll_without_its_log_still_records_the_registration(store):
    ingest(
        store, 'r1', empty(reg=reg_at('00:05:00'), log=None), NOW, 10.0,
    )
    assert spans(store) == []
    row = rows(store, 'sightings')[0]
    assert (row['mac'], row['ap'], row['last_seen']) == (
        CCR_MAC, CCR_REG['interface'], '2026-12-14 12:00:00',
    )
    assert row['first_seen'] == '2026-12-14 11:55:00'
    assert store.reg_read == {'r1': 10.0}


def test_a_poll_without_its_log_closes_no_session(store):
    ingest(store, 'r1', empty(reg=reg_at('00:05:00')), NOW, 10.0)
    ingest(
        store, 'r1', empty(reg=[], log=None), NOW + timedelta(minutes=1),
        20.0,
    )
    assert [e for _, e in spans(store)] == [None]


def test_a_poll_without_its_log_leaves_the_sessions_to_the_next_read(store):
    ingest(store, 'r1', empty(), NOW)
    connected = [log_row(CAPS_CONNECTED, '2026-12-14 11:55:00')]
    ingest(
        store, 'r1', empty(reg=reg_at('00:05:00'), log=None),
        NOW + timedelta(minutes=5),
    )
    assert spans(store) == []
    ingest(
        store, 'r1', empty(reg=reg_at('00:10:00'), log=connected),
        NOW + timedelta(minutes=10),
    )
    assert spans(store) == [('2026-12-14 11:55:00', None)]


def test_a_registration_read_before_an_ingested_one_is_dropped(store):
    ingest(store, 'r1', empty(reg=reg_at('00:01:00')), NOW, 10.0)
    ingest(
        store, 'r1', empty(
            reg=[], log=[log_row(WIFI_DISCONNECTED, '2026-12-14 12:09:59')],
        ), NOW + timedelta(minutes=10), 30.0,
    )
    ingest(
        store, 'r1', empty(reg=reg_at('00:10:57')),
        NOW + timedelta(minutes=10, seconds=1), 20.0,
    )
    assert len(spans(store)) == 1
    assert spans(store)[0][1] is not None
    assert store.reg_read == {'r1': 30.0}


def test_equal_read_stamps_are_both_merged(store):
    ingest(store, 'r1', empty(reg=reg_at('00:01:00')), NOW, 10.0)
    ingest(store, 'r1', empty(reg=[]), NOW + timedelta(minutes=1), 10.0)
    assert spans(store)[0][1] is not None


def test_the_registration_read_stamp_is_kept_per_device(store):
    ingest(store, 'r1', empty(reg=[]), NOW + timedelta(minutes=5), 30.0)
    ingest(store, 'r2', empty(reg=reg_at('00:01:00')), NOW, 10.0)
    assert len(spans(store)) == 1
