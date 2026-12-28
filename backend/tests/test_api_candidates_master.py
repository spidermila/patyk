"""Candidate Allow/Reject with an initialised master: master, then routers."""
import json

import pytest
from conftest import AUTH
from conftest import MAC
from conftest import post
from test_api_plan import CAPS
from test_api_plan import lay_out
from test_api_plan import M2
from test_api_plan import M3
from test_api_plan import master_ids
from test_api_plan import REJECT_ALL
from test_api_plan import rule
from test_api_plan import WIFI

ALLOW = '/api/candidate/allow'
REJECT = '/api/candidate/reject'
PHONE = ('phone', M2, '', 'accept')


def body(mac=M3, comment='new'):
    return {'mac': mac, 'comment': comment}


def snapshots(client):
    return client.get('/api/history', headers=AUTH).get_json()


def comments(fake, name):
    return [json.loads(r)['comment'] for r in fake.acl[name]]


def disable(fake, name, index):
    fake.acl[name][index] = json.dumps(
        {**json.loads(fake.acl[name][index]), 'disabled': 'true'},
    )


def drop(fake, verb):
    real = fake.apply
    fake.apply = lambda name, cmd: (
        [] if cmd.split(' ')[0].endswith(f'/{verb}') else real(name, cmd)
    )


@pytest.fixture
def ready(env):
    """Master [phone M2, reject-all] imported from two identical routers."""
    client, fake = env
    lay_out(fake, [PHONE, REJECT_ALL])
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.writes.clear()
    return client, fake


def test_allow_writes_the_master_then_adds_on_every_router(ready):
    client, fake = ready
    before = len(snapshots(client))
    response = post(client, ALLOW, body())
    assert response.status_code == 200
    out = response.get_json()
    assert out['success'] is True
    assert [(r['device'], r['result']) for r in out['results']] == [
        ('r1', 'add'), ('r2', 'add'),
    ]
    assert master_ids(client)[0] == ['phone', 'new', 'reject-all']
    (new,) = (
        r for r in master_ids(client)[1]['rules'] if r['comment'] == 'new'
    )
    assert (new['mac'], new['interface'], new['action']) == (M3, '', 'accept')
    assert comments(fake, 'r1') == ['phone', 'new', 'reject-all']
    assert comments(fake, 'r2') == ['phone', 'new', 'reject-all']
    assert len(snapshots(client)) == before + 1


def test_reject_is_an_explicit_reject_on_every_router(ready):
    client, fake = ready
    response = post(client, REJECT, body())
    assert response.status_code == 200
    assert [r['result'] for r in response.get_json()['results']] == [
        'add', 'add',
    ]
    assert f'{CAPS}/add mac-address={M3} action=reject' in fake.writes[0][1]
    assert f'{WIFI}/add mac-address={M3} action=reject' in fake.writes[1][1]
    (new,) = (
        r for r in master_ids(client)[1]['rules'] if r['comment'] == 'new'
    )
    assert new['action'] == 'reject'


def test_a_conflicting_master_rule_is_409_and_writes_nothing(ready):
    client, fake = ready
    before = len(snapshots(client))
    rules = master_ids(client)[1]['rules']
    fake.read_attempts.clear()
    response = post(client, REJECT, body(M2))
    assert response.status_code == 409
    assert response.get_json() == {
        'success': False, 'error': 'conflict',
        'results': [
            {'device': 'r1', 'result': 'conflict'},
            {'device': 'r2', 'result': 'conflict'},
        ],
    }
    assert fake.writes == []
    assert fake.read_attempts == []
    assert master_ids(client)[1]['rules'] == rules
    assert len(snapshots(client)) == before


def test_a_conflict_is_logged_per_router(ready, capsys):
    client, _ = ready
    post(client, REJECT, body(M2))
    out = capsys.readouterr().out
    assert out.count(f'reject {M2} -> conflict') == 2


def test_an_existing_rule_is_exists_and_writes_nothing(ready):
    client, fake = ready
    before = len(snapshots(client))
    response = post(client, ALLOW, body(M2))
    assert response.status_code == 200
    assert [r['result'] for r in response.get_json()['results']] == [
        'exists', 'exists',
    ]
    assert fake.writes == []
    assert len(snapshots(client)) == before


def test_a_rule_missing_on_one_router_is_added_there_only(ready):
    client, fake = ready
    fake.acl['r2'].pop(0)
    response = post(client, ALLOW, body(M2))
    assert response.status_code == 200
    assert [r['result'] for r in response.get_json()['results']] == [
        'exists', 'add',
    ]
    assert [w[0] for w in fake.writes] == ['r2']
    assert comments(fake, 'r2') == ['phone', 'reject-all']
    assert master_ids(client)[0] == ['phone', 'reject-all']


