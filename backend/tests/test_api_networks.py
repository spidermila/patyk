"""The networks API over the sample routers (r1 = ccr, r2 = ax3):
proposals, confirmation, names in the candidates, and that nothing here
writes to a router. The fixtures are anonymized sample tables."""
import json
import pathlib

import pytest
from backend_libs import master
from backend_libs.device import NET_KEYS
from conftest import AUTH
from conftest import CONFIG
from conftest import Fake
from conftest import load_backend
from conftest import post
from conftest import row
from test_api_insights import lease
from test_api_insights import reject

FIXTURES = pathlib.Path(__file__).parent / 'fixtures'
APPLE = '3C:22:FB:12:34:56'
GUEST_IFACE = 'wifi141-2g'  # on r2, the wifi-qcom router
THREE = CONFIG + (
    '  - {name: r3, address: 192.0.2.3, capsman: false, wifi: true}\n'
)


def captured(fake, device, name):
    fake.acl[device] = [
        json.dumps(r) for r in json.loads(
            (FIXTURES / f'acl_{name}.json').read_text(),
        )
    ]
    tables = json.loads((FIXTURES / f'net_{name}.json').read_text())
    for tag in NET_KEYS:
        fake.net.setdefault(tag, {})[device] = [
            json.dumps(r) for r in tables[tag]
        ]


def refresh(client):
    assert client.get(
        '/api/candidates/refresh', headers=AUTH,
    ).status_code == 200


def get(client):
    return client.get('/api/networks', headers=AUTH).get_json()


@pytest.fixture
def cap(env):
    client, fake = env
    captured(fake, 'r1', 'ccr')
    captured(fake, 'r2', 'ax3')
    refresh(client)
    return client, fake


def confirm_all(client, body=None):
    items = [
        {'device': p['device'], 'list': p['list'], 'network': p['network']}
        for p in (body or get(client))['proposals']
    ]
    return post(client, '/api/networks/confirm', {'items': items})


def named(client, name):
    return next(n for n in get(client)['networks'] if n['name'] == name)


def test_ac1_first_setup_proposes_three_networks_with_both_routers(cap):
    client, fake = cap
    body = get(client)
    assert body['pending'] == len(body['proposals']) == 6
    assert body['networks'] == []
    by = {(p['device'], p['list']): p for p in body['proposals']}
    assert {k: by[k]['reason'] for k in by} == {
        ('r1', 'private'): 'new', ('r1', 'IOT'): 'new',
        ('r1', 'guests'): 'new', ('r2', 'private'): 'same_vlan',
        ('r2', 'IOT'): 'same_vlan', ('r2', 'guests'): 'same_name',
    }
    assert by[('r2', 'guests')]['network'] == {'new': 'guests'}
    assert by[('r2', 'guests')]['vlan_ids'] == [141]
    assert by[('r2', 'guests')]['ssids'] == ['mynet-obstacle']
    assert [d['state'] for d in body['devices']] == ['new', 'new']


def test_ac15_the_list_that_no_datapath_fills_has_no_vlan_and_a_warning(cap):
    client, _ = cap
    r1 = get(client)['devices'][0]
    guests = next(i for i in r1['lists'] if i['list'] == 'guests')
    assert (guests['vlan_ids'], guests['ssids'], guests['interfaces']) == (
        [], [], [],
    )
    assert r1['unlisted'] == [{'vlan_id': 141, 'ssids': ['mynet-obstacle']}]


def test_ac12_nothing_here_writes_to_a_router_or_reads_a_passphrase(cap):
    client, fake = cap
    confirm_all(client)
    post(client, '/api/networks', {'name': 'Extra'})
    get(client)
    assert fake.writes == []
    scripts = ' '.join(c for _, c in fake.refreshes)
    assert 'security' not in scripts and 'passphrase' not in scripts
    for tag, keys in NET_KEYS.items():
        assert 'passphrase' not in keys and 'security-profile' not in keys


def test_get_networks_reads_the_memory_not_the_router(cap):
    client, fake = cap
    execs = len(fake.refreshes) + len(fake.polls)
    get(client)
    assert len(fake.refreshes) + len(fake.polls) == execs


