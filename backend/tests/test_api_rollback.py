"""History paging, snapshot diff, rollback via the preview/apply flow."""
import json

import pytest
from conftest import AUTH
from conftest import post
from test_api_plan import ALLOW_M1
from test_api_plan import CAPS
from test_api_plan import lay_out
from test_api_plan import M1
from test_api_plan import M2
from test_api_plan import M3
from test_api_plan import REJECT_ALL
from test_api_plan import rule

HISTORY = '/api/history'
TV = ('tv', M2, '', 'accept')


def get(client, url):
    return client.get(url, headers=AUTH)


def snaps(client):
    return get(client, HISTORY).get_json()


def listing(fake, name):
    """Router rows as (mac, interface, action, comment, disabled)."""
    return [
        (
            r.get('mac-address', ''), r.get('interface', ''),
            r.get('action', 'accept'), r.get('comment', ''),
            r.get('disabled', 'false') == 'true',
        ) for r in map(json.loads, fake.acl[name])
    ]


def master_rules(client):
    return get(client, '/api/master').get_json()['rules']


def rollback(client, snapshot_id, **options):
    return post(
        client, f'{HISTORY}/{snapshot_id}/rollback',
        {'dry_run': True, **options},
    )


def roll(client, snapshot_id, **options):
    """Preview, then apply with the verdict changes accepted."""
    body = rollback(client, snapshot_id, **options).get_json()
    return post(
        client, f'{HISTORY}/{snapshot_id}/rollback', {
            'confirm': True, 'state': body['state'],
            'accept_verdict_changes': True, **options,
        },
    )


@pytest.fixture
def past(env):
    """Master [allow M1, tv M2, reject-all] on two identical routers. The
    first write (disable r1 *1) stores the snapshot `then` of that state;
    the second leaves it. `before_import` is the pre-import snapshot."""
    client, fake = env
    lay_out(fake, [ALLOW_M1, TV, REJECT_ALL])
    assert post(client, '/api/master/import', {}).status_code == 200
    post(client, '/api/acl/disable', {'device': 'r1', 'id': '*1'})
    post(client, '/api/acl/enable', {'device': 'r1', 'id': '*1'})
    then = snaps(client)[1]
    assert then['trigger']['action'] == 'disable_rule'
    fake.writes.clear()
    return client, fake, then['id'], snaps(client)[-1]['id']


def test_history_is_paged_newest_first_with_the_total_in_a_header(past):
    client, _, _, _ = past
    everything = snaps(client)
    assert len(everything) == 3
    page = get(client, f'{HISTORY}?limit=2&offset=1')
    assert page.get_json() == everything[1:3]
    assert page.headers['X-Total-Count'] == '3'
    assert get(client, f'{HISTORY}?offset=3').get_json() == []
    assert get(client, f'{HISTORY}?limit=1').get_json() == everything[:1]


@pytest.mark.parametrize(
    'query, field', [
        ('limit=0', 'limit'), ('limit=201', 'limit'), ('limit=x', 'limit'),
        ('limit=-1', 'limit'), ('offset=-1', 'offset'),
        ('offset=1.5', 'offset'),
    ],
)
def test_bad_paging_is_400(env, query, field):
    response = get(env[0], f'{HISTORY}?{query}')
    assert response.status_code == 400
    assert response.get_json()['field'] == field


def test_snapshots_hold_only_the_modelled_rule_fields(past, mod):
    _, _, then, _ = past
    rule = mod.history.get(then)['devices']['r1'][0]
    assert set(rule) == {
        'id', 'mac', 'interface',
        'action', 'comment', 'disabled',
    }


def test_the_limit_error_names_both_bounds(env):
    error = get(env[0], f'{HISTORY}?limit=201').get_json()['error']
    assert error == 'limit must be a whole number between 1 and 200'
    error = get(env[0], f'{HISTORY}?offset=-1').get_json()['error']
    assert error == 'offset must be a whole number >= 0'


def test_diff_reports_added_removed_changed_and_order_per_device(past):
    client, fake, then, _ = past
    fake.acl['r1'] = [
        fake.acl['r1'][2],
        rule('*1', M1, 'private', 'accept', 'renamed'),
        rule('*F', M3, '', 'reject', 'extra'),
    ]
    fake.acl['r2'] = fake.acl['r2'][:2]
    body = get(client, f'{HISTORY}/{then}/diff').get_json()
    r1, r2 = body['devices']
    assert [a['comment'] for a in r1['added']] == ['extra']
    assert [x['comment'] for x in r1['removed']] == ['tv']
    assert [(c['rule']['comment'], c['fields']) for c in r1['changed']] == [
        ('allow', {'comment': {'old': 'allow', 'new': 'renamed'}}),
    ]
    assert r1['order_changed'] is True
    assert (r2['added'], r2['changed'], r2['order_changed']) == ([], [], False)
    assert [x['comment'] for x in r2['removed']] == ['reject-all']
    assert body['master'] == {
        'added': [], 'removed': [], 'changed': [], 'order_changed': False,
    }


