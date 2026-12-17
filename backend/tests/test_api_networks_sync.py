"""A master rule on a network is written with each router's own list:
network 1 is the ccr's `guests` and the ax3's `haven`, network 2 is
`private` on both. Every router-facing flow runs in router vocabulary."""
import json

import pytest
from backend_libs import device
from backend_libs import master
from backend_libs import networks
from conftest import AUTH
from conftest import post
from conftest import row
from test_api_networks import captured
from test_api_networks import master_rule
from test_api_networks import refresh
from test_api_plan import apply
from test_api_plan import CAPS
from test_api_plan import device_comments
from test_api_plan import preview
from test_api_plan import SYNC
from test_api_plan import WIFI

M1, M2 = '02:00:00:00:00:01', '02:00:00:00:00:02'
G, P = 'a' * 32, 'b' * 32  # master ids
DENY_G = {**master_rule('a', '@1'), 'comment': 'guests deny'}
DENY_P = {**master_rule('b', '@2'), 'comment': 'private deny'}
ALLOW_G = {
    **master_rule('c', '@1', M1, 'accept'), 'comment': 'allow guests',
}


def acl_row(rule_id, interface, mac='', action='reject', comment=''):
    fields = {
        '.id': rule_id, 'action': action, 'interface': interface,
        'comment': comment,
    }
    if mac:
        fields['mac-address'] = mac
    return row(**fields)


def read(client, url='/api/master'):
    return client.get(url, headers=AUTH).get_json()


def live(mod, rules):
    """(master id, router) of every enabled rule whose router vocabulary
    key is an enabled rule on that configured router."""
    lists = networks.lists(networks.load(mod.store)[1])
    out = set()
    for d in mod.devices:
        on = {
            master.key_of(r) for r in (
                device.to_rule(json.loads(x), d.name, i)
                for i, x in enumerate(mod.fake.acl.get(d.name, []))
            ) if not r['disabled']
        }
        mine = lists.get(d.name, {})
        out |= {
            (m['id'], d.name) for m in rules if not m['disabled']
            and networks.local_key(master.key_of(m), mine) in on
        }
    return out


def keep_rules_live(mod, change_master):
    """change_master that asserts, after a 200, that no enabled rule lost
    its live router rule and every enabled rule written is live wherever
    its network is (one twin's write must not drop the other's rule)."""
    def wrapper(rules, old_key, rule, *args, **kwargs):
        old = master.load(mod.store) or []
        before = live(mod, old)
        result = change_master(rules, old_key, rule, *args, **kwargs)
        if result[1] != 200:
            return result
        new = master.load(mod.store) or []
        lists = networks.lists(networks.load(mod.store)[1])
        changed = {m['id'] for m in new if m not in old}
        if rule:
            changed.add(rule['id'])
        needed = {
            (m['id'], d.name) for m in new if not m['disabled']
            for d in mod.devices
            if networks.local_key(
                master.key_of(m), lists.get(d.name, {}),
            ) is not None and (
                (m['id'], d.name) in before or m['id'] in changed
            )
        }
        missing = needed - live(mod, new)
        assert not missing, f'enabled rule not live on router: {missing}'
        return result
    return wrapper


@pytest.fixture
def nets(mod, monkeypatch):
    """The ccr (r1) has `guests` and `private`; the ax3 (r2) `haven` and
    `private`; the master holds the two deny rules on their networks, r1
    has them and r2 has none."""
    mod.app.config['PROPAGATE_EXCEPTIONS'] = True
    monkeypatch.setattr(
        mod, 'change_master', keep_rules_live(mod, mod.change_master),
    )
    fake = mod.fake
    client = mod.app.test_client()
    captured(fake, 'r1', 'ccr')
    captured(fake, 'r2', 'ax3')
    fake.net['dp']['r2'] = [
        r.replace('"guests"', '"haven"') for r in fake.net['dp']['r2']
    ]
    fake.acl['r1'] = [
        acl_row('*1', 'guests', comment='guests deny'),
        acl_row('*2', 'private', comment='private deny'),
    ]
    fake.acl['r2'] = []
    refresh(client)
    for name in ('Guests', 'Private'):
        post(client, '/api/networks', {'name': name})
    members = [
        ('r1', 'guests', 1), ('r2', 'haven', 1),
        ('r1', 'private', 2), ('r2', 'private', 2),
    ]
    assert post(
        client, '/api/networks/confirm', {
            'items': [
                {'device': d, 'list': lst, 'network': n}
                for d, lst, n in members
            ],
        },
    ).status_code == 200
    master.save(mod.store, [DENY_G, DENY_P])
    fake.writes.clear()
    return mod, client, fake