def test_ac2_ac3_names_apply_only_after_confirmation(cap):
    client, fake = cap
    reject(fake, APPLE, GUEST_IFACE)
    fake.log_device = 'r2'
    fake.leases['r1'] = [lease(APPLE, server='guest-dhcp')]
    refresh(client)

    def chip():
        (c,) = client.get('/api/candidates', headers=AUTH).get_json()
        return c['network']['label'], c['lease']['network']['label']
    assert chip() == ('guests', 'guests')  # the routers' comments
    assert confirm_all(client).get_json() == {'success': True}
    assert get(client)['pending'] == 0
    assert chip() == ('guests', 'guests')  # named by the router label so far
    nid = named(client, 'guests')['id']
    assert post(
        client, '/api/networks/update', {'id': nid, 'name': 'Guests'},
    ).status_code == 200
    # ax3 VLAN 141 has a list: renamed. The ccr has no list for VLAN 141:
    # the lease keeps the router's label
    assert chip() == ('Guests', 'guests')


def test_a_lease_on_the_ccr_takes_the_name_of_the_iot_network(cap):
    client, fake = cap
    reject(fake, APPLE, '2.4GHz-hub-Sauna-1-2')
    fake.leases['r1'] = [lease(APPLE)]
    refresh(client)
    confirm_all(client)
    post(
        client, '/api/networks/update',
        {'id': named(client, 'IOT')['id'], 'name': 'Smart home'},
    )
    (c,) = client.get('/api/candidates', headers=AUTH).get_json()
    assert c['network']['label'] == 'Smart home'
    assert c['lease']['network']['label'] == 'Smart home'
    assert c['history']['past_lease']['network']['label'] == 'Smart home'


def test_ac4_names_are_validated_and_unique_ignoring_case(cap):
    client, _ = cap
    assert post(client, '/api/networks', {'name': 'Guests'}).get_json() == {
        'success': True, 'network': 1,
    }
    for name in ('guests', 'GUESTS '):
        r = post(client, '/api/networks', {'name': name})
        assert (r.status_code, r.get_json()['error']) == (
            400, 'network_name_taken',
        )
    for name in ('', '   ', 'x' * 41, 'a\tb', None):
        r = post(client, '/api/networks', {'name': name})
        assert (r.status_code, r.get_json()['error']) == (
            400, 'network_name_invalid',
        )
    assert len(get(client)['networks']) == 1


def test_update_delete_and_unknown_ids(cap):
    client, _ = cap
    post(client, '/api/networks', {'name': 'A'})
    post(client, '/api/networks', {'name': 'B'})
    r = post(client, '/api/networks/update', {'id': 1, 'name': 'b'})
    assert (r.status_code, r.get_json()['error']) == (
        400, 'network_name_taken',
    )
    for url, body in (
        ('/api/networks/update', {'id': 9, 'name': 'x'}),
        ('/api/networks/delete', {'id': 9}),
        ('/api/networks/delete', {}),
    ):
        r = post(client, url, body)
        assert (r.status_code, r.get_json()['error']) == (
            404, 'network_not_found',
        )
    assert post(client, '/api/networks/delete', {'id': 2}).status_code == 200
    assert [n['name'] for n in get(client)['networks']] == ['A']


def test_confirm_errors_and_atomicity(cap):
    client, _ = cap
    for body, status, code in (
        ({}, 400, 'items'),
        (
            {'items': [{'device': 'zz', 'list': 'x', 'network': 'ignore'}]},
            404, 'device_not_found',
        ),
        (
            {'items': [{'device': 'r1', 'list': 'nope', 'network': 'ignore'}]},
            404, 'list_not_found',
        ),
        (
            {'items': [{'device': 'r1', 'list': 'IOT', 'network': 5}]},
            404, 'network_not_found',
        ),
    ):
        r = post(client, '/api/networks/confirm', body)
        assert (r.status_code, r.get_json()['error']) == (status, code)
    assert get(client)['networks'] == []
    assert get(client)['pending'] == 6


