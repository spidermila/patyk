"""Master rule CRUD: store first, push to every device, verify by refetch."""
import json
import sqlite3

import pytest
from backend_libs.lastused import FIELDS
from conftest import AUTH
from conftest import post
from conftest import row

M1, M2, M3 = ('02:00:00:00:00:01', '02:00:00:00:00:02', '02:00:00:00:00:03')
RULE = '/api/master/rule'
CAPS = '/caps-man/access-list'
WIFI = '/interface/wifi/access-list'


def device_rows(ids):
    return [
        row(
            **{
                '.id': ids[0], 'action': 'accept', 'interface': 'private',
                'mac-address': M1, 'comment': 'phone',
            },
        ),
        row(**{'.id': ids[1], 'action': 'reject', 'interface': 'private'}),
    ]


@pytest.fixture
def ready(env):
    """Master imported from two identical routers, write log cleared."""
    client, fake = env
    fake.acl = {
        'r1': device_rows(('*1', '*2')),
        'r2': device_rows(('*A', '*B')),
    }
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.writes.clear()
    fake.read_attempts.clear()
    return client, fake


def master(client):
    """GET /api/master without the last-used fields, which these tests are
    not about (test_lastused_api.py covers them)."""
    body = client.get('/api/master', headers=AUTH).get_json()
    for per_device in body['status'].values():
        for state in per_device.values():
            for field in FIELDS:
                state.pop(field, None)
    return body


def history(client):
    return client.get('/api/history', headers=AUTH).get_json()


def device(fake, name):
    return [json.loads(r) for r in fake.acl[name]]


def new_body(**kw):
    return {
        'mac': M2, 'interface': 'guests', 'action': 'accept',
        'comment': 'tv', **kw,
    }


def create(client, **kw):
    return post(client, RULE, new_body(**kw))


def keys(client):
    return [
        (r['mac'], r['interface'], r['action'])
        for r in master(client)['rules']
    ]


def rule_id(client, mac):
    return next(r['id'] for r in master(client)['rules'] if r['mac'] == mac)


def test_create_stores_the_rule_and_adds_it_on_every_device(ready):
    client, fake = ready
    r = create(client)
    assert r.status_code == 200
    body = r.get_json()
    assert body['success'] is True
    assert body['results'] == [
        {'device': 'r1', 'result': 'added', 'verified': True},
        {'device': 'r2', 'result': 'added', 'verified': True},
    ]
    assert body['rule']['comment'] == 'tv'
    assert len(body['rule']['id']) == 32
    assert fake.writes == [
        (
            'r1', f'{CAPS}/add mac-address={M2} interface=guests '
            'action=accept comment="tv" place-before=*2',
        ),
        (
            'r2', f'{WIFI}/add mac-address={M2} interface=guests '
            'action=accept comment="tv" place-before=*B',
        ),
    ]
    assert keys(client) == [
        (M1, 'private', 'accept'), (M2, 'guests', 'accept'),
        ('', 'private', 'reject'),
    ]
    assert master(client)['status'][body['rule']['id']] == {
        'r1': {'state': 'in_sync'}, 'r2': {'state': 'in_sync'},
    }


def test_create_with_an_empty_mac_goes_after_specific_rules(ready):
    client, fake = ready
    r = create(client, mac='', interface='', action='reject', comment='')
    assert r.status_code == 200
    assert keys(client)[-1] == ('', '', 'reject')
    assert fake.writes[0][1] == f'{CAPS}/add action=reject comment=""'
    assert [r['.id'] for r in device(fake, 'r1')][:2] == ['*1', '*2']


def test_create_disabled_and_the_snapshot_holds_the_previous_state(ready):
    client, fake = ready
    before = len(history(client))
    assert create(client, disabled=True).status_code == 200
    assert master(client)['rules'][1]['disabled'] is True
    assert 'disabled=yes' in fake.writes[0][1]
    assert device(fake, 'r1')[1]['disabled'] == 'true'
    snaps = history(client)
    assert len(snaps) == before + 1
    assert snaps[0]['master'] == 2
    assert snaps[0]['counts'] == {'r1': 2, 'r2': 2}


