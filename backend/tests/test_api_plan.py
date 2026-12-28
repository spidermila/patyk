"""Reorder and sync: preview, then apply with confirm."""
import json
import pathlib
import sqlite3

import pytest
from conftest import AUTH
from conftest import post
from conftest import row

M1, M2, M3 = ('02:00:00:00:00:01', '02:00:00:00:00:02', '02:00:00:00:00:03')
ORDER = '/api/master/order'
SYNC = '/api/master/sync'
CAPS = '/caps-man/access-list'
WIFI = '/interface/wifi/access-list'


def rule(rule_id, mac='', interface='', action='accept', comment=''):
    fields = {'.id': rule_id, 'action': action, 'comment': comment}
    if mac:
        fields['mac-address'] = mac
    if interface:
        fields['interface'] = interface
    return row(**fields)


REJECT_ALL = ('reject-all', '', 'private', 'reject')
ALLOW_M1 = ('allow', M1, 'private', 'accept')


def lay_out(fake, rules, other=None):
    """Both routers get `rules` ((name, mac, iface, action) tuples), ids
    *1.. on r1 and *A.. on r2; `other` overrides r2's rows."""
    fake.acl = {
        'r1': [
            rule(f'*{i}', *r[1:], comment=r[0])
            for i, r in enumerate(rules, 1)
        ],
        'r2': other if other is not None else [
            rule(f'*{chr(64 + i)}', *r[1:], comment=r[0])
            for i, r in enumerate(rules, 1)
        ],
    }


@pytest.fixture
def wrong_order(env):
    """Master imported as [reject-all, allow M1]: allowing M1 never fires."""
    client, fake = env
    lay_out(fake, [REJECT_ALL, ALLOW_M1])
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.writes.clear()
    return client, fake


def master_ids(client):
    body = client.get('/api/master', headers=AUTH).get_json()
    return [r['comment'] for r in body['rules']], body


def device_comments(fake, name):
    return [json.loads(r)['comment'] for r in fake.acl[name]]


def preview(client, url, **options):
    response = post(client, url, {'dry_run': True, **options})
    assert response.status_code == 200
    return response.get_json()


def apply(client, url, state, **options):
    return post(client, url, {'confirm': True, 'state': state, **options})


def test_reorder_preview_lists_moves_commands_and_verdict_changes(wrong_order):
    client, fake = wrong_order
    body = preview(client, ORDER)
    ids = master_ids(client)[1]['rules']
    assert body['proposed'] == [ids[1]['id'], ids[0]['id']]
    assert body['moves'] == [
        {'op': 'move', 'id': ids[1]['id'], 'before': ids[0]['id']},
    ]
    assert body['master_changes'] == ['master order changes']
    (change,) = body['verdict_changes']
    assert (change['mac'], change['interface']) == (M1, 'private')
    assert change['old'] == {
        'verdict': 'reject',
        'rule': {
            'id': ids[0]['id'], 'mac': '', 'interface': 'private',
            'action': 'reject', 'comment': 'reject-all',
        },
    }
    assert change['new']['verdict'] == 'accept'
    r1, r2 = body['devices']
    assert r1['ops'] == [
        {
            'op': 'move', 'id': '*2', 'before': '*1',
            'cmd': f'{CAPS}/move *2 destination=*1',
        },
    ]
    assert r2['ops'][0]['cmd'] == f'{WIFI}/move *B destination=*A'
    assert r1['verdict_changes'][0]['mac'] == M1
    assert fake.writes == []
    assert master_ids(client)[0] == ['reject-all', 'allow']


def test_reorder_apply_needs_the_accepted_verdict_changes(wrong_order):
    client, fake = wrong_order
    state = preview(client, ORDER)['state']
    response = apply(client, ORDER, state)
    assert response.status_code == 409
    assert response.get_json()['error'] == 'verdict changes'
    assert response.get_json()['preview']['verdict_changes']
    response = apply(client, ORDER, state, accept_verdict_changes='yes')
    assert response.status_code == 400
    assert fake.writes == []
    assert master_ids(client)[0] == ['reject-all', 'allow']


