"""Findings and their fixes through the shared preview/apply flow."""
import json

import pytest
from conftest import AUTH
from conftest import post
from test_api_plan import ALLOW_M1
from test_api_plan import apply
from test_api_plan import CAPS
from test_api_plan import lay_out
from test_api_plan import M1
from test_api_plan import M2
from test_api_plan import M3
from test_api_plan import master_ids
from test_api_plan import preview
from test_api_plan import REJECT_ALL
from test_api_plan import rule
from test_api_plan import SYNC
from test_api_plan import WIFI

FIX = '/api/master/fix'
FIX_ALL = '/api/master/fix-all'
INCONSISTENCIES = '/api/master/inconsistencies'
TV = ('tv', M2, '', 'accept')


@pytest.fixture
def synced(env):
    """Master imported from two identical routers [allow M1, tv M2,
    reject-all]; write log cleared."""
    client, fake = env
    lay_out(fake, [ALLOW_M1, TV, REJECT_ALL])
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.writes.clear()
    return client, fake


def found(client, refresh=True):
    """The findings; a dry run first reads the routers into the cache."""
    if refresh:
        post(client, '/api/master/sync', {'dry_run': True})
    response = client.get(INCONSISTENCIES, headers=AUTH)
    assert response.status_code == 200
    return response.get_json()


def one(client, kind, device=None):
    (f,) = (
        f for f in found(client)['findings']
        if f['type'] == kind and f['device'] == device
    )
    return f


def fix_preview(client, finding, option, **options):
    return preview(
        client, FIX, finding_id=finding['id'], option=option, **options,
    )


def fix_apply(client, finding, option, state, **options):
    return apply(
        client, FIX, state, finding_id=finding['id'], option=option,
        **options,
    )


def fix_it(client, kind, option, device=None, accept=True):
    finding = one(client, kind, device)
    state = fix_preview(client, finding, option)['state']
    return fix_apply(
        client, finding, option, state, accept_verdict_changes=accept,
    )


def history_count(client):
    return len(client.get('/api/history', headers=AUTH).get_json())


def test_no_findings_when_uninitialised_or_in_sync(env):
    client, fake = env
    nothing = {'findings': [], 'counts': {}, 'safe': 0}
    assert found(client, refresh=False) == nothing
    lay_out(fake, [ALLOW_M1])
    assert post(client, '/api/master/import', {}).status_code == 200
    assert found(client) == nothing


def test_findings_are_counted_by_type_and_skip_a_router_that_failed(synced):
    client, fake = synced
    fake.acl['r1'] = [fake.acl['r1'][0], fake.acl['r1'][2]]
    fake.acl['r2'] = [
        *fake.acl['r2'][1:], rule('*F1', M3, 'guests', comment='extra'),
    ]
    assert found(client, refresh=False)['counts'] == {}
    assert found(client)['counts'] == {
        'missing_on_device': 2, 'extra_on_device': 1,
    }
    assert found(client)['safe'] == 2
    fake.down_on_read = {'r2'}
    assert found(client)['counts'] == {'missing_on_device': 1}


def test_missing_add_previews_the_command_and_applies_it(synced):
    client, fake = synced
    fake.acl['r2'] = [fake.acl['r2'][0], fake.acl['r2'][2]]
    finding = one(client, 'missing_on_device', 'r2')
    body = fix_preview(client, finding, 'add_to_device')
    assert body['finding']['id'] == finding['id']
    assert body['master_changes'] == []
    assert [d['ops'] for d in body['devices']] == [
        [
            {
                'op': 'add', 'before': '*C', 'cmd': (
                    f'{WIFI}/add mac-address={M2} action=accept '
                    'comment="tv" place-before=*C'
                ),
                'rule': {
                    'mac': M2, 'interface': '', 'action': 'accept',
                    'comment': 'tv', 'disabled': False,
                },
            },
        ],
    ]
    assert fake.writes == []
    before = history_count(client)
    response = fix_apply(
        client, finding, 'add_to_device', body['state'],
        accept_verdict_changes=True,
    )
    assert response.status_code == 200
    assert response.get_json()['results'] == [
        {'device': 'r2', 'result': 'ok', 'verified': True},
    ]
    assert [w[0] for w in fake.writes] == ['r2']
    assert history_count(client) == before + 1
    assert found(client)['findings'] == []