def test_a_rule_behind_the_catch_all_on_a_router_is_moved(ready):
    client, fake = ready
    fake.acl['r2'].reverse()
    response = post(client, ALLOW, body(M2))
    assert response.status_code == 200
    assert [r['result'] for r in response.get_json()['results']] == [
        'exists', 'move',
    ]
    assert [w[0] for w in fake.writes] == ['r2']
    assert comments(fake, 'r2') == ['phone', 'reject-all']


@pytest.fixture
def blocked(env):
    """Master [reject-all, phone M2]: the accept never fires."""
    client, fake = env
    lay_out(fake, [REJECT_ALL, PHONE])
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.writes.clear()
    return client, fake


def test_a_shadowed_accept_moves_before_the_blocking_reject(blocked):
    client, fake = blocked
    response = post(client, ALLOW, body(M2))
    assert response.status_code == 200
    assert [r['result'] for r in response.get_json()['results']] == [
        'move', 'move',
    ]
    assert master_ids(client)[0] == ['phone', 'reject-all']
    assert comments(fake, 'r1') == ['phone', 'reject-all']
    assert comments(fake, 'r2') == ['phone', 'reject-all']
    assert [w[1].split(' ')[0].rsplit('/', 1)[1] for w in fake.writes] == [
        'move', 'move',
    ]


def test_a_disabled_rule_is_enabled_in_the_master_and_on_the_routers(ready):
    client, fake = ready
    for name in ('r1', 'r2'):
        disable(fake, name, 0)
    assert post(
        client, '/api/master/import',
        {'replace': True},
    ).status_code == 200
    response = post(client, ALLOW, body(M2))
    assert response.status_code == 200
    assert [r['result'] for r in response.get_json()['results']] == [
        'enable', 'enable',
    ]
    (phone, _) = master_ids(client)[1]['rules']
    assert phone['disabled'] is False
    assert all(
        json.loads(r)['disabled'] ==
        'false' for r in fake.acl['r1'][:1]
    )


def test_a_disabled_and_shadowed_rule_is_moved_and_enabled(blocked):
    client, fake = blocked
    for name in ('r1', 'r2'):
        disable(fake, name, 1)
    assert post(
        client, '/api/master/import',
        {'replace': True},
    ).status_code == 200
    response = post(client, ALLOW, body(M2))
    assert response.status_code == 200
    assert [r['result'] for r in response.get_json()['results']] == [
        'move_enable', 'move_enable',
    ]
    assert master_ids(client)[0] == ['phone', 'reject-all']
    assert master_ids(client)[1]['rules'][0]['disabled'] is False


def test_a_failing_router_is_502_and_the_master_keeps_the_rule(ready):
    client, fake = ready
    fake.fail_write_on = {'r2'}
    response = post(client, ALLOW, body())
    assert response.status_code == 502
    out = response.get_json()
    assert out['error'] == 'router error'
    assert out['results'][0]['result'] == 'add'
    assert out['results'][1] == {'device': 'r2', 'error': 'router error'}
    assert master_ids(client)[0] == ['phone', 'new', 'reject-all']
    assert master_ids(client)[1]['status'][
        master_ids(client)[1]['rules'][1]['id']
    ]['r2'] == {'state': 'missing'}


def test_an_unreachable_router_is_502_without_a_write_to_it(ready):
    client, fake = ready
    fake.down_on_read = {'r2'}
    response = post(client, ALLOW, body())
    assert response.status_code == 502
    assert [r['device'] for r in response.get_json()['results']] == [
        'r1', 'r2',
    ]
    assert [w[0] for w in fake.writes] == ['r1']


def test_a_router_that_ignores_the_move_is_not_verified(blocked):
    client, fake = blocked
    drop(fake, 'move')
    response = post(client, ALLOW, body(M2))
    assert response.status_code == 502
    assert [r['verified'] for r in response.get_json()['results']] == [
        False, False,
    ]


def test_a_master_mac_is_not_a_candidate(env):
    client, fake = env
    listed = client.get('/api/candidates', headers=AUTH).get_json()
    assert [c['mac'] for c in listed] == [MAC]
    lay_out(fake, [('owned', MAC, '', 'accept'), REJECT_ALL])
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.acl = {'r1': [rule('*1', '', 'private', 'reject')], 'r2': []}
    client.get('/api/candidates/refresh', headers=AUTH)
    assert client.get('/api/candidates', headers=AUTH).get_json() == []


