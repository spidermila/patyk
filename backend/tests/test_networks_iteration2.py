"""Regression tests for the review of the network-names feature: twin rules,
linking raw names of one network, lists whose name a router command cannot
carry, hostile API input. Fakes and captured fixtures only."""
import json

import pytest
from backend_libs import master
from backend_libs import networks
from conftest import post
from test_api_networks import master_rule
from test_api_networks import refresh
from test_api_networks_sync import acl_row
from test_api_networks_sync import nets  # noqa: F401  (fixture)
from test_api_networks_sync import read
from test_api_plan import apply
from test_api_plan import preview
from test_api_plan import SYNC

RAW, TOK = 'd' * 32, 'e' * 32  # master ids of the twins


def twins(mod, fake):
    """Master `guests` and `@1` (the same rule on r1), r1 holds it."""
    master.save(
        mod.store, [
            {**master_rule('d', 'guests'), 'comment': 'raw'},
            {**master_rule('e', '@1'), 'comment': 'tok'},
        ],
    )
    fake.acl['r1'] = [acl_row('*1', 'guests', comment='raw')]
    fake.acl['r2'] = [acl_row('*A', 'haven', comment='tok')]


def r1_rules(fake):
    return [json.loads(r) for r in fake.acl['r1']]


def test_deleting_a_shadowed_twin_keeps_the_others_router_rule(
    nets,  # noqa: F811
):
    mod, client, fake = nets
    twins(mod, fake)
    refresh(client)
    response = post(client, '/api/master/rule/delete', {'id': TOK})
    assert response.status_code == 200, response.get_json()
    assert [r['comment'] for r in r1_rules(fake)] == ['raw']
    assert fake.acl['r2'] == []
    assert read(client)['status'][RAW]['r1']['state'] == 'in_sync'


def test_editing_a_shadowed_twin_does_not_touch_the_others_router_rule(
    nets,  # noqa: F811
):
    mod, client, fake = nets
    twins(mod, fake)
    refresh(client)
    response = post(
        client, '/api/master/rule/update', {'id': TOK, 'comment': 'new'},
    )
    assert response.status_code == 200, response.get_json()
    assert [r['comment'] for r in r1_rules(fake)] == ['raw']
    assert json.loads(fake.acl['r2'][0])['comment'] == 'new'


def test_a_new_twin_is_refused_on_create_and_edit(nets):  # noqa: F811
    mod, client, fake = nets
    master.save(
        mod.store, [
            {**master_rule('d', 'guests'), 'comment': 'raw'},
            master_rule('f', 'private'),
        ],
    )
    refresh(client)
    created = post(
        client, '/api/master/rule', {
            'mac': '', 'interface': '@1', 'action': 'reject', 'comment': 'x',
        },
    )
    assert created.status_code == 409
    edited = post(
        client, '/api/master/rule/update',
        {'id': 'f' * 32, 'interface': '@1'},
    )
    assert edited.status_code == 409
    assert [m['id'] for m in master.load(mod.store)] == [RAW, 'f' * 32]
    assert not any('add' in c for _, c in fake.writes)


def test_adopting_a_rule_that_would_twin_a_master_rule_is_refused(
    nets,  # noqa: F811
):
    mod, client, fake = nets
    master.save(mod.store, [{**master_rule('d', 'guests'), 'comment': 'raw'}])
    fake.acl['r1'] = [acl_row('*1', 'guests', comment='raw')]
    fake.acl['r2'] = [acl_row('*A', 'haven', comment='x')]
    refresh(client)
    finding = next(
        f for f in read(client, '/api/master/inconsistencies')['findings']
        if f['device'] == 'r2' and 'adopt' in [o['id'] for o in f['options']]
    )
    response = post(
        client, '/api/master/fix', {
            'dry_run': True, 'finding_id': finding['id'], 'option': 'adopt',
        },
    )
    assert response.status_code == 409
    assert [m['id'] for m in master.load(mod.store)] == [RAW]


def test_twin_pairs_ignores_rules_of_a_network_the_router_lacks():
    rules = [
        {**master_rule('a', '@1'), 'comment': ''},
        {**master_rule('b', 'x'), 'comment': ''},
    ]
    assert networks.twin_pairs(rules, {'r': {2: 'x'}}) == set()
    assert networks.twin_pairs(rules, {'r': {1: 'x'}}) == {
        ('r', frozenset(('a' * 32, 'b' * 32))),
    }