@pytest.mark.parametrize(
    ('change', 'field'), [
        ({'mac': 'nope'}, 'mac'),
        ({'mac': 5}, 'mac'),
        ({'interface': 'a b'}, 'interface'),
        ({'action': 'maybe'}, 'action'),
        ({'comment': 'x' * 201}, 'comment'),
        ({'comment': 'bad\nline'}, 'comment'),
        ({'comment': None}, 'comment'),
        ({'disabled': 'yes'}, 'disabled'),
        ({'disabled': 1}, 'disabled'),
    ],
)
def test_create_validation_is_400_with_field_and_touches_nothing(
    ready, change, field,
):
    client, fake = ready
    snaps = len(history(client))
    r = create(client, **change)
    assert r.status_code == 400
    assert r.get_json()['field'] == field
    assert (fake.writes, fake.read_attempts) == ([], [])
    assert len(master(client)['rules']) == 2
    assert len(history(client)) == snaps


@pytest.mark.parametrize('missing', ['mac', 'interface', 'action', 'comment'])
def test_create_needs_every_field(ready, missing):
    client, _ = ready
    body = new_body()
    del body[missing]
    r = post(client, RULE, body)
    assert r.status_code == 400
    assert r.get_json()['field'] == missing


def test_create_with_an_existing_key_is_409_and_calls_no_router(ready):
    client, fake = ready
    r = create(client, mac=M1, interface='private', comment='other')
    assert r.status_code == 409
    assert 'MAC, interface and action already exists' in r.get_json()['error']
    assert (fake.writes, fake.read_attempts) == ([], [])
    assert len(master(client)['rules']) == 2


def test_create_with_the_opposite_action_is_allowed(ready):
    client, _ = ready
    assert create(
        client, mac=M1, interface='private', action='reject',
    ).status_code == 200


@pytest.mark.parametrize(
    ('url', 'body'), [
        (RULE, new_body()),
        (f'{RULE}/update', {'id': 'x'}),
        (f'{RULE}/delete', {'id': 'x'}),
        (f'{RULE}/enable', {'id': 'x'}),
        (f'{RULE}/disable', {'id': 'x'}),
    ],
)
def test_every_write_is_409_while_the_master_is_uninitialised(env, url, body):
    client, fake = env
    r = post(client, url, body)
    assert r.status_code == 409
    assert r.get_json()['error'] == 'master not initialised'
    assert fake.writes == []


def test_write_routes_need_auth(ready):
    client, _ = ready
    assert client.post(RULE, json=new_body()).status_code == 401


def test_partial_failure_keeps_the_master_and_reports_each_device(ready):
    client, fake = ready
    fake.down_on_write = {'r2'}
    r = create(client)
    assert r.status_code == 502
    body = r.get_json()
    assert body['success'] is False
    assert body['results'] == [
        {'device': 'r1', 'result': 'added', 'verified': True},
        {'device': 'r2', 'error': 'router error'},
    ]
    assert len(master(client)['rules']) == 3
    state = master(client)['status'][body['rule']['id']]
    assert state == {
        'r1': {'state': 'in_sync'}, 'r2': {'state': 'missing'},
    }
    assert 'secret' not in r.get_data(as_text=True)


def test_a_device_that_is_down_for_reading_is_skipped_and_unknown(ready):
    client, fake = ready
    fake.down_on_read = {'r1'}
    r = create(client)
    assert r.status_code == 502
    assert r.get_json()['results'] == [
        {'device': 'r1', 'error': 'router error'},
        {'device': 'r2', 'result': 'added', 'verified': True},
    ]
    assert [w[0] for w in fake.writes] == ['r2']
    body = master(client)
    assert body['errors'] == {'r1': 'router error'}
    assert body['status'][r.get_json()['rule']['id']]['r1'] == {
        'state': 'unknown',
    }
    assert body['extra']['r1'] == []


def test_a_storage_error_is_502_and_nothing_is_pushed(ready, mod, monkeypatch):
    client, fake = ready

    def boom(*a):
        raise sqlite3.OperationalError('disk full')
    monkeypatch.setattr(mod.master, 'save', boom)
    r = create(client)
    assert (r.status_code, r.get_json()['error']) == (502, 'storage error')
    assert fake.writes == []
    assert len(master(client)['rules']) == 2