def test_reorder_apply_with_a_device_only_verdict_change_is_also_blocked(env):
    client, fake = env
    lay_out(
        fake, [ALLOW_M1, REJECT_ALL], other=[
            rule('*A', '', 'private', 'reject', 'reject-all'),
            rule('*B', M1, 'private', 'accept', 'allow'),
        ],
    )
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.writes.clear()
    body = preview(client, ORDER)
    assert body['verdict_changes'] == []
    assert body['devices'][0]['verdict_changes'] == []
    (change,) = body['devices'][1]['verdict_changes']
    assert change['new']['verdict'] == 'accept'
    response = apply(client, ORDER, body['state'])
    assert response.status_code == 409
    assert fake.writes == []


def test_reorder_apply_stores_master_reorders_devices_and_snapshots_once(
    wrong_order,
):
    client, fake = wrong_order
    before = len(client.get('/api/history', headers=AUTH).get_json())
    state = preview(client, ORDER)['state']
    response = apply(client, ORDER, state, accept_verdict_changes=True)
    assert response.status_code == 200
    assert response.get_json() == {
        'success': True, 'results': [
            {'device': 'r1', 'result': 'ok', 'verified': True},
            {'device': 'r2', 'result': 'ok', 'verified': True},
        ],
    }
    assert fake.writes == [
        ('r1', f'{CAPS}/move *2 destination=*1'),
        ('r2', f'{WIFI}/move *B destination=*A'),
    ]
    assert master_ids(client)[0] == ['allow', 'reject-all']
    assert device_comments(fake, 'r1') == ['allow', 'reject-all']
    assert device_comments(fake, 'r2') == ['allow', 'reject-all']
    history = client.get('/api/history', headers=AUTH).get_json()
    assert len(history) == before + 1
    assert history[0]['trigger']['summary'] == 'reorder master'
    assert not master_ids(client)[1]['order_drift']['r1']


def test_reorder_again_issues_no_commands_and_no_snapshot(wrong_order):
    client, fake = wrong_order
    state = preview(client, ORDER)['state']
    apply(client, ORDER, state, accept_verdict_changes=True)
    fake.writes.clear()
    count = len(client.get('/api/history', headers=AUTH).get_json())
    body = preview(client, ORDER)
    assert body['moves'] == []
    assert body['master_changes'] == []
    assert body['verdict_changes'] == []
    assert [d['ops'] for d in body['devices']] == [[], []]
    response = apply(client, ORDER, body['state'])
    assert response.status_code == 200
    assert [r['result'] for r in response.get_json()['results']] == [
        'unchanged', 'unchanged',
    ]
    assert fake.writes == []
    assert len(client.get('/api/history', headers=AUTH).get_json()) == count


def test_apply_rejects_a_state_that_changed_since_the_preview(wrong_order):
    client, fake = wrong_order
    state = preview(client, ORDER)['state']
    fake.acl['r1'].append(rule('*9', M2, 'guests', comment='new'))
    response = apply(client, ORDER, state, accept_verdict_changes=True)
    assert response.status_code == 409
    body = response.get_json()
    assert body['error'] == 'stale'
    assert body['preview']['state'] != state
    assert fake.writes == []
    assert master_ids(client)[0] == ['reject-all', 'allow']


def test_reorder_keeps_extras_behind_their_predecessor(env):
    client, fake = env
    lay_out(fake, [REJECT_ALL, ALLOW_M1])
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.acl['r1'] = [
        rule('*1', '', 'private', 'reject', 'reject-all'),
        rule('*7', M3, 'guests', comment='extra'),
        rule('*2', M1, 'private', comment='allow'),
    ]
    body = preview(client, ORDER)
    state = body['state']
    assert apply(
        client, ORDER, state, accept_verdict_changes=True,
    ).status_code == 200
    assert device_comments(fake, 'r1') == ['allow', 'reject-all', 'extra']