def test_linking_two_raw_names_of_one_network_merges_the_rules(
    nets,  # noqa: F811
):
    mod, client, fake = nets
    master.save(
        mod.store, [
            {**master_rule('d', 'guests'), 'comment': 'g'},
            {**master_rule('e', 'haven'), 'comment': 'g'},
            master_rule('f', 'LAN'),
        ],
    )
    fake.acl['r1'] = [acl_row('*1', 'guests', comment='g')]
    fake.acl['r2'] = [acl_row('*A', 'haven', comment='g')]
    for name in ('r1', 'r2'):
        fake.acl[name].append(acl_row('*F', 'LAN'))
    refresh(client)
    body = preview(client, '/api/networks/link')
    assert [e['ops'] for e in body['devices']] == [[], []]
    assert len(body['master_changes']) == 3
    assert 'merged' in body['master_changes'][2]
    response = apply(
        client, '/api/networks/link', body['state'],
        accept_verdict_changes=True,
    )
    assert response.status_code == 200, response.get_json()
    assert [(m['id'], m['interface']) for m in master.load(mod.store)] == [
        (RAW, '@1'), ('f' * 32, 'LAN'),
    ]
    assert len(fake.acl['r1']) == len(fake.acl['r2']) == 2


def test_a_plan_whose_master_apply_would_refuse_is_refused_in_the_preview(
    nets,  # noqa: F811
):
    mod, client, fake = nets
    master.save(mod.store, [master_rule('d', 'guests')])
    refresh(client)
    bad = [master_rule('d', 'guests'), master_rule('e', 'guests')]
    with mod.app.test_request_context():
        response = mod.run_plan(
            master.load(mod.store), bad,
            {'dry_run': True, 'names': ['r1']}, lambda n, c: [], {},
        )
    assert response[1] == 400


@pytest.fixture
def spaced(nets):  # noqa: F811
    """r2's list `haven` is called `guest list`, which a command cannot
    carry."""
    mod, client, fake = nets
    fake.net['dp']['r2'] = [
        r.replace('"haven"', '"guest list"') for r in fake.net['dp']['r2']
    ]
    refresh(client)
    return mod, client, fake


def test_a_list_name_with_a_space_is_unusable_and_never_proposed(spaced):
    mod, client, fake = spaced
    r2 = next(
        d for d in read(client, '/api/networks')['devices']
        if d['name'] == 'r2'
    )
    bad = next(i for i in r2['lists'] if i['list'] == 'guest list')
    assert bad['usable'] is False
    assert not [
        p for p in read(client, '/api/networks')['proposals']
        if p['list'] == 'guest list'
    ]


def test_confirming_an_unusable_list_is_a_400(spaced):
    mod, client, fake = spaced
    response = post(
        client, '/api/networks/confirm',
        {'items': [{'device': 'r2', 'list': 'guest list', 'network': 1}]},
    )
    assert (response.status_code, response.get_json()['error']) == (
        400, 'list_invalid',
    )


def stored_bad_member(mod, client):
    """A member saved before the check existed."""
    mod.store.execute(
        "DELETE FROM network_members WHERE device='r2' AND list='haven'",
    )
    mod.store.execute(
        'INSERT INTO network_members (device, list, network) '
        "VALUES ('r2', 'guest list', 1)",
    )


def test_a_stored_unusable_list_is_a_device_error_not_a_500(spaced):
    mod, client, fake = spaced
    stored_bad_member(mod, client)
    body = preview(client, SYNC)
    assert body['devices'][1] == {'device': 'r2', 'error': 'router error'}
    assert body['devices'][0]['device'] == 'r1'


def test_a_stored_unusable_list_fails_one_device_of_a_rule_change(spaced):
    mod, client, fake = spaced
    stored_bad_member(mod, client)
    response = post(
        client, '/api/master/rule', {
            'mac': '', 'interface': '@1', 'action': 'accept', 'comment': 'x',
        },
    )
    results = {r['device']: r for r in response.get_json()['results']}
    assert response.status_code == 502
    assert results['r1']['verified'] is True
    assert results['r2'] == {'device': 'r2', 'error': 'router error'}
    assert ('write', 'r2') not in fake.events


@pytest.mark.parametrize(
    'body', [
        {'device': 1, 'list': 'x'}, {'device': 'r1', 'list': ['x']},
        {'device': {'a': 1}, 'list': None},
    ],
)
def test_unassign_with_odd_types_is_a_404_not_a_500(nets, body):  # noqa: F811
    mod, client, fake = nets
    response = post(client, '/api/networks/member/delete', body)
    assert response.status_code == 404


def test_a_proposed_name_never_exceeds_the_limit():
    found = {
        'a': {
            'lists': [
                {
                    'list': 'x' * 60, 'usable': True, 'vlan_ids': [],
                    'ssids': [], 'interfaces': [], 'label': None,
                },
            ],
            'unlisted': [],
        },
    }
    out = networks.propose(found, ['a'], [], [])
    assert out[0]['network'] == {'new': 'x' * networks.MAX_NAME}
