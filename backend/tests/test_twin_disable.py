"""Two master rules that are one router rule must agree on `disabled`:
edits, fixes and rollbacks that would make them differ are refused, member
writes may not create twins, and a shadowed twin reports `twin`. Fakes and
captured fixtures only; the `nets` fixture also checks, after every per-rule
write, that no enabled rule lost its live router rule."""
import json

import pytest
from backend_libs import master
from backend_libs import networks
from conftest import post
from conftest import row
from test_api_networks import master_rule
from test_api_networks import refresh
from test_api_networks_sync import nets  # noqa: F401  (fixture)
from test_api_networks_sync import read
from test_api_plan import apply
from test_api_plan import preview
from test_networks_iteration2 import RAW
from test_networks_iteration2 import TOK
from test_networks_iteration2 import twins

DISABLE = '/api/master/rule/disable'
ENABLE = '/api/master/rule/enable'
RAW_KEY, TOK_KEY = '|guests|reject', '|@1|reject'


@pytest.fixture
def pair(nets):  # noqa: F811
    mod, client, fake = nets
    twins(mod, fake)
    refresh(client)
    fake.writes.clear()
    return mod, client, fake


def differ(mod):
    """A legacy pair: the shadowed twin disabled, the kept one enabled."""
    rules = master.load(mod.store)
    rules[1]['disabled'] = True
    master.save(mod.store, rules)


def untouched(mod, fake, before):
    saved, acl, count = before
    assert master.load(mod.store) == saved
    assert fake.acl['r1'] == acl
    assert fake.writes == []
    assert len(mod.history.list()) == count


def snapshot_of(mod, fake):
    return master.load(mod.store), list(fake.acl['r1']), len(
        mod.history.list(),
    )


@pytest.mark.parametrize(
    ('target', 'other'), [(RAW, TOK_KEY), (TOK, RAW_KEY)],
)
def test_disabling_either_twin_is_refused_naming_router_and_twin(
    pair, target, other,
):
    mod, client, fake = pair
    before = snapshot_of(mod, fake)
    response = post(client, DISABLE, {'id': target})
    assert response.status_code == 409
    error = response.get_json()['error']
    assert error.startswith('on r1, ')
    assert RAW_KEY in error and TOK_KEY in error and other in error
    assert 'Networks page' in error
    untouched(mod, fake, before)


@pytest.mark.parametrize('target', [RAW, TOK])
def test_enabling_one_of_two_disabled_twins_is_refused(pair, target):
    mod, client, fake = pair
    rules = [{**m, 'disabled': True} for m in master.load(mod.store)]
    master.save(mod.store, rules)
    fake.acl['r1'] = [
        row(
            **{
                **json.loads(fake.acl['r1'][0]),
                'disabled': 'true',
            },
        ),
    ]
    before = snapshot_of(mod, fake)
    assert post(client, ENABLE, {'id': target}).status_code == 409
    untouched(mod, fake, before)


def test_linked_twins_disable_as_one_rule(pair):
    mod, client, fake = pair
    body = preview(client, '/api/networks/link')
    assert apply(
        client, '/api/networks/link',
        body['state'],
    ).status_code == 200
    (merged,) = master.load(mod.store)
    assert post(client, DISABLE, {'id': merged['id']}).status_code == 200
    assert json.loads(fake.acl['r1'][0])['disabled'] == 'true'


def test_a_rule_without_a_twin_disables(nets):  # noqa: F811
    mod, client, fake = nets
    response = post(client, DISABLE, {'id': 'a' * 32})
    assert response.status_code == 200, response.get_json()
    assert json.loads(fake.acl['r1'][0])['disabled'] == 'true'


def test_a_comment_edit_on_a_twin_is_not_refused(pair):
    mod, client, fake = pair
    response = post(
        client, '/api/master/rule/update', {'id': RAW, 'comment': 'x'},
    )
    assert response.status_code == 200, response.get_json()


def test_a_twin_on_an_unconfigured_router_is_ignored(nets):  # noqa: F811
    mod, client, fake = nets
    created = post(client, '/api/networks', {'name': 'Elsewhere'})
    network = created.get_json()['network']
    mod.store.execute(
        'INSERT INTO network_members (device, list, network)'
        ' VALUES (?, ?, ?)', ('r3', 'x', network),
    )
    master.save(
        mod.store, [master_rule('d', 'x'), master_rule('e', f'@{network}')],
    )
    response = post(client, DISABLE, {'id': 'd' * 32})
    assert response.status_code == 200, response.get_json()


def test_a_legacy_differing_pair_can_be_made_to_agree(pair):
    mod, client, fake = pair
    differ(mod)
    assert post(
        client, '/api/master/rule/update', {'id': TOK, 'comment': 'x'},
    ).status_code == 200
    response = post(client, ENABLE, {'id': TOK})
    assert response.status_code == 200, response.get_json()
    assert [m['disabled'] for m in master.load(mod.store)] == [False, False]