def test_reorder_removes_extras_only_when_asked(env):
    client, fake = env
    lay_out(fake, [ALLOW_M1, REJECT_ALL])
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.acl['r1'].insert(1, rule('*7', M3, 'guests', comment='extra'))
    fake.acl['r1'].append(rule('*8', M2, '', comment='dup-less'))
    body = preview(client, ORDER)
    assert body['devices'][0]['ops'] == []
    body = preview(client, ORDER, remove_extras=True)
    assert [op['cmd'] for op in body['devices'][0]['ops']] == [
        f'{CAPS}/remove *7', f'{CAPS}/remove *8',
    ]
    fake.writes.clear()
    response = apply(client, ORDER, body['state'], remove_extras=True)
    assert response.status_code == 200
    assert device_comments(fake, 'r1') == ['allow', 'reject-all']


def test_reorder_ignores_missing_and_differing_rules(wrong_order):
    client, fake = wrong_order
    fake.acl['r2'] = [
        rule('*A', '', 'private', 'reject', 'other comment'),
    ]
    body = preview(client, ORDER)
    assert body['devices'][1]['ops'] == []
    assert body['devices'][1]['verdict_changes'] == []
    response = apply(
        client, ORDER, body['state'], accept_verdict_changes=True,
    )
    assert response.status_code == 200
    assert response.get_json()['results'][1]['verified'] is True
    assert device_comments(fake, 'r2') == ['other comment']


def test_reorder_verifies_only_the_moves_when_the_device_also_differs(
    wrong_order,
):
    client, fake = wrong_order
    fake.acl['r2'] = [
        rule('*A', '', 'private', 'reject', 'reject-all'),
        rule('*B', M1, 'private', comment='other comment'),
    ]
    body = preview(client, ORDER)
    assert [op['op'] for op in body['devices'][1]['ops']] == ['move']
    response = apply(
        client, ORDER, body['state'], accept_verdict_changes=True,
    )
    assert response.status_code == 200
    assert response.get_json()['results'][1] == {
        'device': 'r2', 'result': 'ok', 'verified': True,
    }
    assert device_comments(fake, 'r2') == ['other comment', 'reject-all']


def test_selecting_one_device_leaves_the_other_with_order_drift(wrong_order):
    client, fake = wrong_order
    body = preview(client, ORDER, devices=['r1'])
    assert [d['device'] for d in body['devices']] == ['r1']
    response = apply(
        client, ORDER, body['state'], devices=['r1'],
        accept_verdict_changes=True,
    )
    assert response.status_code == 200
    assert [r['device'] for r in response.get_json()['results']] == ['r1']
    drift = master_ids(client)[1]['order_drift']
    assert drift == {'r1': False, 'r2': True}


def test_unreachable_device_is_reported_and_the_others_are_reordered(
    wrong_order,
):
    client, fake = wrong_order
    fake.down_on_read = {'r2'}
    body = preview(client, ORDER)
    assert body['devices'][1] == {'device': 'r2', 'error': 'router error'}
    response = apply(
        client, ORDER, body['state'], accept_verdict_changes=True,
    )
    assert response.status_code == 502
    assert response.get_json()['results'] == [
        {'device': 'r1', 'result': 'ok', 'verified': True},
        {'device': 'r2', 'error': 'router error'},
    ]
    assert master_ids(client)[0] == ['allow', 'reject-all']
    assert device_comments(fake, 'r1') == ['allow', 'reject-all']


def test_failed_write_stops_that_device_and_leaves_order_drift(wrong_order):
    client, fake = wrong_order
    state = preview(client, ORDER)['state']
    fake.fail_write_on = {'r2'}
    response = apply(client, ORDER, state, accept_verdict_changes=True)
    assert response.status_code == 502
    results = response.get_json()['results']
    assert results[0]['verified'] is True
    assert results[1] == {'device': 'r2', 'error': 'router error'}
    drift = master_ids(client)[1]['order_drift']
    assert drift == {'r1': False, 'r2': True}


