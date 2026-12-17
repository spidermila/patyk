"""Gap tests for network names: tokens never reach a router, rollback after a
mapping change, API ambiguity and hostile input, schema migration idempotence.
Fakes and captured fixtures only."""
import json

import pytest
from backend_libs import master
from backend_libs.store import Store
from conftest import Fake
from conftest import load_backend
from conftest import post
from test_api_networks import captured
from test_api_networks import confirm_all
from test_api_networks import get
from test_api_networks import master_rule
from test_api_networks import refresh
from test_api_networks import THREE
from test_api_networks_sync import nets  # noqa: F401  (fixture)
from test_api_networks_sync import read
from test_api_networks_sync import sync_all
from test_api_networks_sync import writes
from test_api_plan import apply
from test_api_plan import preview
from test_api_plan import SYNC
from test_networks import v4_db


def test_no_token_ever_reaches_a_router(nets):  # noqa: F811
    """A write or stored ACL row containing '@' would mean a master token
    leaked into router vocabulary."""
    mod, client, fake = nets
    sync_all(client)
    assert apply(
        client, '/api/master/fix-all',
        preview(client, '/api/master/fix-all')['state'],
        accept_verdict_changes=True,
    ).status_code == 200
    assert writes(fake)
    assert not any('@' in c for c in writes(fake))
    for acl in fake.acl.values():
        assert not any('@' in r for r in acl)
    assert [json.loads(r)['interface'] for r in fake.acl['r1']] == [
        'guests', 'private',
    ]
    assert [json.loads(r)['interface'] for r in fake.acl['r2']] == [
        'haven', 'private',
    ]


def test_a_router_lacking_the_network_is_never_written_for_it(
    nets,  # noqa: F811
):
    mod, client, fake = nets
    post(client, '/api/networks', {'name': 'Cams'})
    rule = {**master_rule('f', '@3'), 'comment': 'cams deny'}
    master.save(mod.store, [rule])
    post(
        client, '/api/networks/confirm',
        {'items': [{'device': 'r1', 'list': 'IOT', 'network': 3}]},
    )
    fake.writes.clear()
    body = preview(client, SYNC)
    r1, r2 = body['devices']
    # r1 owns the network: it gets the rule; r2 lacks it: nothing
    assert any('interface=IOT' in o['cmd'] for o in r1['ops'])
    assert r2['ops'] == []
    sync_all(client)
    assert not any('@' in c for c in writes(fake))
    assert all('cams deny' not in c for c in writes(fake) if 'wifi' in c)
    status = read(client)['status']['f' * 32]
    assert status['r2']['state'] == 'no_network'


def test_rollback_after_a_mapping_change_uses_todays_names(
    nets,  # noqa: F811
):
    mod, client, fake = nets
    sync_all(client)
    snapshot = mod.history.list()[0]['id']
    # r2's guests network now lives in another list
    fake.net['dp']['r2'] = [
        r.replace('"haven"', '"visitors"') for r in fake.net['dp']['r2']
    ]
    refresh(client)
    assert post(
        client, '/api/networks/member',
        {'device': 'r2', 'list': 'visitors', 'network': 1},
    ).status_code in (200, 409)
    post(
        client, '/api/networks/member/delete',
        {'device': 'r2', 'list': 'haven'},
    )
    post(
        client, '/api/networks/member',
        {'device': 'r2', 'list': 'visitors', 'network': 1},
    )
    fake.writes.clear()
    url = f'/api/history/{snapshot}/rollback'
    plan = preview(client, url)
    response = apply(client, url, plan['state'], accept_verdict_changes=True)
    assert response.status_code == 200, response.get_json()
    assert not any('@' in c for c in writes(fake))
    assert not any('haven' in c for c in writes(fake) if '/add' in c)
    assert read(client)['rules'][0]['interface'] == '@1'


def r3_ambiguous(fake):
    fake.net['ap']['r3'] = [
        json.dumps({
            'name': 'w', 'configuration': 'c', 'datapath.vlan-id': 131,
        }),
    ]
    fake.net['apcfg']['r3'] = [
        json.dumps({
            'name': 'c', 'ssid': 'mynet-iot', 'datapath': 'd',
            'datapath.vlan-id': 131,
        }),
    ]
    fake.net['dp']['r3'] = [
        json.dumps({
            'name': 'd', 'vlan-id': 131, 'interface-list': 'zz',
        }),
    ]
    fake.net['vlan']['r3'] = []
    fake.net['dhcp']['r3'] = []
    fake.acl['r3'] = []