def sync_all(client):
    state = preview(client, SYNC)['state']
    response = apply(client, SYNC, state, accept_verdict_changes=True)
    assert response.status_code == 200, response.get_json()


def writes(fake):
    return [c for _, c in fake.writes]


def test_sync_writes_each_router_its_own_list_name(nets):
    mod, client, fake = nets
    body = preview(client, SYNC)
    r1, r2 = body['devices']
    assert r1['ops'] == []
    assert [o['cmd'] for o in r2['ops']] == [
        f'{WIFI}/add interface=haven action=reject comment="guests deny"',
        f'{WIFI}/add interface=private action=reject '
        'comment="private deny"',
    ]
    assert fake.writes == []
    response = apply(client, SYNC, body['state'])
    assert response.get_json()['error'] == 'verdict changes'
    sync_all(client)
    assert device_comments(fake, 'r2') == ['guests deny', 'private deny']
    assert [json.loads(r)['interface'] for r in fake.acl['r2']] == [
        'haven', 'private',
    ]
    status = read(client)['status']
    assert status[G] == {
        'r1': {**status[G]['r1'], 'state': 'in_sync'},
        'r2': {**status[G]['r2'], 'state': 'in_sync'},
    }
    assert read(client)['extra'] == {'r1': [], 'r2': []}


def test_a_router_without_the_network_gets_no_rule_and_shows_no_network(nets):
    mod, client, fake = nets
    assert post(
        client, '/api/networks/member/delete',
        {'device': 'r2', 'list': 'haven'},
    ).status_code == 200
    body = preview(client, SYNC)
    assert [o['cmd'] for o in body['devices'][1]['ops']] == [
        f'{WIFI}/add interface=private action=reject comment="private deny"',
    ]
    assert read(client)['status'][G]['r2'] == {'state': 'no_network'}
    assert read(client)['status'][P]['r2']['state'] == 'missing'


def test_creating_editing_and_deleting_a_token_rule_follows_each_router(nets):
    mod, client, fake = nets
    created = post(
        client, '/api/master/rule', {
            'mac': M1, 'interface': '@1', 'action': 'accept',
            'comment': 'tv',
        },
    )
    assert created.status_code == 200, created.get_json()
    rid = created.get_json()['rule']['id']
    assert [
        i for d, i in (
            (n, json.loads(r)['interface']) for n in ('r1', 'r2')
            for r in fake.acl[n] if json.loads(r).get('comment') == 'tv'
        )
    ] == ['guests', 'haven']
    assert any(
        c.startswith(f'{CAPS}/add') and 'interface=guests' in c
        for c in writes(fake)
    )
    edited = post(
        client, '/api/master/rule/update', {'id': rid, 'comment': 'tv2'},
    )
    assert edited.status_code == 200
    assert [
        json.loads(r)['comment'] for n in ('r1', 'r2') for r in fake.acl[n]
        if json.loads(r).get('mac-address') == M1
    ] == ['tv2', 'tv2']
    moved = post(
        client, '/api/master/rule/update', {'id': rid, 'interface': '@2'},
    )
    assert moved.status_code == 200, moved.get_json()
    assert sorted(
        (n, json.loads(r)['interface']) for n in ('r1', 'r2')
        for r in fake.acl[n] if json.loads(r).get('mac-address') == M1
    ) == [('r1', 'private'), ('r2', 'private')]
    gone = post(client, '/api/master/rule/delete', {'id': rid})
    assert gone.status_code == 200
    assert not [
        r for n in ('r1', 'r2') for r in fake.acl[n] if M1 in r
    ]