def test_a_device_failing_on_a_later_write_is_refetched(env):
    client, fake = env
    lay_out(fake, [REJECT_ALL, ALLOW_M1, ('allow2', M2, 'private', 'accept')])
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.writes.clear()
    state = preview(client, ORDER)['state']
    fake.fail_write_after = {'r2': 1}
    response = apply(client, ORDER, state, accept_verdict_changes=True)
    assert response.status_code == 502
    assert [w[0] for w in fake.writes].count('r2') == 2
    assert device_comments(fake, 'r2') == ['allow2', 'reject-all', 'allow']
    drift = master_ids(client)[1]['order_drift']
    assert drift == {'r1': False, 'r2': True}
    cached = client.get('/api/acl', headers=AUTH).get_json()
    assert [r['id'] for r in cached[3:]] == [
        json.loads(r)['.id'] for r in fake.acl['r2']
    ]


def test_a_down_router_is_read_once_per_reorder_apply(wrong_order):
    client, fake = wrong_order
    fake.down_on_read = {'r2'}
    state = preview(client, ORDER)['state']
    fake.read_attempts.clear()
    apply(client, ORDER, state, accept_verdict_changes=True)
    assert fake.read_attempts.count('r2') == 1


def test_apply_is_not_verified_when_the_refetch_fails(wrong_order):
    client, fake = wrong_order
    state = preview(client, ORDER)['state']
    fake.down_on_read_after_write = True
    response = apply(client, ORDER, state, accept_verdict_changes=True)
    assert response.status_code == 502
    assert [r['verified'] for r in response.get_json()['results']] == [
        False, False,
    ]


def test_apply_is_not_verified_when_the_router_ignores_a_move(wrong_order):
    client, fake = wrong_order
    state = preview(client, ORDER)['state']
    real = fake.apply
    fake.apply = lambda name, cmd: [] if '/move ' in cmd else real(name, cmd)
    response = apply(client, ORDER, state, accept_verdict_changes=True)
    assert response.status_code == 502
    assert response.get_json()['results'][0]['verified'] is False


@pytest.mark.parametrize(
    ('options', 'field'), [
        ({'dry_run': 'yes'}, 'dry_run'),
        ({'remove_extras': 1}, 'remove_extras'),
        ({'accept_verdict_changes': None}, 'accept_verdict_changes'),
        ({'dry_run': True, 'devices': 'r1'}, 'devices'),
        ({'dry_run': True, 'devices': ['r9']}, 'devices'),
        ({'dry_run': True, 'devices': ['r1', 'r9']}, 'devices'),
        ({'dry_run': True, 'devices': [{}]}, 'devices'),
        ({'dry_run': True, 'devices': []}, 'devices'),
        ({}, 'confirm'),
        ({'confirm': False, 'state': 'x'}, 'confirm'),
        ({'confirm': True}, 'state'),
        ({'confirm': True, 'state': 5}, 'state'),
    ],
)
@pytest.mark.parametrize('url', [ORDER, SYNC, '/api/master/fix-all'])
def test_bad_options_are_400_and_write_nothing(
    wrong_order, url, options, field,
):
    client, fake = wrong_order
    response = post(client, url, options)
    assert response.status_code == 400
    assert response.get_json()['field'] == field
    assert fake.writes == []


@pytest.mark.parametrize('url', [ORDER, SYNC])
def test_uninitialised_master_is_409(env, url):
    client, fake = env
    response = post(client, url, {'dry_run': True})
    assert response.status_code == 409
    assert response.get_json()['error'] == 'master not initialised'


def test_sync_preview_shows_every_fix_with_extras_kept(env):
    client, fake = env
    lay_out(fake, [ALLOW_M1, ('m2', M2, '', 'accept'), REJECT_ALL])
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.acl['r1'] = [
        rule('*1', M2, '', comment='stale comment'),
        rule('*2', '', 'private', 'reject', 'reject-all'),
        rule('*3', M3, 'guests', comment='extra'),
        rule('*4', M2, '', comment='dup'),
    ]
    fake.acl['r2'] = []
    body = preview(client, SYNC)
    assert body['master_changes'] == []
    r1, r2 = body['devices']
    assert [op['cmd'] for op in r1['ops']] == [
        f'{CAPS}/remove *4',
        f'{CAPS}/set *1 comment="m2"',
        f'{CAPS}/add mac-address={M1} interface=private action=accept '
        f'comment="allow" place-before=*1',
    ]
    assert [op['op'] for op in r2['ops']] == ['add'] * 3
    assert r2['ops'][2]['before'] is None
    assert fake.writes == []