def test_missing_remove_from_master_needs_the_verdict_change_accepted(synced):
    client, fake = synced
    fake.acl['r1'] = fake.acl['r1'][:2]
    finding = one(client, 'missing_on_device', 'r1')
    body = fix_preview(client, finding, 'remove_from_master')
    assert body['master_changes'] == [
        f"{finding['description']}: "
        'Remove it from the master list and the routers',
    ]
    assert [d['ops'] for d in body['devices']] == [
        [], [{'op': 'remove', 'id': '*C', 'cmd': f'{WIFI}/remove *C'}],
    ]
    assert [(c['mac'], c['interface']) for c in body['verdict_changes']] == [
        ('', 'private'),
    ]
    response = fix_apply(client, finding, 'remove_from_master', body['state'])
    assert response.status_code == 409
    assert response.get_json()['error'] == 'verdict changes'
    assert master_ids(client)[0] == ['allow', 'tv', 'reject-all']
    before = history_count(client)
    response = fix_apply(
        client, finding, 'remove_from_master', body['state'],
        accept_verdict_changes=True,
    )
    assert response.status_code == 200
    assert master_ids(client)[0] == ['allow', 'tv']
    assert fake.writes == [('r2', f'{WIFI}/remove *C')]
    assert history_count(client) == before + 1
    assert found(client)['findings'] == []


def test_extra_delete_removes_that_rule_from_that_router(synced):
    client, fake = synced
    fake.acl['r1'] = [*fake.acl['r1'], rule('*F1', M3, 'guests', comment='x')]
    assert fix_it(
        client, 'extra_on_device',
        'delete_from_device', 'r1',
    ).status_code == 200
    assert fake.writes == [('r1', f'{CAPS}/remove *F1')]
    assert found(client)['findings'] == []


def test_extra_adopt_writes_the_master_and_no_router(synced):
    client, fake = synced
    fake.acl['r1'] = [
        fake.acl['r1'][0], rule(
            '*F1', M3, 'guests', comment='x',
        ), *fake.acl['r1'][1:],
    ]
    finding = one(client, 'extra_on_device', 'r1')
    body = fix_preview(client, finding, 'adopt')
    assert body['master_changes'] == [
        f"{finding['description']}: Adopt it into the master list",
    ]
    assert fix_apply(
        client, finding, 'adopt',
        body['state'],
    ).status_code == 200
    assert fake.writes == []
    assert master_ids(client)[0] == ['allow', 'tv', 'x', 'reject-all']
    assert {f['type'] for f in found(client)['findings']} == {
        'missing_on_device', 'order_drift',
    }


def test_the_adopted_rule_id_is_the_same_in_preview_and_apply(synced):
    client, fake = synced
    fake.acl['r1'] = [*fake.acl['r1'], rule('*F1', M3, 'guests')]
    finding = one(client, 'extra_on_device', 'r1')
    state = fix_preview(client, finding, 'adopt')['state']
    assert state == fix_preview(client, finding, 'adopt')['state']


def test_differs_pushes_the_master_value_or_takes_the_router_value(synced):
    client, fake = synced
    fake.acl['r1'][1] = rule('*2', M2, '', comment='old')
    fake.acl['r2'][1] = rule('*B', M2, '', comment='other')
    assert fix_it(
        client, 'differs', 'device_to_master',
        'r1',
    ).status_code == 200
    assert fake.writes == [('r1', f'{CAPS}/set *2 comment="tv"')]
    assert fix_it(
        client, 'differs', 'master_to_device',
        'r2',
    ).status_code == 200
    assert master_ids(client)[0] == ['allow', 'other', 'reject-all']
    assert [f['device'] for f in found(client)['findings']] == ['r1']


def test_action_differs_sets_the_router_or_replaces_the_master_action(synced):
    client, fake = synced
    fake.acl['r1'][1] = rule('*2', M2, '', 'reject', 'tv')
    finding = one(client, 'action_differs', 'r1')
    assert finding['default'] is None
    assert fix_it(
        client, 'action_differs',
        'device_to_master', 'r1',
    ).status_code == 200
    assert fake.writes == [('r1', f'{CAPS}/set *2 action=accept')]
    fake.acl['r2'][1] = rule('*B', M2, '', 'reject', 'tv')
    assert fix_it(
        client, 'action_differs',
        'master_to_device', 'r2',
    ).status_code == 200
    rules = client.get('/api/master', headers=AUTH).get_json()['rules']
    assert [m['action'] for m in rules] == ['accept', 'reject', 'reject']