def test_a_rule_edited_to_a_network_the_router_lacks_leaves_that_router(nets):
    mod, client, fake = nets
    post(
        client, '/api/networks/member/delete',
        {'device': 'r1', 'list': 'guests'},
    )
    created = post(
        client, '/api/master/rule', {
            'mac': M1, 'interface': '@2', 'action': 'accept',
            'comment': 'tv',
        },
    ).get_json()
    assert [json.loads(r)['interface'] for r in fake.acl['r1'] if M1 in r] == [
        'private',
    ]
    post(
        client, '/api/master/rule/update',
        {'id': created['rule']['id'], 'interface': '@1'},
    )
    # r1 has no network 1: its old `private` rule is removed, none is added
    assert not [r for r in fake.acl['r1'] if M1 in r]
    assert [json.loads(r)['interface'] for r in fake.acl['r2'] if M1 in r] == [
        'haven',
    ]


def test_a_token_of_a_network_that_does_not_exist_is_a_400(nets):
    mod, client, fake = nets
    r = post(
        client, '/api/master/rule', {
            'mac': M1, 'interface': '@9', 'action': 'accept', 'comment': 'x',
        },
    )
    assert (r.status_code, r.get_json()['field']) == (400, 'interface')
    assert r.get_json()['error'] == 'unknown network'
    assert fake.writes == []


def test_fix_all_and_the_inconsistency_list_use_each_routers_names(nets):
    mod, client, fake = nets
    found = read(client, '/api/master/inconsistencies')
    assert [(f['type'], f['device']) for f in found['findings']] == [
        ('missing_on_device', 'r2'), ('missing_on_device', 'r2'),
    ]
    assert 'interface' not in found['findings'][0]['description']
    assert found['findings'][0]['rule']['interface'] == 'haven'
    body = preview(client, '/api/master/fix-all')
    assert 'interface=haven ' in body['devices'][1]['ops'][0]['cmd']
    assert apply(
        client, '/api/master/fix-all', body['state'],
        accept_verdict_changes=True,
    ).status_code == 200
    assert read(client, '/api/master/inconsistencies')['findings'] == []


def fix(client, finding, option):
    return preview(
        client, '/api/master/fix', finding_id=finding['id'], option=option,
    )


def test_remove_from_master_removes_the_local_rule_on_every_router(nets):
    mod, client, fake = nets
    sync_all(client)
    fake.acl['r1'] = [r for r in fake.acl['r1'] if 'guests deny' not in r]
    post(client, SYNC, {'dry_run': True})
    found = read(client, '/api/master/inconsistencies')['findings']
    (missing,) = (f for f in found if f['rule']['id'] == G)
    assert (missing['device'], missing['type']) == ('r1', 'missing_on_device')
    body = fix(client, missing, 'remove_from_master')
    ops = {e['device']: e['ops'] for e in body['devices']}
    assert ops['r1'] == []
    (haven,) = (
        json.loads(r)['.id'] for r in fake.acl['r2'] if 'guests deny' in r
    )
    assert [o['cmd'] for o in ops['r2']] == [f'{WIFI}/remove {haven}']
    assert body['master_changes']
    response = apply(
        client, '/api/master/fix', body['state'], finding_id=missing['id'],
        option='remove_from_master', accept_verdict_changes=True,
    )
    assert response.status_code == 200, response.get_json()
    assert [r['id'] for r in read(client)['rules']] == [P]
    assert device_comments(fake, 'r2') == ['private deny']


def test_add_to_device_adds_the_rule_under_that_routers_list(nets):
    mod, client, fake = nets
    post(client, SYNC, {'dry_run': True})
    found = read(client, '/api/master/inconsistencies')['findings']
    (missing,) = (
        f for f in found if f['rule']['id'] == G and f['device'] == 'r2'
    )
    body = fix(client, missing, 'add_to_device')
    assert [o['cmd'] for o in body['devices'][0]['ops']] == [
        f'{WIFI}/add interface=haven action=reject comment="guests deny"',
    ]