def test_sync_to_an_empty_router_reports_the_verdicts_it_flips(env):
    client, fake = env
    lay_out(fake, [ALLOW_M1, REJECT_ALL])
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.acl['r2'] = []
    r2 = preview(client, SYNC)['devices'][1]
    assert [(c['mac'], c['interface']) for c in r2['verdict_changes']] == [
        ('', 'private'),
    ]


def test_apply_with_other_options_than_previewed_is_stale(env):
    client, fake = env
    lay_out(fake, [ALLOW_M1])
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.acl['r1'].append(rule('*7', M3, 'guests', comment='extra'))
    state = preview(client, SYNC)['state']
    fake.writes.clear()
    response = apply(client, SYNC, state, remove_extras=True)
    assert response.status_code == 409
    assert response.get_json()['error'] == 'stale'
    assert fake.writes == []
    assert device_comments(fake, 'r1') == ['allow', 'extra']
    response = apply(client, SYNC, state, devices=['r2'])
    assert response.status_code == 409
    assert fake.writes == []


def test_a_state_from_one_flow_is_stale_for_the_other(wrong_order):
    client, fake = wrong_order
    state = preview(client, SYNC)['state']
    response = apply(client, ORDER, state, accept_verdict_changes=True)
    assert response.status_code == 409
    assert response.get_json()['error'] == 'stale'
    assert fake.writes == []
    assert master_ids(client)[0] == ['reject-all', 'allow']


def test_sync_apply_fixes_the_devices_verifies_and_is_idempotent(env):
    client, fake = env
    lay_out(fake, [ALLOW_M1, ('m2', M2, '', 'accept'), REJECT_ALL])
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.acl['r1'] = [
        rule('*2', '', 'private', 'reject', 'reject-all'),
        rule('*1', M2, '', comment='stale comment'),
        rule('*3', M3, 'guests', comment='extra'),
        rule('*4', M2, '', comment='dup'),
    ]
    body = preview(client, SYNC)
    response = apply(client, SYNC, body['state'], accept_verdict_changes=True)
    assert response.status_code == 200
    assert [r['verified'] for r in response.get_json()['results']] == [
        True, True,
    ]
    assert device_comments(fake, 'r1') == [
        'allow', 'm2', 'extra', 'reject-all',
    ]
    body = preview(client, SYNC)
    assert [d['ops'] for d in body['devices']] == [[], []]
    fake.writes.clear()
    assert apply(client, SYNC, body['state']).status_code == 200
    assert fake.writes == []


def test_sync_removes_extras_when_asked(env):
    client, fake = env
    lay_out(fake, [ALLOW_M1])
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.acl['r1'].append(rule('*7', M3, 'guests', comment='extra'))
    assert preview(client, SYNC)['devices'][0]['ops'] == []
    body = preview(client, SYNC, remove_extras=True)
    assert apply(
        client, SYNC, body['state'], remove_extras=True,
    ).status_code == 200
    assert device_comments(fake, 'r1') == ['allow']


def test_sync_verdict_changes_need_acceptance(env):
    client, fake = env
    lay_out(fake, [ALLOW_M1, REJECT_ALL])
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.acl['r1'] = [
        rule('*1', '', 'private', 'reject', 'reject-all'),
        rule('*2', M1, 'private', comment='allow'),
    ]
    body = preview(client, SYNC)
    change = body['devices'][0]['verdict_changes'][0]
    assert (change['mac'], change['interface']) == (M1, 'private')
    assert body['devices'][1]['verdict_changes'] == []
    assert apply(client, SYNC, body['state']).status_code == 409
    assert fake.writes == []
    response = apply(client, SYNC, body['state'], accept_verdict_changes=True)
    assert response.status_code == 200
    assert device_comments(fake, 'r1') == ['allow', 'reject-all']