def test_a_write_that_cannot_be_verified_is_502(ready):
    client, fake = ready
    fake.down_on_read_after_write = True
    r = create(client)
    assert r.status_code == 502
    assert [x['verified'] for x in r.get_json()['results']] == [False, False]
    assert len(master(client)['rules']) == 3


def test_a_write_the_router_refuses_is_a_device_error(ready):
    client, fake = ready
    fake.fail_write_on = {'r2'}
    r = create(client)
    assert r.status_code == 502
    assert r.get_json()['results'][1] == {
        'device': 'r2', 'error': 'router error',
    }


def test_update_pushes_only_the_changed_field(ready):
    client, fake = ready
    r = post(
        client, f'{RULE}/update',
        {'id': rule_id(client, M1), 'comment': 'new phone'},
    )
    assert r.status_code == 200
    assert fake.writes == [
        ('r1', f'{CAPS}/set *1 comment="new phone"'),
        ('r2', f'{WIFI}/set *A comment="new phone"'),
    ]
    assert master(client)['rules'][0]['comment'] == 'new phone'
    assert [x['verified'] for x in r.get_json()['results']] == [True, True]


def test_update_can_change_the_key_and_the_old_device_rule_follows(ready):
    client, fake = ready
    r = post(
        client, f'{RULE}/update',
        {'id': rule_id(client, M1), 'interface': 'guests', 'action': 'reject'},
    )
    assert r.status_code == 200
    assert fake.writes[0] == (
        'r1', f'{CAPS}/set *1 interface=guests action=reject',
    )
    assert master(client)['rules'][0]['interface'] == 'guests'
    assert keys(client)[0] == (M1, 'guests', 'reject')
    assert device(fake, 'r1')[0]['interface'] == 'guests'


def test_update_makes_a_differing_device_rule_match_the_master(ready):
    client, fake = ready
    fake.acl['r2'] = [
        row(
            **{
                '.id': '*A', 'action': 'accept', 'interface': 'private',
                'mac-address': M1, 'comment': 'drifted', 'disabled': 'true',
            },
        ), fake.acl['r2'][1],
    ]
    r = post(
        client, f'{RULE}/update',
        {'id': rule_id(client, M1), 'interface': 'guests'},
    )
    assert r.status_code == 200
    assert [w for w in fake.writes if w[0] == 'r2'] == [
        (
            'r2', f'{WIFI}/set *A interface=guests comment="phone" '
            'disabled=no',
        ),
    ]
    assert r.get_json()['results'][1]['verified'] is True
    assert device(fake, 'r2')[0]['comment'] == 'phone'


def test_saving_an_unchanged_rule_repushes_it_to_a_device_not_in_sync(ready):
    client, fake = ready
    fake.down_on_write = {'r2'}
    assert create(client).status_code == 502
    fake.down_on_write = set()
    rid = rule_id(client, M2)
    fake.writes.clear()
    r = post(client, f'{RULE}/update', {'id': rid, **new_body()})
    assert r.status_code == 200
    assert r.get_json()['results'] == [
        {'device': 'r1', 'result': 'unchanged', 'verified': True},
        {'device': 'r2', 'result': 'added', 'verified': True},
    ]
    assert [w[0] for w in fake.writes] == ['r2']
    assert master(client)['status'][rid]['r2'] == {'state': 'in_sync'}


def test_update_with_nothing_new_writes_nothing_to_synced_routers(ready):
    client, fake = ready
    r = post(
        client, f'{RULE}/update',
        {'id': rule_id(client, M1), 'comment': 'phone', 'mac': M1},
    )
    assert r.status_code == 200
    assert [x['result'] for x in r.get_json()['results']] == ['unchanged'] * 2
    assert (fake.writes, fake.read_attempts) == ([], ['r1', 'r2'])