def test_diff_of_the_master_and_of_unusable_devices(past):
    client, fake, then, before_import = past
    rules = master_rules(client)
    post(client, '/api/master/rule/delete', {'id': rules[1]['id']})
    body = get(client, f'{HISTORY}/{then}/diff').get_json()
    assert [x['comment'] for x in body['master']['removed']] == ['tv']
    assert get(
        client, f'{HISTORY}/{before_import}/diff',
    ).get_json()['master'] is None
    fake.down_on_read = {'r2'}
    body = get(client, f'{HISTORY}/{then}/diff').get_json()
    assert body['devices'][1] == {'device': 'r2', 'error': 'router error'}


def test_diff_warns_for_a_snapshot_device_that_is_gone_or_was_unread(
    past, mod,
):
    client, _, then, _ = past
    stored = mod.history.get(then)
    mod.store.execute(
        'UPDATE snapshots SET devices=? WHERE id=?', (
            json.dumps(
                {**stored['devices'], 'old': [], 'r2': {'error': 'x'}},
            ), then,
        ),
    )
    body = get(client, f'{HISTORY}/{then}/diff').get_json()
    assert body['devices'][1:] == [
        {'device': 'r2', 'warning': 'not read in snapshot'},
        {'device': 'old', 'warning': 'no longer configured'},
    ]


def test_diff_and_rollback_of_an_unknown_snapshot_are_404(env):
    client, fake = env
    missing = '20260101T000000000000-abcdef12'
    assert get(client, f'{HISTORY}/{missing}/diff').status_code == 404
    assert rollback(client, missing).status_code == 404
    assert rollback(client, 'nope').status_code == 404
    assert fake.writes == []


def test_rollback_preview_shows_commands_verdicts_and_writes_nothing(past):
    client, fake, then, _ = past
    post(
        client, '/api/master/rule/delete',
        {'id': master_rules(client)[0]['id']},
    )
    fake.writes.clear()
    count = len(snaps(client))
    body = rollback(client, then).get_json()
    assert body['warnings'] == []
    assert body['master_changes'] == ['restore master from the snapshot']
    assert [d['device'] for d in body['devices']] == ['r1', 'r2']
    assert body['devices'][0]['ops'][0]['cmd'].startswith(f'{CAPS}/add ')
    assert body['devices'][0]['verdict_changes'][0]['mac'] == M1
    assert body['verdict_changes'][0]['mac'] == M1
    assert fake.writes == []
    assert len(snaps(client)) == count


def test_rollback_restores_content_order_and_master_and_is_undoable(past):
    client, fake, then, _ = past
    want = {n: listing(fake, n) for n in ('r1', 'r2')}
    want_master = master_rules(client)
    post(client, '/api/master/rule/delete', {'id': want_master[0]['id']})
    post(client, '/api/candidate/reject', {'mac': M3, 'comment': 'new'})
    fake.acl['r1'].reverse()
    fake.acl['r2'].append(rule('*F', M3, 'guests', 'accept', 'extra'))
    after = {n: listing(fake, n) for n in ('r1', 'r2')}
    after_master = master_rules(client)
    count = len(snaps(client))
    response = roll(client, then)
    assert response.status_code == 200
    assert {
        r['device']: r['verified'] for r in response.get_json()[
            'results'
        ]
    } == {'r1': True, 'r2': True}
    assert {n: listing(fake, n) for n in want} == want
    assert master_rules(client) == want_master
    latest = snaps(client)[0]
    assert len(snaps(client)) == count + 1
    assert latest['trigger']['summary'] == f'rollback to {then}'
    assert latest['counts'] == {'r1': len(after['r1']), 'r2': len(after['r2'])}
    assert roll(client, latest['id']).status_code == 200
    assert {n: listing(fake, n) for n in want} == after
    assert master_rules(client) == after_master