def test_sync_snapshots_before_the_first_router_write(env):
    client, fake = env
    lay_out(fake, [ALLOW_M1])
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.acl['r2'] = []
    count = len(client.get('/api/history', headers=AUTH).get_json())
    body = preview(client, SYNC)
    assert len(client.get('/api/history', headers=AUTH).get_json()) == count
    assert apply(client, SYNC, body['state']).status_code == 200
    history = client.get('/api/history', headers=AUTH).get_json()
    assert len(history) == count + 1
    assert history[0]['trigger']['summary'] == 'sync devices to master'
    assert history[0]['counts'] == {'r1': 1, 'r2': 0}


def test_master_body_reports_order_drift_per_device(wrong_order):
    client, fake = wrong_order
    fake.acl['r1'] = list(reversed(fake.acl['r1']))
    client.get('/api/candidates/refresh', headers=AUTH)
    drift = master_ids(client)[1]['order_drift']
    assert drift == {'r1': True, 'r2': False}
    fake.down_on_read = {'r1'}
    client.get('/api/candidates/refresh', headers=AUTH)
    assert master_ids(client)[1]['order_drift']['r1'] is False


def test_a_storage_error_stops_the_reorder_before_any_router_write(
    wrong_order, mod, monkeypatch,
):
    client, fake = wrong_order
    state = preview(client, ORDER)['state']

    def boom(*a):
        raise sqlite3.OperationalError('disk full')
    monkeypatch.setattr(mod.master, 'save', boom)
    response = apply(client, ORDER, state, accept_verdict_changes=True)
    assert (response.status_code, response.get_json()['error']) == (
        502, 'storage error',
    )
    assert fake.writes == []


def master_order_ids(client):
    body = client.get('/api/master', headers=AUTH).get_json()
    return [r['id'] for r in body['rules']]


def test_explicit_order_previews_moves_and_verdict_changes(wrong_order):
    client, fake = wrong_order
    ids = master_order_ids(client)
    body = preview(client, ORDER, order=ids[::-1])
    assert body['proposed'] == ids[::-1]
    assert body['moves']
    assert body['verdict_changes'][0]['mac'] == M1
    assert fake.writes == []
    assert master_ids(client)[0] == ['reject-all', 'allow']


def test_explicit_order_apply_stores_exactly_that_order(wrong_order):
    client, fake = wrong_order
    ids = master_order_ids(client)
    order = ids[::-1]
    state = preview(client, ORDER, order=order)['state']
    response = apply(
        client, ORDER, state, order=order, accept_verdict_changes=True,
    )
    assert response.status_code == 200
    assert master_order_ids(client) == order
    assert device_comments(fake, 'r1') == ['allow', 'reject-all']
    assert fake.writes == [
        ('r1', f'{CAPS}/move *2 destination=*1'),
        ('r2', f'{WIFI}/move *B destination=*A'),
    ]
    history = client.get('/api/history', headers=AUTH).get_json()
    assert history[0]['trigger']['summary'] == 'reorder master (manual)'


def test_explicit_order_can_keep_a_wrong_order_the_patyk_order_would_fix(
    wrong_order,
):
    client, fake = wrong_order
    ids = master_order_ids(client)
    body = preview(client, ORDER, order=ids)
    assert body['moves'] == []
    assert body['master_changes'] == []
    response = apply(client, ORDER, body['state'], order=ids)
    assert response.status_code == 200
    assert fake.writes == []
    assert master_ids(client)[0] == ['reject-all', 'allow']


@pytest.mark.parametrize(
    'order', ['*1', [5], ['x'], ['*1'], [None, None], 'ab'],
)
def test_malformed_explicit_order_is_400(wrong_order, order):
    client, fake = wrong_order
    response = post(client, ORDER, {'dry_run': True, 'order': order})
    assert response.status_code == 400
    assert response.get_json()['field'] == 'order'
    assert fake.writes == []


def test_duplicate_explicit_order_is_400(wrong_order):
    client, fake = wrong_order
    first = master_order_ids(client)[0]
    response = post(client, ORDER, {'dry_run': True, 'order': [first, first]})
    assert response.status_code == 400
    assert response.get_json()['field'] == 'order'