def test_update_adds_the_rule_to_a_device_that_lacks_it(ready):
    client, fake = ready
    fake.acl['r2'] = [fake.acl['r2'][1]]
    r = post(
        client, f'{RULE}/update',
        {'id': rule_id(client, M1), 'comment': 'new'},
    )
    assert r.status_code == 200
    assert r.get_json()['results'][1] == {
        'device': 'r2', 'result': 'added', 'verified': True,
    }
    assert fake.writes[1] == (
        'r2', f'{WIFI}/add mac-address={M1} interface=private action=accept '
        'comment="new" place-before=*B',
    )


@pytest.mark.parametrize(
    ('change', 'field'), [
        ({'mac': ''}, 'mac'),
        ({'interface': ''}, 'interface'),
        ({'action': 'x'}, 'action'),
        ({'comment': 'a\x00b'}, 'comment'),
        ({'disabled': 'no'}, 'disabled'),
    ],
)
def test_update_validation_is_400_and_touches_nothing(ready, change, field):
    client, fake = ready
    r = post(client, f'{RULE}/update', {'id': rule_id(client, M1), **change})
    assert r.status_code == 400
    assert r.get_json()['field'] == field
    assert (fake.writes, fake.read_attempts) == ([], [])


def test_update_may_empty_the_comment(ready):
    client, fake = ready
    r = post(
        client, f'{RULE}/update', {'id': rule_id(client, M1), 'comment': ''},
    )
    assert r.status_code == 200
    assert fake.writes[0][1] == f'{CAPS}/set *1 comment=""'


def test_an_empty_mac_that_stays_empty_is_not_a_clear(ready):
    client, _ = ready
    catch_all = rule_id(client, '')
    r = post(client, f'{RULE}/update', {'id': catch_all, 'mac': ''})
    assert r.status_code == 200


@pytest.mark.parametrize(
    'url', ['update', 'delete', 'enable', 'disable'],
)
@pytest.mark.parametrize('rid', ['nope', None, 5, ['x']])
def test_unknown_id_is_404_and_calls_no_router(ready, url, rid):
    client, fake = ready
    r = post(client, f'{RULE}/{url}', {'id': rid})
    assert r.status_code == 404
    assert (fake.writes, fake.read_attempts) == ([], [])


def test_update_into_an_existing_key_is_409(ready):
    client, fake = ready
    assert create(client).status_code == 200
    fake.writes.clear()
    r = post(
        client, f'{RULE}/update',
        {'id': rule_id(client, M2), 'mac': M1, 'interface': 'private'},
    )
    assert r.status_code == 409
    assert 'MAC, interface and action already exists' in r.get_json()['error']
    assert fake.writes == []
    assert (M2, 'guests', 'accept') in keys(client)


def test_delete_removes_only_the_rules_with_that_key(ready):
    client, fake = ready
    fake.acl['r1'].insert(1, device_rows(('*7', '*8'))[0].replace(M1, M2))
    r = post(client, f'{RULE}/delete', {'id': rule_id(client, M1)})
    assert r.status_code == 200
    assert fake.writes == [
        ('r1', f'{CAPS}/remove *1'), ('r2', f'{WIFI}/remove *A'),
    ]
    assert keys(client) == [('', 'private', 'reject')]
    assert [x['.id'] for x in device(fake, 'r1')] == ['*7', '*2']
    assert [x['verified'] for x in r.get_json()['results']] == [True, True]
    assert r.get_json()['rule'] is None


def test_delete_removes_every_duplicate_and_skips_a_clean_device(ready):
    client, fake = ready
    fake.acl['r1'].append(fake.acl['r1'][0].replace('"*1"', '"*3"'))
    fake.acl['r2'] = [fake.acl['r2'][1]]
    r = post(client, f'{RULE}/delete', {'id': rule_id(client, M1)})
    assert r.status_code == 200
    assert fake.writes == [
        ('r1', f'{CAPS}/remove *1'), ('r1', f'{CAPS}/remove *3'),
    ]
    assert r.get_json()['results'] == [
        {'device': 'r1', 'result': 'removed', 'verified': True},
        {'device': 'r2', 'result': 'unchanged', 'verified': True},
    ]


