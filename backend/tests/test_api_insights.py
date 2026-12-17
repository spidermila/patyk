"""The Candidates payload with its insights: refresh, read, socket, drawer."""
import json
import pathlib
import time

import pytest
from backend_libs.device import Device
from backend_libs.device import NET_KEYS
from conftest import AUTH
from conftest import row

FIXTURES = pathlib.Path(__file__).parent / 'fixtures'
APPLE = '3C:22:FB:12:34:56'
PRIVATE = 'DA:A1:19:00:00:01'
IOT_IFACE = '2.4GHz-hub-Sauna-1-2'  # on r1, the legacy CAPsMAN router
GUEST_IFACE = 'wifi141-2g'  # on r2, the wifi-qcom router


def load_net(fake):
    """The sample network tables: ccr rows on r1, ax3 rows on r2."""
    for dev, name in (('r1', 'ccr'), ('r2', 'ax3')):
        tables = json.loads((FIXTURES / f'net_{name}.json').read_text())
        for tag in NET_KEYS:
            fake.net.setdefault(tag, {})[dev] = [
                json.dumps(r) for r in tables[tag]
            ]


def reject(fake, mac, interface):
    fake.log[0] = row(
        **{
            **json.loads(fake.log[0]),
            'message': f'{mac}@{interface} rejected, forbidden',
        },
    )


def lease(mac, **kw):
    return row(
        **{
            'address': '203.0.113.225', 'host-name': 'Robins-iPhone',
            'last-seen': '5m', 'mac-address': mac, 'server': 'iot-dhcp',
            'status': 'bound', 'dynamic': False, 'class-id': 'udhcp 1.24.1',
            'comment': 'robin.lan', **kw,
        },
    )


def refresh(client):
    return client.get('/api/candidates/refresh', headers=AUTH).get_json()


def listed(client):
    return client.get('/api/candidates', headers=AUTH).get_json()


def test_refresh_returns_network_lease_vendor_and_history(env):
    client, fake = env
    load_net(fake)
    reject(fake, APPLE, IOT_IFACE)
    fake.leases['r1'] = [lease(APPLE)]
    (c,) = refresh(client)
    assert c['mac'] == APPLE and c['interface'] == IOT_IFACE
    assert c['network'] == {
        'vlan_id': 190, 'label': 'IOT', 'ssid': 'mynet-iot',
    }
    assert c['lease']['ip'] == '203.0.113.225'
    assert (c['lease']['kind'], c['lease']['status']) == ('static', 'bound')
    assert c['lease']['network']['label'] == 'IOT'
    assert c['lease_state'] == 'found'
    assert c['device_info']['vendor'] == 'Apple, Inc.'
    assert c['device_info']['guess'] == 'Apple iPhone'
    # the refresh ingested the lease, so it is history now too
    assert c['history']['seen_before'] is True
    assert c['history']['past_lease']['server'] == 'iot-dhcp'
    assert c['history']['past_lease']['network']['label'] == 'IOT'
    assert listed(client) == [c]


def test_the_rejecting_ax3_interface_gets_the_label_of_the_ccr(env):
    client, fake = env
    load_net(fake)
    fake.log_device = 'r2'
    fake.log[0] = row(
        **{
            **json.loads(fake.log[0]),
            'message': f'{PRIVATE}@{GUEST_IFACE} rejected, forbidden',
        },
    )
    (c,) = refresh(client)
    assert c['device'] == 'r2'
    assert c['network']['label'] == 'guests'
    assert c['lease'] is None and c['lease_state'] == 'none'
    assert c['history']['seen_before'] is False
    assert c['device_info']['randomized'] is True


def test_a_lease_on_the_other_router_is_found(env):
    # rejected on r2 (ax3), leased by r1 (ccr), which runs the DHCP server
    client, fake = env
    load_net(fake)
    fake.log_device = 'r2'
    reject(fake, APPLE, GUEST_IFACE)
    fake.leases['r1'] = [lease(APPLE, server='guest-dhcp')]
    (c,) = refresh(client)
    assert (c['device'], c['lease']['device']) == ('r2', 'r1')
    assert c['network']['label'] == 'guests'
    assert c['lease']['network']['label'] == 'guests'