@pytest.mark.parametrize('change', ['missing', 'extra', 'swapped'])
def test_explicit_order_of_other_ids_is_409_stale_and_writes_nothing(
    wrong_order, change,
):
    client, fake = wrong_order
    ids = master_order_ids(client)
    order = {
        'missing': ids[:1],
        'extra': [*ids, 'f' * 32],
        'swapped': [*ids[:-1], 'f' * 32],
    }[change]
    count = len(client.get('/api/history', headers=AUTH).get_json())
    response = post(client, ORDER, {'dry_run': True, 'order': order})
    assert response.status_code == 409
    assert response.get_json() == {'success': False, 'error': 'stale order'}
    assert fake.writes == []
    assert len(client.get('/api/history', headers=AUTH).get_json()) == count
    assert master_ids(client)[0] == ['reject-all', 'allow']


def test_confirm_with_another_order_than_the_preview_is_409_stale(
    wrong_order,
):
    client, fake = wrong_order
    ids = master_order_ids(client)
    state = preview(client, ORDER, order=ids[::-1])['state']
    response = apply(
        client, ORDER, state, order=ids, accept_verdict_changes=True,
    )
    assert response.status_code == 409
    assert response.get_json()['error'] == 'stale'
    assert fake.writes == []


@pytest.fixture
def drifted(env):
    """Master [allow M1, allow M2, reject-all]; each router needs remove,
    set, move and two adds before one anchor."""
    client, fake = env
    lay_out(
        fake, [
            ALLOW_M1, ('allow2', M2, 'private', 'accept'),
            ('allow3', M3, 'private', 'accept'), REJECT_ALL,
        ],
    )
    assert post(client, '/api/master/import', {}).status_code == 200
    for name, prefix in (('r1', '*1'), ('r2', '*2')):
        fake.acl[name] = [
            rule(f'{prefix}0', '02:00:00:00:00:09', comment='extra'),
            rule(f'{prefix}1', '', 'private', 'reject', 'reject-all'),
            rule(f'{prefix}2', M1, 'private', comment='old'),
        ]
    fake.writes.clear()
    fake.events.clear()
    return client, fake


TARGET = ['allow', 'allow2', 'allow3', 'reject-all']
VERBS = ['remove', 'set', 'move', 'add', 'add']


def sync_preview(client):
    return preview(client, SYNC, remove_extras=True)


def sync_apply(client, state):
    return apply(
        client, SYNC, state, remove_extras=True, accept_verdict_changes=True,
    )


def write_execs(fake):
    return [n for e, n in fake.events if e == 'write']


def read_log():
    return (pathlib.Path('logs') / 'patyk.log').read_text()


def cached_ids(client, name):
    cached = client.get('/api/acl', headers=AUTH).get_json()
    return [r['id'] for r in cached if r['device'] == name]


def router_ids(fake, name):
    return [json.loads(r)['.id'] for r in fake.acl[name]]


def test_a_plan_is_one_write_exec_per_router(drifted):
    client, fake = drifted
    body = sync_preview(client)
    assert [op['op'] for op in body['devices'][0]['ops']] == VERBS
    fake.events.clear()
    response = sync_apply(client, body['state'])
    assert response.status_code == 200
    assert [r['verified'] for r in response.get_json()['results']] == [
        True, True,
    ]
    assert write_execs(fake) == ['r1', 'r2']
    assert [e for e in fake.events if e[1] == 'r1'] == [
        ('read', 'r1'), ('write', 'r1'), ('read', 'r1'),
    ]
    assert device_comments(fake, 'r1') == TARGET
    assert device_comments(fake, 'r2') == TARGET


def test_a_router_without_ops_gets_no_write_exec(drifted):
    client, fake = drifted
    assert sync_apply(
        client, sync_preview(client)['state'],
    ).status_code == 200
    fake.acl['r2'].pop(0)
    state = sync_preview(client)['state']
    fake.events.clear()
    response = sync_apply(client, state)
    assert response.status_code == 200
    assert write_execs(fake) == ['r2']
    assert response.get_json()['results'][0] == {
        'device': 'r1', 'result': 'unchanged', 'verified': True,
    }