def test_delete_on_a_failing_device_keeps_the_master_change(ready):
    client, fake = ready
    fake.fail_cmd = 'remove *A'
    r = post(client, f'{RULE}/delete', {'id': rule_id(client, M1)})
    assert r.status_code == 502
    assert len(master(client)['rules']) == 1
    assert master(client)['extra']['r2'][0]['id'] == '*A'


def test_disable_and_enable_set_the_flag_on_every_device(ready):
    client, fake = ready
    rid = rule_id(client, M1)
    assert post(client, f'{RULE}/disable', {'id': rid}).status_code == 200
    assert fake.writes == [
        ('r1', f'{CAPS}/set *1 disabled=yes'),
        ('r2', f'{WIFI}/set *A disabled=yes'),
    ]
    assert master(client)['rules'][0]['disabled'] is True
    fake.writes.clear()
    assert post(client, f'{RULE}/enable', {'id': rid}).status_code == 200
    assert fake.writes[0][1] == f'{CAPS}/set *1 disabled=no'
    assert master(client)['rules'][0]['disabled'] is False


def test_enable_of_an_enabled_rule_writes_nothing_to_the_routers(ready):
    client, fake = ready
    r = post(client, f'{RULE}/enable', {'id': rule_id(client, M1)})
    assert r.status_code == 200
    assert (fake.writes, fake.read_attempts) == ([], ['r1', 'r2'])
    assert r.get_json()['results'][0]['result'] == 'unchanged'


def test_every_crud_emits_master_update_with_status(ready, mod, monkeypatch):
    client, _ = ready
    emitted = []
    monkeypatch.setattr(
        mod.socketio, 'emit', lambda *a, **k: emitted.append(a),
    )
    create(client)
    event = [a for a in emitted if a[0] == 'master_update'][-1]
    assert len(event[1]['rules']) == 3
    assert set(event[1]['status']) == {r['id'] for r in event[1]['rules']}


def import_long_comment(client, fake):
    fake.acl['r1'] = [
        row(**{'.id': '*1', 'comment': 'x' * 250, 'mac-address': M1}),
    ]
    fake.acl['r2'] = []
    assert post(client, '/api/master/import', {}).status_code == 200
    fake.writes.clear()
    return rule_id(client, M1)


def test_imported_router_comment_does_not_block_create_or_update(env):
    client, fake = env
    rid = import_long_comment(client, fake)
    assert create(client).status_code == 200
    r = post(client, f'{RULE}/update', {'id': rid, 'action': 'reject'})
    assert r.status_code == 200
    assert master(client)['rules'][0]['comment'] == 'x' * 250


@pytest.mark.parametrize('op', ['disable', 'enable', 'delete'])
def test_imported_router_comment_does_not_block_toggle_or_delete(env, op):
    client, fake = env
    rid = import_long_comment(client, fake)
    assert post(client, f'{RULE}/{op}', {'id': rid}).status_code == 200


def test_a_submitted_long_comment_is_still_400_beside_an_imported_one(env):
    client, fake = env
    rid = import_long_comment(client, fake)
    r = post(client, f'{RULE}/update', {'id': rid, 'comment': 'x' * 201})
    assert (r.status_code, r.get_json()['field']) == (400, 'comment')
    assert fake.writes == []


def test_interface_any_is_stored_empty_and_never_duplicates(ready):
    client, fake = ready
    r = create(client, interface='any', mac=M3)
    assert r.status_code == 200
    rid = r.get_json()['rule']['id']
    assert r.get_json()['rule']['interface'] == ''
    assert master(client)['status'][rid]['r1'] == {'state': 'in_sync'}
    assert 'interface' not in fake.writes[0][1]
    fake.writes.clear()
    r = post(
        client, f'{RULE}/update',
        {'id': rid, 'comment': 'again', 'interface': 'any'},
    )
    assert r.status_code == 200
    assert fake.writes[0][1] == f'{CAPS}/set *3E8 comment="again"'
    assert sum(x.get('mac-address') == M3 for x in device(fake, 'r1')) == 1
    assert post(client, f'{RULE}/disable', {'id': rid}).status_code == 200
    assert sum(x.get('mac-address') == M3 for x in device(fake, 'r1')) == 1
    assert device(fake, 'r1')[1]['disabled'] == 'true'
    r = post(client, f'{RULE}/delete', {'id': rid})
    assert r.status_code == 200
    assert not [x for x in device(fake, 'r1') if x.get('mac-address') == M3]
    assert not [x for x in device(fake, 'r2') if x.get('mac-address') == M3]