def test_a_fix_that_makes_twins_differ_is_refused(pair):
    mod, client, fake = pair
    fake.acl['r1'] = [
        row(
            **{
                **json.loads(fake.acl['r1'][0]),
                'disabled': 'true',
            },
        ),
    ]
    refresh(client)
    finding = next(
        f for f in read(client, '/api/master/inconsistencies')['findings']
        if f['device'] == 'r1' and 'master_to_device'
        in [o['id'] for o in f['options']]
    )
    before = snapshot_of(mod, fake)
    response = post(
        client, '/api/master/fix', {
            'dry_run': True, 'finding_id': finding['id'],
            'option': 'master_to_device',
        },
    )
    assert response.status_code == 409
    assert 'same rule' in response.get_json()['error']
    untouched(mod, fake, before)


def test_a_rollback_that_makes_twins_differ_is_refused(pair):
    mod, client, fake = pair
    differ(mod)
    assert post(
        client, '/api/master/rule/update', {'id': TOK, 'comment': 'x'},
    ).status_code == 200
    assert post(client, ENABLE, {'id': TOK}).status_code == 200
    then = mod.history.list()[-1]['id']
    before = snapshot_of(mod, fake)
    response = post(
        client, f'/api/history/{then}/rollback', {'dry_run': True},
    )
    assert response.status_code == 409
    assert 'same rule' in response.get_json()['error']
    assert snapshot_of(mod, fake) == before


def test_the_token_rule_is_kept_when_it_comes_first(pair):
    mod, client, fake = pair
    token, raw = reversed(master.load(mod.store))
    master.save(mod.store, [token, {**raw, 'disabled': True}])
    status = read(client)['status']
    assert status[TOK]['r1']['state'] != 'twin'
    assert status[RAW]['r1'] == {
        'state': 'twin', 'of': TOK, 'disagrees': True,
        'router_disabled': False,
    }


def test_a_shadowed_twin_reports_twin_and_other_networks_stay_absent(pair):
    mod, client, fake = pair
    status = read(client)['status']
    assert status[RAW]['r1']['state'] == 'in_sync'
    assert status[TOK]['r1'] == {
        'state': 'twin', 'of': RAW, 'disagrees': False,
        'router_disabled': False,
    }
    assert status[TOK]['r2']['state'] != 'twin'
    master.save(mod.store, [master_rule('d', '@9')])
    assert read(client)['status'][RAW]['r1'] == {'state': 'no_network'}


def members(mod):
    return networks.load(mod.store)


def test_a_member_move_that_makes_a_twin_is_refused(nets):  # noqa: F811
    mod, client, fake = nets
    master.save(
        mod.store, [master_rule('d', 'private'), master_rule('e', '@1')],
    )
    assert post(
        client, '/api/networks/member/delete',
        {'device': 'r1', 'list': 'guests'},
    ).status_code == 200
    stored = members(mod)
    emitted = []
    mod.socketio.emit = lambda *a, **k: emitted.append(a)
    response = post(
        client, '/api/networks/member',
        {'device': 'r1', 'list': 'private', 'network': 1},
    )
    assert response.status_code == 409
    assert response.get_json()['error'] == 'makes_twin_rules'
    assert members(mod) == stored
    assert emitted == []


def twinned_on_r2(nets):  # noqa: F811
    """d `private` and e `@1` are twins on r2 only (r2: private is network
    1); on r1 network 1 is `guests`, so there they are not."""
    mod, client, fake = nets
    for device, name in (('r2', 'haven'), ('r2', 'private')):
        post(
            client, '/api/networks/member/delete',
            {'device': device, 'list': name},
        )
    assert post(
        client, '/api/networks/member',
        {'device': 'r2', 'list': 'private', 'network': 1},
    ).status_code == 200
    master.save(
        mod.store, [master_rule('d', 'private'), master_rule('e', '@1')],
    )
    return mod, client, fake


def test_a_pair_twinned_on_r2_is_a_new_pair_when_made_on_r1_by_a_member(
    nets,  # noqa: F811
):
    mod, client, fake = twinned_on_r2(nets)
    assert post(
        client, '/api/networks/member/delete',
        {'device': 'r1', 'list': 'guests'},
    ).status_code == 200
    stored = members(mod)
    response = post(
        client, '/api/networks/member',
        {'device': 'r1', 'list': 'private', 'network': 1},
    )
    assert response.status_code == 409
    assert response.get_json()['error'] == 'makes_twin_rules'
    assert members(mod) == stored