def test_member_move_ignore_unassign_and_the_one_list_per_router_rule(cap):
    client, _ = cap
    confirm_all(client)
    a = named(client, 'private')['id']
    b = named(client, 'IOT')['id']
    r = post(
        client, '/api/networks/member',
        {'device': 'r1', 'list': 'IOT', 'network': a},
    )
    assert (r.status_code, r.get_json()['error']) == (
        409, 'network_taken_on_device',
    )
    assert post(
        client, '/api/networks/member',
        {'device': 'r1', 'list': 'private', 'network': 'ignore'},
    ).status_code == 200
    r1 = get(client)['devices'][0]
    assert {i['list']: i['mapped'] for i in r1['lists']}['private'] == (
        'ignored'
    )
    assert post(
        client, '/api/networks/member',
        {'device': 'r1', 'list': 'IOT', 'network': a},
    ).status_code == 200
    body = get(client)
    assert {m['device'] for m in named(client, 'private')['members']} == {
        'r1', 'r2',
    }
    assert named(client, 'IOT')['missing_on'] == ['r1']
    assert b not in [
        i['network'] for i in body['devices'][0]['lists']
    ]
    assert post(
        client, '/api/networks/member/delete',
        {'device': 'r1', 'list': 'IOT'},
    ).status_code == 200
    r = post(
        client, '/api/networks/member/delete',
        {'device': 'r1', 'list': 'IOT'},
    )
    assert (r.status_code, r.get_json()['error']) == (
        404, 'member_not_found',
    )
    assert get(client)['pending'] == 1


def test_a_member_whose_list_is_gone_from_the_router_is_stale(cap):
    client, fake = cap
    confirm_all(client)
    fake.net['dp']['r2'] = [
        r for r in fake.net['dp']['r2'] if 'guests' not in r
    ]
    fake.net['ap']['r2'] = [
        r for r in fake.net['ap']['r2'] if 'wifi141' not in r
        and 'virtual"' not in r
    ]
    fake.acl['r2'] = [r for r in fake.acl['r2'] if '"guests"' not in r]
    refresh(client)
    guests = named(client, 'guests')
    assert {m['device']: m['state'] for m in guests['members']} == {
        'r1': 'ok', 'r2': 'stale',
    }
    assert get(client)['pending'] == 0


def test_ac5_a_new_device_matches_the_confirmed_networks_by_vlan(
    tmp_path, monkeypatch,
):
    fake = Fake()
    fake.acl['r3'] = []
    fake.poll_err = {('r3', t) for t in ('ap', 'apcfg', 'dp')}
    mod = load_backend(tmp_path, monkeypatch, fake, config_text=THREE)
    client = mod.app.test_client()
    captured(fake, 'r1', 'ccr')
    captured(fake, 'r2', 'ax3')
    refresh(client)
    # AC11: r3's tables were never read: unknown, no proposals for it
    body = get(client)
    r3 = next(d for d in body['devices'] if d['name'] == 'r3')
    assert (r3['state'], r3['lists']) == ('unknown', [])
    assert not any(p['device'] == 'r3' for p in body['proposals'])
    confirm_all(client)
    before = mod.store.query('SELECT * FROM network_members')
    fake.poll_err = set()
    captured(fake, 'r3', 'ax3')
    refresh(client)
    body = get(client)
    assert {
        (p['list'], p['reason'], p['network']) for p in body['proposals']
    } == {
        ('private', 'same_vlan', named(client, 'private')['id']),
        ('IOT', 'same_vlan', named(client, 'IOT')['id']),
        ('guests', 'same_vlan', named(client, 'guests')['id']),
    }
    assert next(d for d in body['devices'] if d['name'] == 'r3')[
        'state'
    ] == 'new'
    assert mod.store.query('SELECT * FROM network_members') == before
    assert fake.writes == []


def test_ac8_a_confirmed_router_with_a_new_vlan_gets_only_that_proposal(cap):
    client, fake = cap
    confirm_all(client)
    before = get(client)['networks']
    fake.net['dp']['r2'].append(
        row(**{'name': 'cams', 'vlan-id': 300, 'interface-list': 'cams'}),
    )
    fake.net['vlan']['r2'].append(
        row(**{'name': 'VLAN300', 'vlan-id': 300, 'comment': 'Cameras VLAN'}),
    )
    refresh(client)
    body = get(client)
    (p,) = body['proposals']
    assert (p['device'], p['list'], p['reason'], p['network']) == (
        'r2', 'cams', 'new', {'new': 'Cameras'},
    )
    assert body['networks'] == before


def test_ac11_a_failed_network_read_keeps_the_rows_and_the_mappings(cap):
    client, fake = cap
    confirm_all(client)
    fake.poll_err = {('r2', 'ap'), ('r2', 'dp'), ('r2', 'apcfg')}
    refresh(client)
    body = get(client)
    assert body['pending'] == 0
    assert named(client, 'guests')['members'][1]['state'] == 'ok'


def read_failed(client):
    return [d['read_failed'] for d in get(client)['devices']]