def test_a_device_whose_push_failed_half_way_is_refetched(ready):
    client, fake = ready
    fake.acl['r1'].append(fake.acl['r1'][0].replace('"*1"', '"*3"'))
    fake.fail_cmd = 'remove *3'
    r = post(client, f'{RULE}/delete', {'id': rule_id(client, M1)})
    assert r.status_code == 502
    assert r.get_json()['results'][0] == {
        'device': 'r1', 'error': 'router error',
    }
    assert [x['id'] for x in master(client)['extra']['r1']] == ['*3']


def test_changing_a_key_onto_a_device_extra_adopts_it(ready):
    client, fake = ready
    fake.acl['r1'].append(
        row(
            **{
                '.id': '*9', 'action': 'accept', 'interface': 'guests',
                'mac-address': M1, 'comment': 'phone',
            },
        ),
    )
    client.get('/api/candidates/refresh', headers=AUTH)
    rid = rule_id(client, M1)
    r = post(client, f'{RULE}/update', {'id': rid, 'interface': 'guests'})
    assert r.status_code == 200
    assert r.get_json()['results'][0] == {
        'device': 'r1', 'result': 'updated', 'verified': True,
    }
    assert [(x['.id'], x['interface']) for x in device(fake, 'r1')] == [
        ('*2', 'private'), ('*9', 'guests'),
    ]
    assert master(client)['status'][rid]['r1'] == {'state': 'in_sync'}
    assert master(client)['extra']['r1'] == []


def test_a_mac_less_rule_is_added_before_its_successor_on_the_device(ready):
    client, fake = ready
    r = create(client, mac='', interface='guests', comment='g')
    assert r.status_code == 200
    assert fake.writes[0] == (
        'r1', f'{CAPS}/add interface=guests action=accept comment="g" '
        'place-before=*2',
    )
    assert [x['.id'] for x in device(fake, 'r1')][-1] == '*2'


def test_candidates_refresh_emits_master_update(ready, mod, monkeypatch):
    client, _ = ready
    emitted = []
    monkeypatch.setattr(
        mod.socketio, 'emit', lambda *a, **k: emitted.append(a[0]),
    )
    client.get('/api/candidates/refresh', headers=AUTH)
    assert 'master_update' in emitted


def test_status_lists_differs_missing_and_extra_per_device(ready):
    client, fake = ready
    fake.acl['r1'][0] = row(
        **{
            '.id': '*1', 'action': 'accept', 'interface': 'private',
            'mac-address': M1, 'comment': 'other',
        },
    )
    fake.acl['r2'] = [
        fake.acl['r2'][0], row(**{'.id': '*C', 'mac-address': M3}),
    ]
    client.get('/api/candidates/refresh', headers=AUTH)
    body = master(client)
    first, catch_all = body['rules'][0]['id'], body['rules'][1]['id']
    assert body['status'][first] == {
        'r1': {'state': 'differs', 'fields': ['comment']},
        'r2': {'state': 'in_sync'},
    }
    assert body['status'][catch_all]['r2'] == {'state': 'missing'}
    assert [r['id'] for r in body['extra']['r2']] == ['*C']
    assert body['extra']['r1'] == []


def test_check_has_a_master_entry_that_evaluates_the_master(ready):
    client, _ = ready
    r = post(client, '/api/acl/check', {'mac': M1, 'interface': 'private'})
    results = r.get_json()['results']
    assert [x['device'] for x in results] == ['r1', 'r2', 'master']
    entry = results[2]
    assert entry['verdict'] == 'accept'
    assert entry['rule']['id'] == rule_id(client, M1)
    assert entry['rule']['number'] == 0
    other = post(
        client, '/api/acl/check', {'mac': M3, 'interface': 'private'},
    ).get_json()['results'][2]
    assert other['verdict'] == 'reject'
    assert other['rule']['number'] == 1