DRIFT = [
    rule('*A', M2, '', 'accept', 'phone'),
    rule('*B', '', 'private', 'reject', 'reject-all'),
    rule('*C', '', 'guests', 'accept', 'guest-ok'),
]


def test_an_add_on_a_drifted_router_goes_before_the_earliest_later_rule(env):
    client, fake = env
    lay_out(
        fake, [PHONE, ('guest-ok', '', 'guests', 'accept'), REJECT_ALL],
        other=DRIFT,
    )
    assert post(client, '/api/master/import', {}).status_code == 200
    response = post(client, ALLOW, body())
    assert response.status_code == 200
    assert all(r['verified'] for r in response.get_json()['results'])
    assert comments(fake, 'r2') == ['phone', 'new', 'reject-all', 'guest-ok']


def test_an_existing_rule_behind_a_drifted_blocker_is_moved(env):
    client, fake = env
    lay_out(
        fake, [PHONE, ('guest-ok', '', 'guests', 'accept'), REJECT_ALL],
        other=DRIFT,
    )
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.acl['r2'] = [DRIFT[1], DRIFT[2], DRIFT[0]]
    response = post(client, ALLOW, body(M2))
    assert response.status_code == 200
    assert comments(fake, 'r2')[0] == 'phone'


def test_an_opposite_extra_on_a_router_makes_the_add_not_verified(ready):
    client, fake = ready
    fake.acl['r2'].insert(0, rule('*F1', M3, '', 'accept', 'extra'))
    response = post(client, REJECT, body())
    assert response.status_code == 502
    assert [r['verified'] for r in response.get_json()['results']] == [
        True, False,
    ]


def test_an_existing_reject_behind_the_catch_all_is_moved(env):
    client, fake = env
    lay_out(fake, [PHONE, ('no', M3, '', 'reject'), REJECT_ALL])
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.acl['r2'] = [fake.acl['r2'][0], fake.acl['r2'][2], fake.acl['r2'][1]]
    fake.writes.clear()
    response = post(client, REJECT, body())
    assert response.status_code == 200
    assert [r['result'] for r in response.get_json()['results']] == [
        'exists', 'move',
    ]
    assert comments(fake, 'r2') == ['phone', 'no', 'reject-all']


def test_an_interface_specific_extra_makes_the_allow_not_verified(ready):
    client, fake = ready
    fake.acl['r2'].insert(0, rule('*F1', M3, 'private', 'reject', 'extra'))
    response = post(client, ALLOW, body())
    assert response.status_code == 502
    assert [r['verified'] for r in response.get_json()['results']] == [
        True, False,
    ]


def test_an_existing_reject_behind_an_interface_accept_is_moved(env):
    client, fake = env
    lay_out(
        fake, [('guest-ok', '', 'guests', 'accept'), ('no', M3, '', 'reject')],
    )
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.writes.clear()
    response = post(client, REJECT, body())
    assert response.status_code == 200
    assert [r['result'] for r in response.get_json()['results']] == [
        'move', 'move',
    ]
    assert comments(fake, 'r1') == ['no', 'guest-ok']
    assert comments(fake, 'r2') == ['no', 'guest-ok']
    assert master_ids(client)[0] == ['no', 'guest-ok']


def test_a_move_the_router_ignores_is_not_verified(env):
    client, fake = env
    lay_out(
        fake, [PHONE, ('guest-ok', '', 'guests', 'accept'), REJECT_ALL],
        other=DRIFT,
    )
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.acl['r2'] = [DRIFT[1], DRIFT[2], DRIFT[0]]
    drop(fake, 'move')
    response = post(client, ALLOW, body(M2))
    assert response.status_code == 502
    assert [r['verified'] for r in response.get_json()['results']] == [
        True, False,
    ]


def test_move_and_enable_are_one_exec_per_router(blocked):
    client, fake = blocked
    for name in ('r1', 'r2'):
        disable(fake, name, 1)
    assert post(
        client, '/api/master/import', {'replace': True},
    ).status_code == 200
    fake.events.clear()
    r = post(client, ALLOW, body(M2))
    assert r.status_code == 200
    assert [x['result'] for x in r.get_json()['results']] == [
        'move_enable', 'move_enable',
    ]
    assert len(fake.writes) == 4
    assert [n for e, n in fake.events if e == 'write'] == ['r1', 'r2']