def test_applying_an_aligned_state_sends_no_commands(past):
    client, fake, then, _ = past
    assert roll(client, then).status_code == 200
    fake.writes.clear()
    count = len(snaps(client))
    body = rollback(client, then).get_json()
    assert [d['ops'] for d in body['devices']] == [[], []]
    assert body['master_changes'] == []
    response = roll(client, then)
    assert [r['result'] for r in response.get_json()['results']] == [
        'unchanged', 'unchanged',
    ]
    assert fake.writes == []
    assert len(snaps(client)) == count


def test_a_device_subset_leaves_the_others_alone(past):
    client, fake, then, _ = past
    fake.acl['r1'].pop()
    fake.acl['r2'].pop()
    broken = {n: listing(fake, n) for n in ('r1', 'r2')}
    response = roll(client, then, devices=['r2'])
    assert response.status_code == 200
    assert [r['device'] for r in response.get_json()['results']] == ['r2']
    assert listing(fake, 'r1') == broken['r1']
    assert len(listing(fake, 'r2')) == len(broken['r2']) + 1
    off = {'restore_master': False}
    assert rollback(client, then, devices=[], **off).status_code == 400
    assert rollback(client, then, devices='r1').status_code == 400
    assert rollback(client, then, devices=['x'], **off).status_code == 400


@pytest.mark.parametrize('restore', [True, False])
def test_restore_master_is_optional_and_defaults_to_on(past, restore):
    client, fake, then, _ = past
    want = master_rules(client)
    post(client, '/api/master/rule/delete', {'id': want[1]['id']})
    now = master_rules(client)
    fake.writes.clear()
    response = roll(client, then, restore_master=restore)
    assert response.status_code == 200
    assert master_rules(client) == (want if restore else now)
    assert [r['comment'] for r in master_rules(client)] == (
        ['allow', 'tv', 'reject-all'] if restore else ['allow', 'reject-all']
    )
    assert listing(fake, 'r1')[1][3] == 'tv'


def test_default_restore_master_matches_the_explicit_true(past):
    client, fake, then, _ = past
    post(
        client, '/api/master/rule/delete',
        {'id': master_rules(client)[1]['id']},
    )
    default = rollback(client, then).get_json()
    explicit = rollback(client, then, restore_master=True).get_json()
    assert default == explicit
    assert default['master_changes']
    assert rollback(client, then, restore_master='yes').status_code == 400


def test_a_snapshot_without_a_master_keeps_the_current_master(past):
    client, fake, _, before_import = past
    want = master_rules(client)
    assert rollback(client, before_import).get_json()['warnings'] == []
    body = rollback(client, before_import, restore_master=True).get_json()
    assert body['master_changes'] == []
    assert body['warnings'] == [
        {'device': None, 'warning': 'snapshot has no master, kept'},
    ]
    assert roll(client, before_import, restore_master=True).status_code == 200
    assert master_rules(client) == want
    assert listing(fake, 'r1')[0][3] == 'allow'


def test_a_rollback_can_initialise_a_master_that_does_not_exist_yet(past, mod):
    client, _, then, _ = past
    mod.store.execute("DELETE FROM settings WHERE key='_master_initialised'")
    mod.store.execute('DELETE FROM master_rules')
    assert get(client, '/api/master').get_json()['initialised'] is False
    assert roll(client, then).status_code == 200
    assert [r['comment'] for r in master_rules(client)] == [
        'allow', 'tv', 'reject-all',
    ]


def test_unconfigured_and_unreadable_snapshot_devices_are_warnings(past, mod):
    client, fake, then, _ = past
    stored = mod.history.get(then)
    mod.store.execute(
        'UPDATE snapshots SET devices=? WHERE id=?', (
            json.dumps(
                {**stored['devices'], 'old': [], 'r2': {'error': 'x'}},
            ), then,
        ),
    )
    fake.acl['r1'].pop()
    fake.acl['r2'].pop()
    body = rollback(client, then).get_json()
    assert body['warnings'] == [
        {'device': 'old', 'warning': 'no longer configured'},
    ]
    assert [d['device'] for d in body['devices']] == ['r1']
    body = rollback(client, then, devices=['r1', 'r2']).get_json()
    assert body['warnings'][1] == {
        'device': 'r2', 'warning': 'not usable in the snapshot',
    }
    assert [d['device'] for d in body['devices']] == ['r1']
    assert roll(client, then).status_code == 200
    assert len(listing(fake, 'r2')) == 2


def test_a_snapshot_with_no_usable_device_is_400(past, mod):
    client, _, then, _ = past
    mod.store.execute(
        'UPDATE snapshots SET devices=? WHERE id=?',
        (json.dumps({'old': []}), then),
    )
    assert rollback(client, then, restore_master=False).status_code == 400