@pytest.mark.parametrize('name', ['r1', 'r2'])  # legacy, wifi
@pytest.mark.parametrize(
    'j, verb', [(1, 'remove'), (3, 'move'), (5, 'add')],
)
def test_a_failing_op_stops_that_router_only(drifted, name, j, verb):
    client, fake = drifted
    state = sync_preview(client)['state']
    fake.fail_write_after = {name: j - 1}
    response = sync_apply(client, state)
    assert response.status_code == 502
    results = {r['device']: r for r in response.get_json()['results']}
    other = 'r2' if name == 'r1' else 'r1'
    assert results[name] == {'device': name, 'error': 'router error'}
    assert results[other]['verified'] is True
    assert device_comments(fake, other) == TARGET
    assert write_execs(fake) == ['r1', 'r2']
    attempted = [c.split(' ')[0] for n, c in fake.writes if n == name]
    assert [a.rsplit('/', 1)[1] for a in attempted] == VERBS[:j]
    assert len(fake.acl[name]) == {1: 3, 3: 2, 5: 3}[j]
    assert cached_ids(client, name) == router_ids(fake, name)
    assert f'{name} - ' in read_log()
    assert (
        f'failed: no confirmation of op {j} of 5; ops {j}-5 may have been '
        'applied; router output: failure: boom'
    ) in read_log()


@pytest.mark.parametrize('reread', [True, False])
def test_a_dropped_session_is_not_resent_and_never_success(
    drifted, monkeypatch, reread,
):
    client, fake = drifted
    state = sync_preview(client)['state']
    fake.drop_write_after = {'r2': 2}
    write_on = fake.write_on

    def write(dev, script):
        if dev.name == 'r2' and not reread:
            fake.down_on_read = {'r2'}
        return write_on(dev, script)
    monkeypatch.setattr(fake, 'write_on', write)
    before = cached_ids(client, 'r2')
    response = sync_apply(client, state)
    assert response.status_code == 502
    assert response.get_json()['results'][1] == {
        'device': 'r2', 'error': 'router error',
    }
    assert write_execs(fake) == ['r1', 'r2']
    assert len([1 for n, _ in fake.writes if n == 'r2']) == 2
    lost = 'exec not completed, ops 1-5 of 5 may have been applied'
    assert lost in read_log()
    failed = client.application.view_functions[
        'candidate_allow'
    ].__globals__['failed']
    if reread:
        assert cached_ids(client, 'r2') == router_ids(fake, 'r2') != before
        assert 'r2' not in failed
    else:
        assert 'r2' in failed


def test_router_output_is_cut_in_the_log_and_absent_from_the_response(
    drifted, monkeypatch,
):
    client, fake = drifted
    state = sync_preview(client)['state']
    monkeypatch.setattr(fake, 'write_on', lambda dev, script: ['z' * 5000])
    response = sync_apply(client, state)
    assert response.status_code == 502
    assert 'zz' not in response.get_data(as_text=True)
    assert 'z' * 500 + '... (5000 chars)' in read_log()
    assert 'z' * 501 not in read_log()


def test_a_move_to_a_deleted_rule_is_silent_and_caught_by_the_reread(
    env, monkeypatch,
):
    client, fake = env
    lay_out(
        fake, [
            ('a', M1, '', 'accept'), ('b', M2, '', 'accept'),
            ('c', M3, '', 'accept'),
        ],
    )
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.acl['r2'] = [
        rule('*B', M2, comment='b'), rule('*A', M1, comment='a'),
    ]
    body = preview(client, SYNC)
    ops = body['devices'][1]['ops']
    assert [op['op'] for op in ops] == ['move', 'add']
    gone = ops[0]['cmd'].rsplit('=', 1)[1]
    write_on = fake.write_on

    def write(dev, script):
        fake.acl[dev.name] = [
            r for r in fake.acl[dev.name] if json.loads(r)['.id'] != gone
        ]
        return write_on(dev, script)
    monkeypatch.setattr(fake, 'write_on', write)
    response = apply(
        client, SYNC, body['state'], accept_verdict_changes=True,
    )
    assert response.status_code == 502
    assert response.get_json()['results'][1]['verified'] is False
    assert 'c' in device_comments(fake, 'r2')  # the add after the move ran