def test_duplicate_removes_all_but_the_first(synced):
    client, fake = synced
    fake.acl['r1'].insert(2, rule('*F2', M2, '', comment='tv'))
    assert fix_it(
        client, 'duplicate_on_device',
        'remove_duplicates', 'r1',
    ).status_code == 200
    assert fake.writes == [('r1', f'{CAPS}/remove *F2')]


def test_order_drift_moves_only(synced):
    client, fake = synced
    fake.acl['r1'][0], fake.acl['r1'][1] = fake.acl['r1'][1], fake.acl['r1'][0]
    finding = one(client, 'order_drift', 'r1')
    body = fix_preview(client, finding, 'reorder_device')
    assert [op['op'] for op in body['devices'][0]['ops']] == ['move']
    assert fix_apply(
        client, finding, 'reorder_device',
        body['state'],
    ).status_code == 200
    assert found(client)['findings'] == []


def master_with(client, fake, rows):
    """Replace the master by importing `rows` ((comment, mac, iface, action))
    from the routers; the routers keep `rows` too."""
    lay_out(fake, rows)
    assert post(
        client, '/api/master/import', {'replace': True},
    ).status_code == 200
    fake.writes.clear()


def test_shadowed_is_removed_from_the_master_and_the_routers(env):
    client, fake = env
    lay_out(
        fake, [
            ('any', M1, '', 'reject'),
            ('never', M1, 'private', 'accept'),
        ],
    )
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.writes.clear()
    finding = one(client, 'shadowed')
    assert finding['device'] is None
    body = fix_preview(client, finding, 'remove')
    assert body['verdict_changes'] == []
    assert [len(d['ops']) for d in body['devices']] == [1, 1]
    assert fix_apply(
        client, finding, 'remove',
        body['state'],
    ).status_code == 200
    assert master_ids(client)[0] == ['any']
    assert sorted(fake.writes) == [
        ('r1', f'{CAPS}/remove *2'), ('r2', f'{WIFI}/remove *B'),
    ]
    assert found(client)['findings'] == []


def test_redundant_can_be_disabled_everywhere(env):
    client, fake = env
    lay_out(
        fake, [
            ('one', M1, 'private', 'accept'),
            ('all', '', 'private', 'accept'),
        ],
    )
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.writes.clear()
    finding = one(client, 'redundant')
    assert fix_it(client, 'redundant', 'disable').status_code == 200
    assert sorted(fake.writes) == [
        ('r1', f'{CAPS}/set *1 disabled=yes'),
        ('r2', f'{WIFI}/set *A disabled=yes'),
    ]
    assert [
        m['disabled'] for m in client.get(
            '/api/master', headers=AUTH,
        ).get_json()['rules']
    ] == [True, False]
    assert finding['rule']['comment'] == 'one'


def test_contradiction_keep_the_earlier_rule_changes_no_verdict(env):
    client, fake = env
    lay_out(
        fake, [
            ('yes', M1, 'private', 'accept'),
            ('no', M1, 'private', 'reject'),
        ],
    )
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.writes.clear()
    finding = one(client, 'contradiction')
    first, second = (o['id'] for o in finding['options'])
    body = fix_preview(client, finding, second)
    assert [c['mac'] for c in body['verdict_changes']] == [M1]
    assert fix_apply(client, finding, second, body['state']).status_code == 409
    assert fix_apply(
        client, finding, second, body['state'], accept_verdict_changes=True,
    ).status_code == 200
    assert master_ids(client)[0] == ['no']


def test_a_finding_that_is_gone_is_409_and_nothing_is_written(synced):
    client, fake = synced
    fake.acl['r1'].pop(1)
    finding = one(client, 'missing_on_device', 'r1')
    fake.acl['r1'].insert(1, rule('*2', M2, '', comment='tv'))
    response = post(
        client, FIX,
        {
            'dry_run': True,
            'finding_id': finding['id'], 'option': 'add_to_device',
        },
    )
    assert response.status_code == 409
    assert response.get_json()['error'] == 'stale finding'
    assert fake.writes == []