def test_a_retried_key_change_removes_the_previous_rule_by_local_names(nets):
    mod, client, fake = nets
    master.save(mod.store, [{**ALLOW_G, 'interface': '@2'}])
    fake.acl['r1'] = [acl_row('*1', 'guests', M1, 'accept', 'allow guests')]
    fake.acl['r2'] = [acl_row('*A', 'haven', M1, 'accept', 'allow guests')]
    response = post(
        client, '/api/master/rule/update', {
            'id': ALLOW_G['id'], 'previous_key': {
                'mac': M1, 'interface': '@1', 'action': 'accept',
            },
        },
    )
    assert response.status_code == 200, response.get_json()
    assert [
        json.loads(r)['interface'] for n in ('r1', 'r2') for r in fake.acl[n]
    ] == ['private', 'private']


def test_adopting_the_ax3_rule_puts_the_network_in_the_master(nets):
    mod, client, fake = nets
    fake.acl['r2'] = [acl_row('*A', 'haven', M2, 'accept', 'tv')]
    post(client, SYNC, {'dry_run': True})
    (extra,) = (
        f for f in read(client, '/api/master/inconsistencies')['findings']
        if f['type'] == 'extra_on_device'
    )
    assert extra['rule']['interface'] == 'haven'
    body = fix(client, extra, 'adopt')
    assert body['finding']['rule']['interface'] == 'haven'
    response = apply(
        client, '/api/master/fix', body['state'], finding_id=extra['id'],
        option='adopt', accept_verdict_changes=True,
    )
    assert response.status_code == 200, response.get_json()
    adopted = next(r for r in read(client)['rules'] if r['mac'] == M2)
    assert adopted['interface'] == '@1'
    assert read(client)['status'][adopted['id']]['r2']['state'] == 'in_sync'


def test_the_drawer_knows_a_device_rule_by_its_local_name(nets):
    mod, client, fake = nets
    body = read(client, f'/api/master/rule/{G}/details')
    assert [
        (r['device'], r['interface'], r['in_master'])
        for r in body['device_rules']
    ] == [('r1', 'guests', True)]


def test_check_translates_the_network_per_router(nets):
    mod, client, fake = nets
    sync_all(client)
    post(
        client, '/api/networks/member/delete',
        {'device': 'r1', 'list': 'guests'},
    )
    results = post(
        client, '/api/acl/check', {'mac': M1, 'interface': '@1'},
    ).get_json()['results']
    by = {r['device']: r for r in results}
    assert by['r1'] == {
        'device': 'r1', 'error': 'network not on this router',
    }
    assert by['r2']['verdict'] == 'reject'
    assert by['r2']['rule']['interface'] == 'haven'
    assert by['master']['rule']['interface'] == '@1'
    assert post(
        client, '/api/acl/check', {'mac': M1, 'interface': '@x'},
    ).status_code == 400


def test_reorder_works_in_router_vocabulary(nets):
    mod, client, fake = nets
    master.save(mod.store, [DENY_G, ALLOW_G, DENY_P])
    fake.acl['r2'] = [
        acl_row('*A', 'haven', comment='guests deny'),
        acl_row('*B', 'haven', M1, 'accept', 'allow guests'),
    ]
    body = preview(client, '/api/master/order')
    assert [e['ops'] for e in body['devices']][1] == [
        {
            'op': 'move', 'id': '*B', 'before': '*A',
            'cmd': f'{WIFI}/move *B destination=*A',
        },
    ]


# ---- linking raw master rules to networks

RAW_G = {**master_rule('d', 'guests'), 'comment': 'raw guests'}
RAW_P = {**master_rule('e', 'private'), 'comment': 'raw private'}


@pytest.fixture
def raw(nets):
    mod, client, fake = nets
    master.save(mod.store, [RAW_G, RAW_P])
    fake.acl['r1'] = [
        acl_row('*1', 'guests', comment='raw guests'),
        acl_row('*2', 'private', comment='raw private'),
    ]
    fake.acl['r2'] = [
        acl_row('*A', 'private', comment='raw private'),
    ]
    refresh(client)
    return nets