def test_an_interface_edit_may_not_move_a_twin_pair_to_another_router(
    nets,  # noqa: F811
):
    mod, client, fake = twinned_on_r2(nets)
    saved = master.load(mod.store)
    response = post(
        client, '/api/master/rule/update',
        {'id': 'd' * 32, 'interface': 'guests'},
    )
    assert response.status_code == 409
    assert response.get_json()['error'] == (
        'on r1, |guests|reject and |@1|reject would be the same rule'
    )
    assert master.load(mod.store) == saved


def test_a_confirm_that_makes_a_twin_rolls_back_its_network(
    nets,  # noqa: F811
):
    mod, client, fake = nets
    master.save(
        mod.store, [master_rule('d', 'private'), master_rule('e', '@1')],
    )
    assert post(
        client, '/api/networks/member/delete',
        {'device': 'r1', 'list': 'guests'},
    ).status_code == 200
    stored = members(mod)
    count = len(mod.store.query('SELECT id FROM networks'))
    response = post(
        client, '/api/networks/confirm', {
            'items': [
                {'device': 'r1', 'list': 'private', 'network': 1},
                {'device': 'r2', 'list': 'private', 'network': {'new': 'N'}},
            ],
        },
    )
    assert response.status_code == 409
    assert response.get_json()['error'] == 'makes_twin_rules'
    assert members(mod) == stored
    # the network created by the same confirm is rolled back too
    assert len(mod.store.query('SELECT id FROM networks')) == count


def test_member_writes_without_a_new_pair_still_work(pair):
    mod, client, fake = pair
    # the existing twin pair (guests, @1) is not touched by these
    assert post(
        client, '/api/networks/member/delete',
        {'device': 'r2', 'list': 'private'},
    ).status_code == 200
    assert post(
        client, '/api/networks/member',
        {'device': 'r2', 'list': 'private', 'network': 2},
    ).status_code == 200
    assert post(
        client, '/api/networks/confirm', {
            'items': [{'device': 'r2', 'list': 'private', 'network': 2}],
        },
    ).status_code == 200


def twinned_on_both(nets):  # noqa: F811
    """d `guests` and e `@1` are twins on r1 (guests is network 1 there) and
    on r2 (its list for network 1 is renamed `guests`)."""
    mod, client, fake = nets
    mod.store.execute(
        "UPDATE network_members SET list = 'guests'"
        " WHERE device = 'r2' AND network = 1",
    )
    master.save(
        mod.store, [master_rule('d', 'guests'), master_rule('e', '@1')],
    )
    fake.writes.clear()
    return mod, client, fake


def test_a_pair_twinned_on_two_routers_refuses_disable_naming_a_router(
    nets,  # noqa: F811
):
    mod, client, fake = twinned_on_both(nets)
    assert {
        p[0] for p in networks.twin_pairs(
            master.load(mod.store), {
                'r1': {1: 'guests'}, 'r2': {1: 'guests'},
            },
        )
    } == {'r1', 'r2'}
    saved = master.load(mod.store)
    for target in ('d', 'e'):
        response = post(client, DISABLE, {'id': target * 32})
        assert response.status_code == 409
        assert response.get_json()['error'].startswith(('on r1, ', 'on r2, '))
    assert master.load(mod.store) == saved
    assert fake.writes == []


def test_a_pair_twinned_on_two_routers_refuses_a_one_sided_enable(
    nets,  # noqa: F811
):
    mod, client, fake = twinned_on_both(nets)
    master.save(
        mod.store, [
            {**m, 'disabled': True} for m in master.load(mod.store)
        ],
    )
    saved = master.load(mod.store)
    response = post(client, ENABLE, {'id': 'd' * 32})
    assert response.status_code == 409
    assert response.get_json()['error'].startswith(('on r1, ', 'on r2, '))
    assert master.load(mod.store) == saved


def test_a_member_change_on_one_router_that_removes_a_twin_is_allowed(
    nets,  # noqa: F811
):
    mod, client, fake = twinned_on_both(nets)
    response = post(
        client, '/api/networks/member/delete',
        {'device': 'r1', 'list': 'guests'},
    )
    assert response.status_code == 200, response.get_json()
    assert {'device': 'r1', 'list': 'guests', 'network': 1} not in (
        members(mod)[1]
    )
    still = post(client, DISABLE, {'id': 'd' * 32})
    assert still.status_code == 409
    assert still.get_json()['error'].startswith('on r2, ')