def test_ambiguous_proposal_is_not_applied_by_the_api(tmp_path, monkeypatch):
    fake = Fake()
    captured(fake, 'r1', 'ccr')
    captured(fake, 'r2', 'ax3')
    mod = load_backend(tmp_path, monkeypatch, fake, config_text=THREE)
    client = mod.app.test_client()
    r3_ambiguous(fake)
    refresh(client)
    assert confirm_all(
        client, {
            'proposals': [
                p for p in get(client)['proposals'] if p['device'] != 'r3'
            ],
        },
    ).status_code == 200
    (p,) = (p for p in get(client)['proposals'] if p['device'] == 'r3')
    assert (p['reason'], p['network']) == ('ambiguous', None)
    assert len(p['candidates']) == 2
    before = mod.store.query('SELECT * FROM network_members')
    for network in (None, 'new:', 'ambiguous'):
        r = post(
            client, '/api/networks/confirm',
            {'items': [{'device': 'r3', 'list': 'zz', 'network': network}]},
        )
        assert r.status_code in (400, 404), network
    assert mod.store.query('SELECT * FROM network_members') == before
    assert get(client)['pending'] == 1


@pytest.mark.parametrize('body', [[], 'x', 5, None])
def test_non_object_bodies_are_rejected_not_crashed(nets, body):  # noqa: F811
    mod, client, fake = nets
    for url in (
        '/api/networks', '/api/networks/update', '/api/networks/delete',
        '/api/networks/member', '/api/networks/member/delete',
        '/api/networks/confirm', '/api/networks/link',
    ):
        r = post(client, url, body)
        assert 400 <= r.status_code < 500, (url, r.status_code)
    assert len(get(client)['networks']) == 2


@pytest.mark.parametrize(
    'value', [
        True, 1.5, '1', [1], {'a': 1}, -1, 2 ** 70,
    ],
)
def test_odd_network_ids_are_404_or_400_never_500(nets, value):  # noqa: F811
    mod, client, fake = nets
    for url, body in (
        ('/api/networks/update', {'id': value, 'name': 'Z'}),
        ('/api/networks/delete', {'id': value}),
        (
            '/api/networks/member',
            {'device': 'r1', 'list': 'IOT', 'network': value},
        ),
    ):
        r = post(client, url, body)
        assert 400 <= r.status_code < 500, (url, value, r.status_code)
    assert len(get(client)['networks']) == 2


@pytest.mark.parametrize(
    'items', [
        'x', {'a': 1}, [1], [None], [{}], [{'device': 1, 'list': 2}],
        [{'device': 'r1', 'list': ['IOT'], 'network': 'ignore'}],
    ],
)
def test_confirm_with_hostile_items_is_a_4xx(nets, items):  # noqa: F811
    mod, client, fake = nets
    r = post(client, '/api/networks/confirm', {'items': items})
    assert 400 <= r.status_code < 500
    assert mod.store.query('SELECT count(*) FROM network_members')[0][0] == 4


def test_a_token_in_a_device_rule_interface_is_refused(nets):  # noqa: F811
    mod, client, fake = nets
    r = post(
        client, '/api/master/rule', {
            **master_rule('z', '@1'), 'interface': '@1;/system reset',
        },
    )
    assert r.status_code in (400, 404, 405)
    assert master.load(mod.store)[0]['interface'] == '@1'


def test_reopening_a_migrated_v4_database_changes_nothing(tmp_path):
    path = v4_db(tmp_path)
    first = Store.open(path)
    first.conn.execute("INSERT INTO networks (name) VALUES ('Guests')")
    first.conn.execute(
        "INSERT INTO network_members VALUES ('r1', 'guests', 1)",
    )
    first.conn.commit()
    first.conn.close()
    again = Store.open(path)
    assert again.query('PRAGMA user_version')[0][0] == 5
    assert [r[0] for r in again.query('SELECT name FROM networks')] == [
        'Guests',
    ]
    assert again.query('SELECT count(*) FROM master_rules')[0][0] == 1
    assert again.query('SELECT value FROM settings')[0][0] in ('1', 1)
    again.conn.close()