def test_apply_without_confirm_or_state_is_400(past):
    client, fake, then, _ = past
    url = f'{HISTORY}/{then}/rollback'
    assert post(client, url, {}).status_code == 400
    assert post(client, url, {'confirm': True}).status_code == 400
    assert fake.writes == []


def test_a_changed_router_after_the_preview_is_409_stale(past):
    client, fake, then, _ = past
    fake.acl['r1'].pop()
    state = rollback(client, then).get_json()['state']
    fake.acl['r1'].pop()
    response = post(
        client, f'{HISTORY}/{then}/rollback',
        {'confirm': True, 'state': state, 'accept_verdict_changes': True},
    )
    assert response.status_code == 409
    assert response.get_json()['error'] == 'stale'
    assert fake.writes == []


def test_the_state_binds_the_snapshot_and_the_options(past):
    client, fake, then, before_import = past
    fake.acl['r1'].pop()
    fake.acl['r2'].pop()
    states = {
        rollback(client, sid, **options).get_json()['state']
        for sid, options in [
            (then, {}), (before_import, {}), (then, {'devices': ['r1']}),
            (then, {'restore_master': False}),
        ]
    }
    assert len(states) == 4
    state = rollback(client, then).get_json()['state']
    response = post(
        client, f'{HISTORY}/{before_import}/rollback',
        {'confirm': True, 'state': state, 'accept_verdict_changes': True},
    )
    assert response.status_code == 409
    assert fake.writes == []


def test_unaccepted_verdict_changes_are_409_and_nothing_is_written(past):
    client, fake, then, _ = past
    fake.acl['r1'] = fake.acl['r1'][1:]
    before = listing(fake, 'r1')
    state = rollback(client, then).get_json()['state']
    response = post(
        client, f'{HISTORY}/{then}/rollback',
        {'confirm': True, 'state': state},
    )
    assert response.status_code == 409
    assert response.get_json()['error'] == 'verdict changes'
    assert fake.writes == []
    assert listing(fake, 'r1') == before


def test_a_router_that_ignores_a_command_is_not_verified(past):
    client, fake, then, _ = past
    fake.acl['r1'].reverse()
    real = fake.apply
    fake.apply = lambda n, cmd: [] if '/move' in cmd else real(n, cmd)
    response = roll(client, then)
    assert response.status_code == 502
    assert [r['verified'] for r in response.get_json()['results']] == [
        False, True,
    ]


def test_a_failing_router_does_not_stop_the_other_one(past):
    client, fake, then, _ = past
    fake.acl['r1'].pop()
    fake.acl['r2'].pop()
    fake.down_on_write = {'r1'}
    response = roll(client, then)
    assert response.status_code == 502
    assert [
        r.get('error') for r in response.get_json()['results']
    ] == ['router error', None]
    assert len(listing(fake, 'r2')) == 3


def test_an_unreadable_router_is_an_error_entry_and_is_skipped(past):
    client, fake, then, _ = past
    fake.acl['r2'].pop()
    fake.down_on_read = {'r1'}
    body = rollback(client, then).get_json()
    assert body['devices'][0] == {'device': 'r1', 'error': 'router error'}


def set_devices(mod, snapshot_id, devices):
    mod.store.execute(
        'UPDATE snapshots SET devices=? WHERE id=?',
        (json.dumps(devices), snapshot_id),
    )


def test_a_gone_device_in_the_request_is_a_warning_not_a_400(past, mod):
    client, fake, then, _ = past
    set_devices(mod, then, {**mod.history.get(then)['devices'], 'old': []})
    fake.acl['r1'].pop()
    body = rollback(
        client, then, devices=['old', 'r1', 'never'], restore_master=True,
    ).get_json()
    assert body['warnings'] == [
        {'device': 'old', 'warning': 'no longer configured'},
        {'device': 'never', 'warning': 'no longer configured'},
    ]
    assert [d['device'] for d in body['devices']] == ['r1']
    assert roll(client, then, devices=['old', 'r1']).status_code == 200
    assert len(listing(fake, 'r1')) == 3


def test_only_the_master_can_be_restored_when_every_device_errored(past, mod):
    client, fake, then, _ = past
    set_devices(mod, then, {'r1': {'error': 'x'}, 'r2': {'error': 'x'}})
    post(
        client, '/api/master/rule/delete',
        {'id': master_rules(client)[0]['id']},
    )
    fake.writes.clear()
    body = rollback(client, then).get_json()
    assert body['devices'] == []
    assert body['master_changes']
    assert roll(client, then).status_code == 200
    assert [r['comment'] for r in master_rules(client)] == [
        'allow', 'tv', 'reject-all',
    ]
    assert fake.writes == []
    assert rollback(client, then, devices=[]).status_code == 200