def test_a_router_that_was_not_read_is_read_failed_until_a_good_refresh(cap):
    client, fake = cap
    assert read_failed(client) == [False, False]
    fake.down_on_read = {'r2'}
    refresh(client)
    assert read_failed(client) == [False, True]
    fake.down_on_read = set()
    refresh(client)
    assert read_failed(client) == [False, False]


@pytest.mark.parametrize('tag', NET_KEYS)
def test_a_network_table_that_failed_makes_read_failed(cap, tag):
    client, fake = cap
    fake.poll_err = {('r2', tag)}
    refresh(client)
    assert read_failed(client) == [False, True]
    fake.poll_err = set()
    refresh(client)
    assert read_failed(client) == [False, False]


def test_a_missing_acl_makes_read_failed(cap):
    client, fake = cap
    fake.poll_err = {('r2', 'acl')}
    refresh(client)
    assert read_failed(client) == [False, True]


def test_an_acl_fetch_outside_refresh_does_not_change_read_failed(cap):
    client, fake = cap
    confirm_all(client)
    assert post(
        client, '/api/master/import',
        {'choices': {}},
    ).status_code == 200
    fake.down_on_read = {'r2'}
    refresh(client)
    fake.down_on_read = set()
    preview = post(client, '/api/networks/link', {'dry_run': True})
    assert preview.status_code == 200
    assert read_failed(client) == [False, True]
    refresh(client)
    fake.down_on_read = {'r2'}
    post(client, '/api/networks/link', {'dry_run': True})
    assert read_failed(client) == [False, False]


def test_ac9_a_reimport_keeps_the_networks_and_lists_the_new_device_as_new(
    tmp_path, monkeypatch,
):
    fake = Fake()
    fake.acl['r3'] = []
    captured(fake, 'r1', 'ccr')
    captured(fake, 'r2', 'ax3')
    first = load_backend(tmp_path, monkeypatch, fake)
    client = first.app.test_client()
    refresh(client)
    confirm_all(client)
    captured(fake, 'r3', 'ax3')
    monkeypatch.setenv('PATYK_REIMPORT_CONFIG', '1')
    mod = load_backend(tmp_path, monkeypatch, fake, config_text=THREE)
    client = mod.app.test_client()
    body = get(client)
    assert sorted(n['name'] for n in body['networks']) == [
        'IOT', 'guests', 'private',
    ]
    assert [(d['name'], d['state']) for d in body['devices']] == [
        ('r1', 'ok'), ('r2', 'ok'), ('r3', 'new'),
    ]
    assert body['pending'] == 3


def test_every_network_write_tells_the_ui(mod, monkeypatch):
    client = mod.app.test_client()
    emitted = []
    monkeypatch.setattr(
        mod.socketio, 'emit', lambda name, data=None, **k: emitted.append(
            name,
        ),
    )
    post(client, '/api/networks', {'name': 'X'})
    assert emitted == ['master_update', 'candidates_update']
    emitted.clear()
    post(client, '/api/networks', {'name': ''})
    assert emitted == []


def master_rule(rid, interface, mac='', action='reject'):
    return {
        'id': rid * 32, 'mac': mac, 'interface': interface,
        'action': action, 'comment': '', 'disabled': False,
    }


def test_a_network_that_a_master_rule_uses_cannot_be_deleted(mod):
    client = mod.app.test_client()
    nid = post(client, '/api/networks', {'name': 'A'}).get_json()['network']
    master.save(
        mod.store, [
            master_rule('a', f'@{nid}'),
            master_rule('b', '@9', 'AA:BB:CC:DD:EE:01'),
            master_rule('c', 'private', 'AA:BB:CC:DD:EE:02'),
        ],
    )
    r = post(client, '/api/networks/delete', {'id': nid})
    assert (r.status_code, r.get_json()['error']) == (409, 'network_in_use')
    body = get(client)
    assert body['networks'][0]['rules'] == 1
    assert body['unknown_tokens'] == ['@9']
    assert body['links'] == []


def test_members_of_a_removed_or_unreadable_router_are_marked(mod):
    client = mod.app.test_client()
    nid = post(client, '/api/networks', {'name': 'A'}).get_json()['network']
    for device, name in (('zz', 'x'), ('r1', 'y')):
        mod.store.execute(
            'INSERT INTO network_members VALUES (?, ?, ?)',
            (device, name, nid),
        )
    mod.net_rows.pop('r1')
    (net,) = get(client)['networks']
    assert {(m['device'], m['state']) for m in net['members']} == {
        ('zz', 'gone'), ('r1', 'unknown'),
    }
    assert net['missing_on'] == ['r2']