def test_an_edit_that_moves_a_pair_from_r1_to_r2_is_refused(
    nets,  # noqa: F811
):
    mod, client, fake = nets
    master.save(
        mod.store, [master_rule('d', 'guests'), master_rule('e', '@1')],
    )
    saved = master.load(mod.store)
    # r1: twins as before the edit; the edit makes them twins on r2 only
    response = post(
        client, '/api/master/rule/update',
        {'id': 'd' * 32, 'interface': 'haven'},
    )
    assert response.status_code == 409
    assert response.get_json()['error'] == (
        'on r2, |haven|reject and |@1|reject would be the same rule'
    )
    assert master.load(mod.store) == saved


@pytest.mark.parametrize(
    ('kept', 'shadowed', 'router'),
    [(True, False, True), (False, True, False), (False, True, None)],
)
def test_a_shadowed_twin_says_how_it_disagrees(pair, kept, shadowed, router):
    mod, client, fake = pair
    rules = master.load(mod.store)
    rules[0]['disabled'], rules[1]['disabled'] = kept, shadowed
    master.save(mod.store, rules)
    fake.acl['r1'] = [] if router is None else [
        row(
            **{
                **json.loads(fake.acl['r1'][0]),
                'disabled': str(router).lower(),
            },
        ),
    ]
    refresh(client)
    assert read(client)['status'][TOK]['r1'] == {
        'state': 'twin', 'of': RAW, 'disagrees': True,
        'router_disabled': router,
    }


@pytest.mark.parametrize(
    ('drifted', 'expected'), [
        (['true', 'false'], False), (['true'] * 2, True),
    ],
)
def test_a_twins_router_rule_is_off_only_if_every_copy_is(
    pair, drifted, expected,
):
    mod, client, fake = pair
    fields = json.loads(fake.acl['r1'][0])
    fake.acl['r1'] = [
        row(**{**fields, '.id': f'*{i}', 'disabled': off})
        for i, off in enumerate(drifted, 1)
    ]
    refresh(client)
    state = read(client)['status'][TOK]['r1']
    assert state['router_disabled'] is expected


def test_three_rules_twinned_in_a_chain_name_each_routers_first(pair):
    mod, client, fake = pair
    third = {**master_rule('f', 'haven'), 'disabled': True}
    master.save(mod.store, [*master.load(mod.store), third])
    status = read(client)['status']
    assert [
        (status[i][r]['of'], status[i][r]['disagrees'])
        for i, r in ((TOK, 'r1'), ('f' * 32, 'r2'))
    ] == [(RAW, False), (TOK, True)]


@pytest.mark.parametrize('rid', ['a', 'd'])
def test_details_of_a_twin_without_a_mac_carry_the_other_rule(pair, rid):
    mod, client, fake = pair
    master.save(
        mod.store, [master_rule('a', 'private'), *master.load(mod.store)],
    )
    body = read(client, f'/api/master/rule/{TOK}/details')
    (entry,) = body['rules']
    other = entry['status']['r1']['other']
    assert other['number'] == 1
    assert (other['rule']['interface'], other['rule']['comment']) == (
        'guests', 'raw',
    )
    body = read(client, f'/api/master/rule/{rid * 32}/details')
    assert 'other' not in body['rules'][0]['status']['r1']


def test_a_new_pair_names_the_first_configured_router_and_rules(
    nets,  # noqa: F811
):
    mod, client, fake = twinned_on_both(nets)
    mod.store.execute(
        'INSERT INTO network_members (device, list, network)'
        " VALUES ('a0', 'guests', 1)",
    )
    rules = [
        master_rule('d', 'guests'), master_rule('e', '@1'),
        master_rule('f', 'private'), master_rule('a', 'private'),
    ]
    assert mod.twin_conflict([], rules) == (
        'on r1, |guests|reject and |@1|reject would be the same rule'
    )


def test_a_new_pair_says_that_its_router_is_not_configured(
    nets,  # noqa: F811
):
    mod, client, fake = nets
    network = post(client, '/api/networks', {'name': 'Elsewhere'})
    nid = network.get_json()['network']
    mod.store.execute(
        'INSERT INTO network_members (device, list, network)'
        " VALUES ('r3', 'x', ?)", (nid,),
    )
    rules = [master_rule('d', 'x'), master_rule('e', f'@{nid}')]
    assert mod.twin_conflict([], rules) == (
        f'on r3 (not configured), |x|reject and |@{nid}|reject '
        'would be the same rule'
    )


def test_a_new_pair_is_the_one_of_the_earliest_rules(nets):  # noqa: F811
    mod, client, fake = nets
    macs = [f'02:00:00:00:00:{i:02X}' for i in range(8)]
    rules = [
        master_rule(f'{i:x}', interface, mac)
        for i, (mac, interface) in enumerate(
            (mac, interface) for mac in macs
            for interface in ('guests', '@1')
        )
    ]
    assert mod.twin_conflict([], rules) == (
        f'on r1, {macs[0]}|guests|reject and {macs[0]}|@1|reject '
        'would be the same rule'
    )