BAD_RULES = [
    {'interface': 'guest lan;/system/reboot'},
    {'mac': '02:00:00:00:00:02 action=reject'},
    {'action': 'accept action=reject'},
    {'id': '*1;/x'},
    {'comment': 5},
    {'disabled': 'no'},
]


@pytest.mark.parametrize('bad', BAD_RULES)
def test_a_snapshot_rule_that_is_not_safe_skips_that_device(past, mod, bad):
    client, fake, then, _ = past
    devs = mod.history.get(then)['devices']
    devs['r1'][1] = {**devs['r1'][1], **bad}
    set_devices(mod, then, devs)
    fake.acl['r1'].pop()
    fake.acl['r2'].pop()
    body = rollback(client, then).get_json()
    assert body['warnings'] == []
    assert [d['device'] for d in body['devices']] == ['r2']
    body = rollback(client, then, devices=['r1', 'r2']).get_json()
    assert body['warnings'] == [
        {'device': 'r1', 'warning': 'not safe to write back'},
    ]
    assert roll(client, then).status_code == 200
    assert len(listing(fake, 'r1')) == 2
    assert len(listing(fake, 'r2')) == 3
    assert all(
        'reboot' not in op['cmd']
        for e in body['devices'] for op in e['ops']
    )
    diff = get(client, f'{HISTORY}/{then}/diff').get_json()
    assert diff['devices'][0]['device'] == 'r1'
    assert set(diff['devices'][0]) >= {'added', 'removed', 'changed'}


def test_a_tampered_snapshot_shape_is_never_a_500(past, mod):
    client, _, then, _ = past
    master = mod.history.get(then)['master']
    good = mod.history.get(then)['devices']
    set_devices(mod, then, {'r1': [{'mac': ''}], 'r2': good['r2']})
    mod.store.execute(
        'UPDATE snapshots SET master=? WHERE id=?',
        (json.dumps({**master, 'rules': [{'mac': 'zz'}]}), then),
    )
    diff = get(client, f'{HISTORY}/{then}/diff')
    assert diff.status_code == 200
    assert diff.get_json()['master'] is None
    body = rollback(client, then, restore_master=True).get_json()
    assert [d['device'] for d in body['devices']] == ['r2']
    assert body['warnings'] == [
        {'device': None, 'warning': 'snapshot has no master, kept'},
    ]
    set_devices(mod, then, {'r1': [{'mac': ''}], 'r2': ['x']})
    assert rollback(client, then).status_code == 400
    for empty in ({}, '', None):
        set_devices(mod, then, {'r1': empty, 'r2': good['r2']})
        body = rollback(client, then, devices=['r1', 'r2']).get_json()
        assert body['warnings'][0] == {
            'device': 'r1', 'warning': 'not usable in the snapshot',
        }
    for devices in ([], 5, 'x', None):
        set_devices(mod, then, devices)
        assert get(client, f'{HISTORY}/{then}/diff').status_code == 404
        assert rollback(client, then).status_code == 404
        assert get(client, f'{HISTORY}/{then}').status_code == 404


def test_rollback_requires_auth(env):
    client, _ = env
    assert client.post(f'{HISTORY}/x/rollback').status_code == 401
    assert client.get(f'{HISTORY}/x/diff').status_code == 401


@pytest.mark.parametrize('devices', [[{}], [5], [None], [['r1']]])
def test_rollback_device_names_must_be_strings(past, devices):
    client, fake, then, _ = past
    r = rollback(client, then, devices=devices)
    assert r.status_code == 400
    assert r.get_json()['field'] == 'devices'
    assert fake.writes == []


@pytest.mark.parametrize('field', ['id', 'mac', 'interface', 'action'])
def test_a_snapshot_rule_with_a_non_string_key_field_is_unread_not_a_500(
    past, mod, field,
):
    client, _, then, _ = past
    devs = mod.history.get(then)['devices']
    devs['r1'][0] = {**devs['r1'][0], field: ['x']}
    set_devices(mod, then, devs)
    diff = get(client, f'{HISTORY}/{then}/diff')
    assert diff.status_code == 200
    assert diff.get_json()['devices'][0] == {
        'device': 'r1', 'warning': 'not read in snapshot',
    }