def test_get_reads_sqlite_and_memory_only_never_the_router(
    env, monkeypatch,
):
    client, fake = env
    load_net(fake)
    reject(fake, APPLE, IOT_IFACE)
    fake.leases['r1'] = [lease(APPLE)]
    first = refresh(client)

    def no_ssh(self, cmd):
        pytest.fail('a candidates read must not use SSH')
    monkeypatch.setattr(Device, 'run', no_ssh)
    assert listed(client) == first
    assert client.get(
        f'/api/mac/{APPLE}/details', headers=AUTH,
    ).status_code == 200


def test_refresh_is_one_exec_per_router_and_writes_nothing(env):
    client, fake = env
    load_net(fake)
    before = len(fake.refreshes)
    refresh(client)
    assert [n for n, _ in fake.refreshes[before:]] == ['r1', 'r2']
    assert fake.polls == [] and fake.writes == []


def test_the_socket_payloads_are_the_enriched_list(mod):
    load_net(mod.fake)
    reject(mod.fake, APPLE, IOT_IFACE)
    mod.fake.leases['r1'] = [lease(APPLE)]
    client = mod.app.test_client()
    refreshed = refresh(client)
    sio = mod.socketio.test_client(mod.app, headers=AUTH)
    received = {m['name']: m['args'][0] for m in sio.get_received()}
    assert received['candidates_update'] == refreshed == listed(client)
    assert refreshed[0]['network']['label'] == 'IOT'


def test_refresh_and_after_write_emit_the_enriched_list(mod, monkeypatch):
    load_net(mod.fake)
    reject(mod.fake, APPLE, IOT_IFACE)
    emitted = {}
    monkeypatch.setattr(
        mod.socketio, 'emit', lambda name, data=None, **k: emitted.update(
            {name: data},
        ),
    )
    client = mod.app.test_client()
    refreshed = refresh(client)
    assert emitted['candidates_update'] == refreshed
    assert 'network' in refreshed[0]
    emitted.clear()
    mod.after_write([])
    assert emitted['candidates_update'] == refreshed


def test_the_candidate_set_and_base_fields_are_unchanged(env):
    client, fake = env
    load_net(fake)
    (c,) = refresh(client)
    assert c['mac'] == '02:00:00:00:00:01'
    assert set(c) == {
        'mac', 'interface', 'detail', 'timestamp', 'device', 'comment',
        'network', 'lease', 'lease_state', 'history', 'device_info',
    }
    assert c['comment'] == '' and c['device'] == 'r1'


def test_a_refresh_that_cannot_ingest_still_refreshes(env, monkeypatch):
    client, fake = env
    load_net(fake)
    reject(fake, APPLE, IOT_IFACE)
    fake.leases['r1'] = [lease(APPLE)]
    import backend_libs.sightings as s

    def boom(*a, **k):
        raise RuntimeError('db locked')
    monkeypatch.setattr(s, 'ingest', boom)
    (c,) = refresh(client)
    assert c['mac'] == APPLE
    assert c['history']['seen_before'] is False
    log = (pathlib.Path('logs') / 'patyk.log').read_text()
    assert "insight ingest failed: RuntimeError('db locked')" in log


def test_refresh_ingest_writes_a_sighting_and_a_session(mod):
    load_net(mod.fake)
    mod.fake.regs['r1'] = [
        row(
            **{
                'interface': IOT_IFACE, 'mac-address': APPLE,
                'rx-signal': -55, 'ssid': 'mynet-iot', 'uptime': '1m',
            },
        ),
    ]
    mod.fake.leases['r1'] = [lease(APPLE)]
    refresh(mod.app.test_client())
    (s,) = mod.store.query('SELECT * FROM sightings WHERE mac=?', (APPLE,))
    assert (s['ap'], s['signal'], s['lease_server'], s['class_id']) == (
        IOT_IFACE, -55, 'iot-dhcp', 'udhcp 1.24.1',
    )
    (n,) = mod.store.query(
        'SELECT count(*) FROM sessions WHERE mac=?', (APPLE,),
    )
    assert n[0] == 1