def test_check_has_no_master_entry_before_the_import(env):
    client, _ = env
    r = post(client, '/api/acl/check', {'mac': M1, 'interface': 'private'})
    assert [x['device'] for x in r.get_json()['results']] == ['r1', 'r2']


def test_interfaces_include_the_master(ready):
    client, fake = ready
    fake.fail_writes = True
    assert create(client, interface='iot').status_code == 502
    ifs = client.get('/api/acl/interfaces', headers=AUTH).get_json()
    assert ifs == ['iot', 'private']


def test_retrying_a_failed_key_change_removes_the_old_rule(ready):
    client, fake = ready
    rid = rule_id(client, M1)
    fake.down_on_read = {'r2'}
    r = post(client, f'{RULE}/update', {'id': rid, 'action': 'reject'})
    assert r.status_code == 502
    fake.down_on_read = set()
    previous = {'mac': M1, 'interface': 'private', 'action': 'accept'}
    r = post(
        client, f'{RULE}/update',
        {'id': rid, 'action': 'reject', 'previous_key': previous},
    )
    assert r.status_code == 200
    assert [x['verified'] for x in r.get_json()['results']] == [True, True]
    assert [
        (x['mac-address'], x['action']) for x in device(fake, 'r2')
        if x.get('mac-address')
    ] == [(M1, 'reject')]
    verdicts = post(
        client, '/api/acl/check', {'mac': M1, 'interface': 'private'},
    ).get_json()
    assert {x['verdict'] for x in verdicts['results']} == {'reject'}


def test_a_retry_that_leaves_the_old_rule_behind_is_not_verified(
    ready, mod, monkeypatch,
):
    client, fake = ready
    rid = rule_id(client, M1)
    fake.down_on_read = {'r2'}
    post(client, f'{RULE}/update', {'id': rid, 'action': 'reject'})
    fake.down_on_read = set()
    fake.acl['r2'].insert(
        1, row(
            **{
                '.id': '*C', 'action': 'reject', 'interface': 'private',
                'mac-address': M1, 'comment': 'phone',
            },
        ),
    )
    execute = mod.Device.execute
    monkeypatch.setattr(
        mod.Device, 'execute',
        lambda self, ops: execute(
            self, [op for op in ops if op['op'] != 'remove'],
        ),
    )
    r = post(
        client, f'{RULE}/update', {
            'id': rid, 'action': 'reject', 'previous_key': {
                'mac': M1, 'interface': 'private', 'action': 'accept',
            },
        },
    )
    assert r.status_code == 502
    assert [x['verified'] for x in r.get_json()['results']] == [True, False]


@pytest.mark.parametrize(
    'previous', [
        'x', ['mac', 'interface', 'action'], {'mac': M1}, {
            'mac': 'zz', 'interface': '', 'action': 'accept',
        },
        {'mac': '', 'interface': 'private', 'action': 'reject'},
    ],
)
def test_update_rejects_a_previous_key_that_is_invalid_or_in_use(
    ready, previous,
):
    client, fake = ready
    r = post(
        client, f'{RULE}/update',
        {'id': rule_id(client, M1), 'comment': 'x', 'previous_key': previous},
    )
    assert r.status_code == 400
    assert r.get_json()['field'] == 'previous_key'
    assert fake.writes == []


@pytest.mark.parametrize('retyped', [False, True])
def test_a_key_change_after_a_failed_save_that_kept_the_key_is_200(
    ready, retyped,
):
    client, fake = ready
    rid = rule_id(client, M1)
    fake.down_on_read = {'r2'}
    assert post(
        client, f'{RULE}/update', {'id': rid, 'comment': 'x'},
    ).status_code == 502
    fake.down_on_read = set()
    own = M1.lower() if retyped else M1
    r = post(
        client, f'{RULE}/update', {
            'id': rid, 'action': 'reject', 'previous_key': {
                'mac': own, 'interface': 'private', 'action': 'accept',
            },
        },
    )
    assert r.status_code == 200
    assert [x['verified'] for x in r.get_json()['results']] == [True, True]
    for name in ('r1', 'r2'):
        assert [
            (x['mac-address'], x['action']) for x in device(fake, name)
            if x.get('mac-address')
        ] == [(M1, 'reject')]