def test_raw_rules_keep_working_and_are_offered_for_linking(raw):
    mod, client, fake = raw
    body = read(client, '/api/networks')
    assert body['links'] == [
        {'rule': 'd' * 32, 'interface': 'guests', 'network': 1},
        {'rule': 'e' * 32, 'interface': 'private', 'network': 2},
    ]
    assert read(client)['status']['d' * 32]['r1']['state'] == 'in_sync'


def test_linking_changes_the_master_and_adds_the_rule_under_the_local_name(
    raw,
):
    mod, client, fake = raw
    before = len(mod.history.list())
    body = preview(client, '/api/networks/link')
    assert body['verdict_changes'] == []
    assert body['master_changes'] == [
        'guests -> network Guests', 'private -> network Private',
    ]
    r1, r2 = body['devices']
    assert r1['ops'] == []
    assert [o['cmd'] for o in r2['ops']] == [
        f'{WIFI}/add interface=haven action=reject comment="raw guests" '
        'place-before=*A',
    ]
    assert fake.writes == []
    assert [r['interface'] for r in read(client)['rules']] == [
        'guests', 'private',
    ]
    response = apply(client, '/api/networks/link', body['state'])
    assert response.get_json()['error'] == 'verdict changes'
    response = apply(
        client, '/api/networks/link', body['state'],
        accept_verdict_changes=True,
    )
    assert response.status_code == 200, response.get_json()
    assert [r['interface'] for r in read(client)['rules']] == ['@1', '@2']
    assert len(mod.history.list()) == before + 1
    assert read(client, '/api/networks')['links'] == []
    assert preview(client, SYNC)['devices'][0]['ops'] == []


def test_link_with_equal_list_names_changes_no_router(raw):
    mod, client, fake = raw
    post(
        client, '/api/networks/member', {
            'device': 'r2', 'list': 'haven', 'network': 'ignore',
        },
    )
    master.save(mod.store, [RAW_P])
    fake.acl['r2'] = [acl_row('*A', 'private', comment='raw private')]
    refresh(client)
    body = preview(client, '/api/networks/link')
    assert [e['ops'] for e in body['devices']] == [[], []]
    assert apply(
        client, '/api/networks/link',
        body['state'],
    ).status_code == 200
    assert fake.writes == []
    assert read(client)['rules'][0]['interface'] == '@2'


def test_rollback_to_the_snapshot_before_the_link_restores_raw_strings(raw):
    mod, client, fake = raw
    master.save(mod.store, [RAW_P])
    fake.acl['r2'] = [acl_row('*A', 'private', comment='raw private')]
    refresh(client)
    body = preview(client, '/api/networks/link')
    apply(client, '/api/networks/link', body['state'])
    assert read(client)['rules'][0]['interface'] == '@2'
    snapshot = mod.history.list()[0]['id']
    url = f'/api/history/{snapshot}/rollback'
    plan = preview(client, url)
    response = apply(client, url, plan['state'], accept_verdict_changes=True)
    assert response.status_code == 200, response.get_json()
    assert read(client)['rules'][0]['interface'] == 'private'


def test_a_mapping_change_between_preview_and_apply_is_stale(nets):
    mod, client, fake = nets
    body = preview(client, SYNC)
    post(
        client, '/api/networks/member',
        {'device': 'r2', 'list': 'haven', 'network': 'ignore'},
    )
    response = apply(client, SYNC, body['state'])
    assert (response.status_code, response.get_json()['error']) == (
        409, 'stale',
    )
    assert fake.writes == []


def test_link_errors(mod):
    client = mod.app.test_client()
    assert post(
        client, '/api/networks/link',
        {'dry_run': 'x'},
    ).status_code == 400
    r = post(client, '/api/networks/link', {'dry_run': True})
    assert (r.status_code, r.get_json()['error']) == (
        409, 'master not initialised',
    )
    master.save(mod.store, [RAW_P])
    r = post(client, '/api/networks/link', {'dry_run': True})
    assert (r.status_code, r.get_json()['error']) == (409, 'nothing to link')