def test_a_failed_section_keeps_the_old_rows_and_a_failed_lease_is_unknown(
    env,
):
    client, fake = env
    load_net(fake)
    reject(fake, APPLE, IOT_IFACE)
    assert refresh(client)[0]['network']['label'] == 'IOT'
    fake.poll_err = {('r1', 'apcfg'), ('r1', 'lease')}
    (c,) = refresh(client)
    assert c['network']['label'] == 'IOT'
    assert c['lease'] is None and c['lease_state'] == 'unknown'


def test_a_router_that_failed_to_refresh_has_unknown_leases(env):
    client, fake = env
    load_net(fake)
    refresh(client)
    fake.down_on_read = {'r2'}
    (c,) = refresh(client)
    assert c['lease_state'] == 'unknown'


def test_a_router_without_the_insight_sections_still_gives_candidates(env):
    client, fake = env
    fake.refresh_fail_insight = {'r1', 'r2'}
    (c,) = refresh(client)
    assert c['network'] is None and c['lease_state'] == 'unknown'
    assert c['device_info']['vendor'] is None  # 02: is a private MAC
    assert c['device_info']['randomized'] is True


def test_the_drawer_has_the_insights_of_a_candidate(env):
    client, fake = env
    load_net(fake)
    reject(fake, APPLE, IOT_IFACE)
    fake.leases['r1'] = [lease(APPLE)]
    (c,) = refresh(client)
    body = client.get(f'/api/mac/{APPLE}/details', headers=AUTH).get_json()
    assert body['insights'] == {
        k: v for k, v in c.items() if k not in (
            'mac', 'interface', 'detail', 'timestamp', 'device', 'comment',
        )
    }
    assert set(body['candidate']) == {
        'device', 'interface', 'detail', 'timestamp',
    }


def test_the_drawer_has_insights_for_a_mac_that_is_no_candidate(env):
    client, fake = env
    load_net(fake)
    refresh(client)
    mac = '3C:22:FB:00:00:09'
    body = client.get(f'/api/mac/{mac}/details', headers=AUTH).get_json()
    assert body['candidate'] is None
    assert body['insights']['network'] is None
    assert body['insights']['device_info']['vendor'] == 'Apple, Inc.'
    assert body['insights']['history']['seen_before'] is False
    assert 'mac' not in body['insights']


def test_the_app_starts_without_a_vendor_list_and_logs_once(
    tmp_path, monkeypatch,
):
    from backend_libs import insights
    from conftest import Fake
    from conftest import load_backend
    from conftest import REAL_LOAD_OUI
    monkeypatch.setattr(insights, 'load_oui', REAL_LOAD_OUI)
    read = pathlib.Path.read_text

    def read_text(self, *a, **k):
        if self.name == 'oui.tsv':
            raise FileNotFoundError(str(self))
        return read(self, *a, **k)
    monkeypatch.setattr(pathlib.Path, 'read_text', read_text)
    fake = Fake()
    reject(fake, APPLE, IOT_IFACE)
    mod = load_backend(tmp_path, monkeypatch, fake)
    (c,) = mod.app.test_client().get(
        '/api/candidates', headers=AUTH,
    ).get_json()
    assert c['device_info']['vendor'] is None
    assert c['device_info']['randomized'] is False
    log = (tmp_path / 'logs' / 'patyk.log').read_text()
    assert log.count('insights - vendor list unreadable') == 1


def test_refresh_stamps_the_read_before_asking_the_router(mod, monkeypatch):
    seen = []
    real_ingest = mod.sightings.ingest
    monkeypatch.setattr(
        mod.sightings, 'ingest',
        lambda *a: (
            seen.append(
                a[3:] if a[1] ==
                "r1" else None,
            ), real_ingest(*a),
        )[1],
    )
    entered = []
    device = mod.devices[0]
    real_refresh = device.refresh

    def slow(since):
        entered.append(time.monotonic())
        time.sleep(0.01)
        return real_refresh(since)

    monkeypatch.setattr(device, 'refresh', slow)
    refresh(mod.app.test_client())
    _, asked = next(t for t in seen if t)  # r1 is ingested first
    assert asked <= entered[0]