def test_an_unknown_option_is_404(synced):
    client, fake = synced
    fake.acl['r1'].pop(1)
    finding = one(client, 'missing_on_device', 'r1')
    response = post(
        client, FIX,
        {'dry_run': True, 'finding_id': finding['id'], 'option': 'adopt'},
    )
    assert response.status_code == 404
    assert response.get_json()['error'] == 'option not found'


@pytest.mark.parametrize(
    'body, field', [
        ({'dry_run': True}, 'finding_id'),
        ({'dry_run': True, 'finding_id': 5, 'option': 'x'}, 'finding_id'),
        ({'dry_run': True, 'finding_id': 'x'}, 'option'),
        ({'dry_run': True, 'finding_id': 'x', 'option': 5}, 'option'),
        ({'finding_id': 'x', 'option': 'y'}, 'confirm'),
    ],
)
def test_bad_fix_bodies_are_400(synced, body, field):
    client, fake = synced
    response = post(client, FIX, body)
    assert response.status_code == 400
    assert response.get_json()['field'] == field


@pytest.mark.parametrize('url', [FIX, FIX_ALL])
def test_fixes_need_an_initialised_master(env, url):
    client, fake = env
    response = post(
        client, url, {'dry_run': True, 'finding_id': 'x', 'option': 'y'},
    )
    assert response.status_code == 409
    assert response.get_json()['error'] == 'master not initialised'


def test_the_state_binds_the_chosen_option(synced):
    client, fake = synced
    fake.acl['r1'][1] = rule('*2', M2, '', comment='old')
    finding = one(client, 'differs', 'r1')
    state = fix_preview(client, finding, 'master_to_device')['state']
    response = fix_apply(client, finding, 'device_to_master', state)
    assert response.status_code == 409
    assert response.get_json()['error'] == 'stale'
    assert fake.writes == []


def test_a_change_on_the_fixed_router_after_the_preview_makes_it_stale(synced):
    client, fake = synced
    fake.acl['r1'].pop(1)
    finding = one(client, 'missing_on_device', 'r1')
    state = fix_preview(client, finding, 'add_to_device')['state']
    fake.acl['r1'].append(rule('*F3', M3, 'guests'))
    response = fix_apply(client, finding, 'add_to_device', state)
    assert response.status_code == 409
    assert fake.writes == []


def test_a_change_on_an_unrelated_router_keeps_the_preview_valid(synced):
    client, fake = synced
    fake.acl['r1'].pop(1)
    finding = one(client, 'missing_on_device', 'r1')
    state = fix_preview(client, finding, 'add_to_device')['state']
    fake.acl['r2'].append(rule('*F3', M3, 'guests'))
    response = fix_apply(
        client, finding, 'add_to_device', state, accept_verdict_changes=True,
    )
    assert response.status_code == 200
    assert [w[0] for w in fake.writes] == ['r1']


def test_a_failed_write_is_502_and_the_other_router_converges(synced):
    client, fake = synced
    fake.acl['r1'].pop(1)
    fake.acl['r2'].pop(1)
    fake.fail_write_on = {'r1'}
    response = post(
        client, FIX_ALL, {'dry_run': True},
    )
    state = response.get_json()['state']
    response = apply(client, FIX_ALL, state, accept_verdict_changes=True)
    assert response.status_code == 502
    results = response.get_json()['results']
    assert results[0] == {'device': 'r1', 'error': 'router error'}
    assert results[1]['verified'] is True


def test_fix_all_does_the_safe_fixes_and_leaves_the_rest(synced):
    client, fake = synced
    fake.acl['r1'] = [
        rule('*1', M2, '', comment='tv'),
        rule('*2', M1, 'private', comment='phone'),
        rule('*3', M3, 'guests', comment='extra'),
        rule('*4', '', 'private', 'reject', 'reject-all'),
    ]
    fake.acl['r2'] = [
        rule('*A', M1, 'private', comment='allow'),
        rule('*B', M2, '', 'reject', 'tv'),
        rule('*C', '', 'private', 'reject', 'reject-all'),
        rule('*D', '', 'private', 'reject', 'reject-all'),
    ]
    body = preview(client, FIX_ALL)
    assert body['master_changes'] == []
    kinds = [[o['op'] for o in d['ops']] for d in body['devices']]
    assert kinds == [
        ['set', 'move', 'move'], ['remove'],
    ]
    assert body['devices'][0]['verdict_changes'] == []
    assert apply(client, FIX_ALL, body['state']).status_code == 200
    assert {(f['type'], f['device']) for f in found(client)['findings']} == {
        ('extra_on_device', 'r1'), ('action_differs', 'r2'),
    }
    assert [json.loads(r)['.id'] for r in fake.acl['r1']] == [
        '*2', '*3', '*1', '*4',
    ]
    fake.writes.clear()
    again = preview(client, FIX_ALL)
    assert apply(client, FIX_ALL, again['state']).status_code == 200
    assert fake.writes == []