def test_a_key_change_after_a_failed_create_is_200(ready):
    client, fake = ready
    fake.down_on_read = {'r2'}
    assert create(client, mac=M2).status_code == 502
    fake.down_on_read = set()
    r = post(
        client, f'{RULE}/update', {
            'id': rule_id(client, M2), 'mac': M3, 'previous_key': {
                'mac': M2, 'interface': 'guests', 'action': 'accept',
            },
        },
    )
    assert r.status_code == 200
    assert [x['verified'] for x in r.get_json()['results']] == [True, True]


def test_a_previous_key_equal_to_the_new_key_is_ignored(ready):
    client, _ = ready
    r = post(
        client, f'{RULE}/update', {
            'id': rule_id(client, M1), 'action': 'reject', 'previous_key': {
                'mac': M1, 'interface': 'private', 'action': 'reject',
            },
        },
    )
    assert r.status_code == 200
    assert [x['verified'] for x in r.get_json()['results']] == [True, True]


def test_a_second_key_change_after_a_half_failed_adopt_leaves_one_rule(ready):
    client, fake = ready
    fake.acl['r2'].append(
        row(
            **{
                '.id': '*7', 'action': 'accept', 'interface': 'guests',
                'mac-address': M1, 'comment': 'phone',
            },
        ),
    )
    rid = rule_id(client, M1)
    fake.fail_cmd = 'remove'
    assert post(
        client, f'{RULE}/update', {'id': rid, 'interface': 'guests'},
    ).status_code == 502
    fake.fail_cmd = ''
    r = post(
        client, f'{RULE}/update', {
            'id': rid, 'interface': 'iot', 'previous_key': {
                'mac': M1, 'interface': 'private', 'action': 'accept',
            },
        },
    )
    assert r.status_code == 200
    assert [x['verified'] for x in r.get_json()['results']] == [True, True]
    assert [
        x['interface'] for x in device(fake, 'r2') if x.get('mac-address')
    ] == ['iot']
    assert master(client)['status'][rid]['r2'] == {'state': 'in_sync'}


def test_a_resave_of_an_unchanged_rule_stores_no_snapshot(ready):
    client, fake = ready
    before = len(history(client))
    r = post(
        client, f'{RULE}/update', {'id': rule_id(client, M1), 'mac': M1},
    )
    assert r.status_code == 200
    assert (len(history(client)), fake.writes) == (before, [])
    fake.acl['r2'] = [fake.acl['r2'][1]]
    r = post(
        client, f'{RULE}/update', {'id': rule_id(client, M1), 'mac': M1},
    )
    assert r.get_json()['results'][1]['result'] == 'added'
    assert len(history(client)) == before + 1


def test_a_key_change_onto_an_extra_that_matches_changes_nothing_else(ready):
    client, fake = ready
    extra = row(
        **{
            '.id': '*9', 'action': 'accept', 'interface': 'guests',
            'mac-address': M1, 'comment': 'phone',
        },
    )
    fake.acl['r1'].append(extra)
    fake.acl['r2'] = [fake.acl['r2'][1], extra]
    client.get('/api/candidates/refresh', headers=AUTH)
    r = post(
        client, f'{RULE}/update',
        {'id': rule_id(client, M1), 'interface': 'guests'},
    )
    assert r.status_code == 200
    assert [x['result'] for x in r.get_json()['results']] == [
        'updated', 'unchanged',
    ]


def test_a_key_change_that_removes_and_sets_is_one_exec_per_router(ready):
    client, fake = ready
    for name in ('r1', 'r2'):
        copy = {**json.loads(fake.acl[name][0]), '.id': '*D'}
        fake.acl[name].insert(1, json.dumps(copy))
    fake.events.clear()
    r = post(
        client, f'{RULE}/update',
        {'id': rule_id(client, M1), 'action': 'reject'},
    )
    assert r.status_code == 200
    assert [w[1].split(' ')[0].rsplit('/', 1)[1] for w in fake.writes] == [
        'remove', 'set', 'remove', 'set',
    ]
    assert [n for e, n in fake.events if e == 'write'] == ['r1', 'r2']