def test_fix_all_snapshots_before_the_first_router_write(synced):
    client, fake = synced
    fake.acl['r2'].pop(0)
    before = history_count(client)
    state = preview(client, FIX_ALL)['state']
    assert history_count(client) == before
    assert apply(
        client, FIX_ALL, state, accept_verdict_changes=True,
    ).status_code == 200
    latest = client.get('/api/history', headers=AUTH).get_json()[0]
    assert latest['trigger']['summary'] == 'apply all safe fixes'
    assert latest['counts'] == {'r1': 3, 'r2': 2}


def test_alternating_key_change_failures_leave_extras_that_deleting_fixes(
    env,
):
    client, fake = env
    lay_out(fake, [('tv', M2, 'private', 'accept'), REJECT_ALL])
    assert post(client, '/api/master/import', {}).status_code == 200
    master = client.get('/api/master', headers=AUTH).get_json()
    rule_id = master['rules'][0]['id']

    def edit(interface, failing):
        fake.fail_write_on = {failing}
        response = post(
            client, '/api/master/rule/update',
            {'id': rule_id, 'interface': interface},
        )
        assert response.status_code == 502
    edit('guests', 'r1')
    edit('iot', 'r2')
    fake.fail_write_on = set()
    body = found(client)
    stale = sorted(
        (f['device'], f['rule']['interface']) for f in body['findings']
        if f['type'] == 'extra_on_device'
    )
    assert stale == [('r1', 'private'), ('r2', 'guests')]
    check = {'mac': M2, 'interface': 'private'}
    verdicts = post(client, '/api/acl/check', check).get_json()['results']
    assert len({r['verdict'] for r in verdicts}) > 1
    for _ in range(len(stale)):
        extra = next(
            f for f in found(client)['findings']
            if f['type'] == 'extra_on_device'
        )
        assert fix_it(
            client, 'extra_on_device',
            'delete_from_device', extra['device'],
        ).status_code == 200
    state = preview(client, FIX_ALL)['state']
    assert apply(client, FIX_ALL, state).status_code == 200
    assert found(client)['findings'] == []
    for interface in ('private', 'guests', 'iot'):
        verdicts = post(
            client, '/api/acl/check', {'mac': M2, 'interface': interface},
        ).get_json()['results']
        assert len({r['verdict'] for r in verdicts}) == 1


def drop(fake, verb):
    """The router silently ignores every `verb` command."""
    real = fake.apply
    fake.apply = lambda name, cmd: (
        [] if cmd.split(' ')[0].endswith(f'/{verb}') else real(name, cmd)
    )


def test_sync_is_not_verified_when_the_router_ignores_a_move_of_an_extra(env):
    client, fake = env
    p, q = ('p', M2, 'private', 'accept'), ('q', M1, 'guests', 'reject')
    r, s = ('r', M3, '', 'accept'), ('s', '', 'private', 'reject')
    lay_out(fake, [p, q, r, s])
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.acl['r1'] = [
        rule('*1', M2, 'private', comment='p'),
        rule('*2', M1, 'guests', 'reject', 'q'),
        rule('*3', '', 'private', 'reject', 's'),
        rule('*4', M1, 'guests', 'reject', 'q'),
        rule('*5', '', 'guests', 'reject', 'x'),
    ]
    body = preview(client, SYNC)
    assert [o['op'] for o in body['devices'][0]['ops']] == [
        'remove', 'move', 'add',
    ]
    drop(fake, 'move')
    response = apply(client, SYNC, body['state'], accept_verdict_changes=True)
    assert response.status_code == 502
    assert [r['verified'] for r in response.get_json()['results']] == [
        False, True,
    ]


@pytest.mark.parametrize('verb', ['move', 'set', 'add', 'remove'])
def test_fix_all_is_not_verified_when_the_router_ignores_a_command(
    synced, verb,
):
    client, fake = synced
    fake.acl['r1'] = [
        rule('*1', M2, '', 'accept', 'other'),
        rule('*2', M1, 'private', comment='allow'),
        rule('*3', '', 'private', 'reject', 'reject-all'),
        rule('*4', '', 'private', 'reject', 'reject-all'),
        rule('*5', M3, 'guests', comment='z'),
    ]
    fake.acl['r2'].pop(1)
    ops = {
        o['op'] for d in preview(client, FIX_ALL)['devices'] for o in d['ops']
    }
    assert ops == {'move', 'set', 'add', 'remove'}
    state = preview(client, FIX_ALL)['state']
    drop(fake, verb)
    response = apply(client, FIX_ALL, state, accept_verdict_changes=True)
    assert response.status_code == 502
    assert False in [r['verified'] for r in response.get_json()['results']]


def test_a_fix_is_not_verified_when_the_router_ignores_a_disabled_change(
    synced,
):
    client, fake = synced
    fake.acl['r1'][1] = json.dumps(
        {**json.loads(fake.acl['r1'][1]), 'disabled': 'true'},
    )
    finding = one(client, 'differs', 'r1')
    assert finding['detail']['fields'] == {
        'disabled': {'master': False, 'device': True},
    }
    state = fix_preview(client, finding, 'device_to_master')['state']
    drop(fake, 'set')
    response = fix_apply(
        client, finding, 'device_to_master', state,
        accept_verdict_changes=True,
    )
    assert response.status_code == 502
    assert [r['verified'] for r in response.get_json()['results']] == [False]


def test_fix_is_not_verified_when_the_router_ignores_the_command(synced):
    client, fake = synced
    fake.acl['r1'].pop(1)
    finding = one(client, 'missing_on_device', 'r1')
    state = fix_preview(client, finding, 'add_to_device')['state']
    drop(fake, 'add')
    response = fix_apply(
        client, finding, 'add_to_device', state, accept_verdict_changes=True,
    )
    assert response.status_code == 502
    assert response.get_json()['results'] == [
        {'device': 'r1', 'result': 'ok', 'verified': False},
    ]


def test_a_fix_for_one_router_ignores_an_unrelated_router_that_is_down(synced):
    client, fake = synced
    fake.acl['r1'].pop(1)
    finding = one(client, 'missing_on_device', 'r1')
    fake.down_on_read = {'r2'}
    state = fix_preview(client, finding, 'add_to_device')['state']
    response = fix_apply(
        client, finding, 'add_to_device', state, accept_verdict_changes=True,
    )
    assert response.status_code == 200
    assert response.get_json()['results'] == [
        {'device': 'r1', 'result': 'ok', 'verified': True},
    ]


def test_fix_all_with_missing_differs_and_duplicate_stops_a_failing_router(
    synced,
):
    client, fake = synced
    fake.acl['r1'] = [
        rule('*1', M1, 'private', comment='changed'),
        rule('*3', '', 'private', 'reject', 'reject-all'),
        rule('*4', '', 'private', 'reject', 'reject-all'),
    ]
    fake.acl['r2'].pop(1)
    body = preview(client, FIX_ALL)
    assert [[o['op'] for o in d['ops']] for d in body['devices']] == [
        ['remove', 'set', 'add'], ['add'],
    ]
    fake.fail_write_after = {'r1': 1}
    response = apply(
        client, FIX_ALL, body['state'], accept_verdict_changes=True,
    )
    assert response.status_code == 502
    assert response.get_json()['results'] == [
        {'device': 'r1', 'error': 'router error'},
        {'device': 'r2', 'result': 'ok', 'verified': True},
    ]
    assert [(n, c.split(' ')[0]) for n, c in fake.writes] == [
        ('r1', f'{CAPS}/remove'), ('r1', f'{CAPS}/set'), ('r2', f'{WIFI}/add'),
    ]
    assert [json.loads(r)['comment'] for r in fake.acl['r1']] == [
        'changed', 'reject-all',
    ]


def test_a_fix_state_does_not_carry_over_to_an_explicit_device_list(synced):
    client, fake = synced
    fake.acl['r1'].pop(1)
    finding = one(client, 'missing_on_device', 'r1')
    state = fix_preview(client, finding, 'add_to_device')['state']
    response = fix_apply(
        client, finding, 'add_to_device', state, devices=['r1', 'r2'],
        accept_verdict_changes=True,
    )
    assert response.status_code == 409
    assert fake.writes == []
