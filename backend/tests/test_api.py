"""HTTP-level tests of backend.py against a fake router (Device.run)."""
import base64
import json
import pathlib

import pytest
from conftest import AUTH
from conftest import CONFIG
from conftest import load_backend
from conftest import MAC
from conftest import post
from conftest import row


def test_auth_required_but_healthcheck_open(env):
    client, _ = env
    assert client.get('/api/acl').status_code == 401
    assert client.get('/healthcheck').status_code == 200
    assert client.get(
        '/api/acl', headers={'Authorization': 'Basic ' + 'dTp4'},
    ).status_code == 401
    assert client.get('/api/acl', headers=AUTH).status_code == 200


def test_candidate_listed_then_allow_adds_on_all_devices(env):
    client, fake = env
    cands = client.get('/api/candidates', headers=AUTH).get_json()
    assert [c['mac'] for c in cands] == [MAC]
    r = post(client, '/api/candidate/allow', {'mac': MAC, 'comment': 'x'})
    assert r.status_code == 200
    assert [w[0] for w in fake.writes] == ['r1', 'r2']
    assert all('place-before=' in w[1] for w in fake.writes)


def test_allow_conflicts_with_enabled_reject_and_writes_nothing(env):
    client, fake = env
    fake.acl['r2'].append(
        row(**{'.id': '*A', 'action': 'reject', 'mac-address': MAC}),
    )
    r = post(client, '/api/candidate/allow', {'mac': MAC, 'comment': 'x'})
    assert r.status_code == 409
    assert fake.writes == []


def test_router_write_error_gives_502(env):
    client, fake = env
    fake.fail_writes = True
    r = post(client, '/api/acl/disable', {'device': 'r1', 'id': '*1'})
    assert r.status_code == 502
    rule = client.get('/api/acl/rule/r1/*1', headers=AUTH).get_json()
    assert rule['disabled'] is False


def test_invalid_input_makes_no_router_call(env):
    client, fake = env
    assert post(
        client, '/api/candidate/allow',
        {'mac': 'xyz', 'comment': 'x'},
    ).status_code == 400
    assert post(
        client, '/api/candidate/allow',
        {'mac': MAC, 'comment': ''},
    ).status_code == 400
    assert post(
        client, '/api/acl/rule/update',
        {'device': 'r1', 'id': '*1', 'action': 'foo'},
    ).status_code == 400
    assert fake.writes == []


def test_unknown_rule_is_404_for_get_and_writes(env):
    client, fake = env
    assert client.get(
        '/api/acl/rule/r1/*77', headers=AUTH,
    ).status_code == 404
    assert post(
        client, '/api/acl/enable',
        {'device': 'r9', 'id': '*1'},
    ).status_code == 404
    assert fake.writes == []


def test_same_id_on_two_devices_is_distinguishable(env):
    client, fake = env
    fake.acl['r2'] = fake.acl['r1']
    rules = client.get('/api/candidates/refresh', headers=AUTH)
    rules = client.get('/api/acl', headers=AUTH).get_json()
    assert sorted((r['device'], r['id']) for r in rules) == [
        ('r1', '*1'), ('r2', '*1'),
    ]


def test_repeated_refresh_keeps_candidate_count(env):
    client, _ = env
    for _ in range(10):
        r = client.get('/api/candidates/refresh', headers=AUTH)
    assert len(r.get_json()) == 1


def test_enable_with_router_down_is_502_json(env):
    client, fake = env
    fake.down_on_write = {'r1'}
    r = post(client, '/api/acl/enable', {'device': 'r1', 'id': '*1'})
    assert r.status_code == 502
    assert r.get_json() == {'success': False, 'error': 'router error'}
    log = (pathlib.Path('logs') / 'patyk.log').read_text()
    assert 'ops 1-1 of 1 not sent' in log


def test_allow_partial_write_reports_per_device_and_emits(env, monkeypatch):
    client, fake = env
    fake.down_on_write = {'r2'}
    backend = client.application.view_functions['candidate_allow'].__globals__
    emitted = []
    monkeypatch.setattr(
        backend['socketio'], 'emit', lambda *a, **k: emitted.append(a[0]),
    )
    r = post(client, '/api/candidate/allow', {'mac': MAC, 'comment': 'x'})
    assert r.status_code == 502
    body = r.get_json()
    assert body['results'] == [
        {'device': 'r1', 'result': 'add'},
        {'device': 'r2', 'error': 'router error'},
    ]
    assert [w[0] for w in fake.writes] == ['r1']
    assert emitted == ['acl_update', 'candidates_update', 'master_update']
    log = (pathlib.Path('logs') / 'patyk.log').read_text()
    assert f'r1 - accept mac={MAC} -> add' in log
    assert f'r2 - accept mac={MAC} -> router error' in log
    assert 'r2 - write failed: ops 1-1 of 1 not sent' in log


def test_router_error_text_not_leaked(env):
    client, fake = env
    fake.fail_writes = True
    r = post(client, '/api/acl/disable', {'device': 'r1', 'id': '*1'})
    assert 'boom' not in r.get_data(as_text=True)


@pytest.mark.parametrize(
    'body', [[1], {'device': ['r1'], 'id': '*1'}, 'x', {'mac': ['a']}],
)
def test_malformed_json_shapes_give_4xx(env, body):
    client, fake = env
    for url in (
        '/api/acl/enable', '/api/acl/rule/update',
        '/api/candidate/allow',
    ):
        assert post(client, url, body).status_code in (400, 404)
    assert fake.writes == []


def test_allow_moves_shadowed_accept_before_catch_all(env):
    client, fake = env
    shadow = row(
        **{'.id': '*A', 'action': 'accept', 'mac-address': MAC},
    )
    fake.acl['r1'].append(shadow)
    r = post(client, '/api/candidate/allow', {'mac': MAC, 'comment': 'x'})
    assert r.status_code == 200
    assert r.get_json()['results'][0] == {'device': 'r1', 'result': 'move'}
    assert fake.writes[0] == (
        'r1', '/caps-man/access-list/move *A destination=*1',
    )


def test_allow_conflicts_with_reject_behind_catch_all_and_writes_nothing(env):
    client, fake = env
    fake.acl['r1'] += [
        row(**{'.id': '*A', 'action': 'reject', 'mac-address': MAC}),
        row(**{'.id': '*B', 'action': 'accept', 'mac-address': MAC}),
    ]
    r = post(client, '/api/candidate/allow', {'mac': MAC, 'comment': 'x'})
    assert r.status_code == 409
    assert fake.writes == []


def test_allow_moves_then_enables_disabled_shadowed_accept(env):
    client, fake = env
    fake.acl['r1'].append(
        row(
            **{
                '.id': '*A', 'action': 'accept', 'mac-address': MAC,
                'disabled': True,
            },
        ),
    )
    r = post(client, '/api/candidate/allow', {'mac': MAC, 'comment': 'x'})
    assert r.status_code == 200
    assert r.get_json()['results'][0] == {
        'device': 'r1', 'result': 'move_enable',
    }
    assert fake.writes[:2] == [
        ('r1', '/caps-man/access-list/move *A destination=*1'),
        ('r1', '/caps-man/access-list/set *A disabled=no'),
    ]
    assert [n for e, n in fake.events if e == 'write'] == ['r1', 'r2']


def test_czech_comment_is_sent_as_byte_escapes(env):
    client, fake = env
    r = post(
        client, '/api/candidate/allow',
        {'mac': MAC, 'comment': 'Kuchy\u0148'},
    )
    assert r.status_code == 200
    assert 'comment="Kuchy\\C5\\88"' in fake.writes[0][1]


def test_edit_other_field_of_non_ascii_comment_rule(env):
    client, fake = env
    fake.acl['r1'].append(
        row(
            **{
                '.id': '*A', 'action': 'accept', 'mac-address': MAC,
                'comment': 'Kuchy\u0148',
            },
        ),
    )
    client.get('/api/candidates/refresh', headers=AUTH)
    r = post(
        client, '/api/acl/rule/update',
        {
            'device': 'r1', 'id': '*A', 'action': 'reject',
            'comment': 'Kuchy\u0148',
        },
    )
    assert r.status_code == 200
    assert fake.writes == [
        ('r1', '/caps-man/access-list/set *A action=reject'),
    ]


def test_missing_known_hosts_is_logged(env):
    assert 'NOT verified' in (pathlib.Path('logs') / 'patyk.log').read_text()


def test_failed_enable_after_move_refetches_that_device(env):
    client, fake = env
    fake.acl['r1'].append(
        row(
            **{
                '.id': '*A', 'action': 'accept', 'mac-address': MAC,
                'disabled': True,
            },
        ),
    )
    fake.fail_cmd = 'disabled=no'
    r = post(client, '/api/candidate/allow', {'mac': MAC, 'comment': 'x'})
    assert r.status_code == 502
    assert r.get_json()['results'][0] == {
        'device': 'r1', 'error': 'router error',
    }
    r1_events = [e[0] for e in fake.events if e[1] == 'r1']
    assert r1_events[-1] == 'read'
    assert r1_events.index('write') < len(r1_events) - 1


def test_conflict_labels_unexecuted_plans_as_skipped(env):
    client, fake = env
    fake.acl['r1'].append(
        row(**{'.id': '*A', 'action': 'reject', 'mac-address': MAC}),
    )
    fake.acl['r2'].append(
        row(
            **{
                '.id': '*B', 'action': 'accept', 'mac-address': MAC,
                'disabled': True,
            },
        ),
    )
    r = post(client, '/api/candidate/allow', {'mac': MAC, 'comment': 'x'})
    assert r.status_code == 409
    assert r.get_json()['results'] == [
        {'device': 'r1', 'result': 'conflict'},
        {'device': 'r2', 'result': 'skipped'},
    ]
    assert fake.writes == []


def add_rules(client, fake, device, *rows):
    fake.acl[device] += [row(**r) for r in rows]
    client.get('/api/candidates/refresh', headers=AUTH)


def test_reject_adds_on_all_devices(env):
    client, fake = env
    r = post(client, '/api/candidate/reject', {'mac': MAC, 'comment': 'x'})
    assert r.status_code == 200
    assert all('action=reject' in w[1] for w in fake.writes)
    assert [w[0] for w in fake.writes] == ['r1', 'r2']


def test_allow_exists_writes_nothing(env):
    client, fake = env
    fake.acl['r1'].insert(
        0, row(**{'.id': '*A', 'action': 'accept', 'mac-address': MAC}),
    )
    fake.acl['r2'].insert(
        0, row(**{'.id': '*B', 'action': 'accept', 'mac-address': MAC}),
    )
    r = post(client, '/api/candidate/allow', {'mac': MAC, 'comment': 'x'})
    assert r.status_code == 200
    assert r.get_json()['results'] == [
        {'device': 'r1', 'result': 'exists'},
        {'device': 'r2', 'result': 'exists'},
    ]
    assert fake.writes == []


def test_allow_enables_disabled_free_accept(env):
    client, fake = env
    fake.acl['r1'].insert(
        0, row(
            **{
                '.id': '*A', 'action': 'accept', 'mac-address': MAC,
                'disabled': True,
            },
        ),
    )
    r = post(client, '/api/candidate/allow', {'mac': MAC, 'comment': 'x'})
    assert r.status_code == 200
    assert r.get_json()['results'][0] == {'device': 'r1', 'result': 'enable'}
    assert fake.writes[0] == (
        'r1', '/caps-man/access-list/set *A disabled=no',
    )


def test_allow_with_unreadable_device_skips_the_other(env):
    client, fake = env
    fake.down_on_read = {'r2'}
    r = post(client, '/api/candidate/allow', {'mac': MAC, 'comment': 'x'})
    assert r.status_code == 502
    assert r.get_json()['results'] == [
        {'device': 'r2', 'error': 'router error'},
        {'device': 'r1', 'result': 'skipped'},
    ]
    assert fake.writes == []


def test_refetch_failure_after_write_is_logged_not_fatal(env):
    client, fake = env
    fake.down_on_read_after_write = True
    r = post(client, '/api/acl/disable', {'device': 'r1', 'id': '*1'})
    assert r.status_code == 200
    log = (pathlib.Path('logs') / 'patyk.log').read_text()
    assert 'r1 - refetch failed' in log


def test_refresh_failure_on_one_device_is_logged(env):
    client, fake = env
    fake.fail_log = {'r1', 'r2'}
    r = client.get('/api/candidates/refresh', headers=AUTH)
    assert r.status_code == 200
    assert 'r1 - log read failed' in (
        pathlib.Path('logs') / 'patyk.log'
    ).read_text()


def test_disable_ok_writes_set_disabled(env):
    client, fake = env
    r = post(client, '/api/acl/disable', {'device': 'r1', 'id': '*1'})
    assert r.status_code == 200
    assert fake.writes == [('r1', '/caps-man/access-list/set *1 disabled=yes')]
    assert [n for e, n in fake.events if e == 'write'] == ['r1']


def test_configuration_hides_secrets(env):
    client, _ = env
    body = client.get('/api/configuration', headers=AUTH).get_json()
    assert body['global'] == {'log_dir': 'logs', 'username': 'u', 'port': None}
    assert [d['name'] for d in body['devices']] == ['r1', 'r2']
    assert 'private_key_file' not in str(body)
    assert 'password' not in str(body)


def test_update_same_mac_in_other_case_is_no_change(env):
    client, fake = env
    mac = '02:AA:00:00:00:01'
    add_rules(
        client, fake, 'r1',
        {'.id': '*A', 'action': 'accept', 'mac-address': mac},
    )
    r = post(
        client, '/api/acl/rule/update',
        {'device': 'r1', 'id': '*A', 'mac': mac.lower()},
    )
    assert r.status_code == 200
    assert fake.writes == []


def test_update_cannot_clear_interface_or_mac(env):
    client, fake = env
    add_rules(
        client, fake, 'r1',
        {
            '.id': '*A', 'action': 'accept', 'mac-address': MAC,
            'interface': 'wifi1',
        },
    )
    for field in ('interface', 'mac'):
        r = post(
            client, '/api/acl/rule/update',
            {'device': 'r1', 'id': '*A', field: ''},
        )
        assert r.status_code == 400
        assert r.get_json()['field'] == field
    assert fake.writes == []


def test_update_with_identical_fields_writes_nothing(env):
    client, fake = env
    r = post(
        client, '/api/acl/rule/update',
        {'device': 'r1', 'id': '*1', 'action': 'reject', 'comment': ''},
    )
    assert r.status_code == 200
    assert fake.writes == []


def test_update_router_error_is_502(env):
    client, fake = env
    fake.fail_writes = True
    r = post(
        client, '/api/acl/rule/update',
        {'device': 'r1', 'id': '*1', 'action': 'accept'},
    )
    assert r.status_code == 502
    assert r.get_json() == {'success': False, 'error': 'router error'}


def test_update_changes_comment(env):
    client, fake = env
    r = post(
        client, '/api/acl/rule/update',
        {'device': 'r1', 'id': '*1', 'comment': 'new'},
    )
    assert r.status_code == 200
    assert fake.writes == [
        ('r1', '/caps-man/access-list/set *1 comment="new"'),
    ]


def test_spa_routes_serve_index_and_api_404_is_json(mod, tmp_path):
    dist = tmp_path / 'dist'
    dist.mkdir()
    (dist / 'index.html').write_text('<html>patyk</html>')
    mod.DIST = dist
    client = mod.app.test_client()
    assert b'patyk' in client.get('/', headers=AUTH).data
    assert b'patyk' in client.get('/nope', headers=AUTH).data
    r = client.get('/api/nope', headers=AUTH)
    assert r.status_code == 404
    assert r.get_json() == {'success': False, 'error': 'not found'}


def test_socket_connect_needs_auth_and_pushes_state(mod):
    anon = mod.socketio.test_client(mod.app)
    assert not anon.is_connected()
    sio = mod.socketio.test_client(mod.app, headers=AUTH)
    assert sio.is_connected()
    assert [m['name'] for m in sio.get_received()] == [
        'acl_update', 'candidates_update',
    ]


def test_startup_requires_config_file(tmp_path, monkeypatch):
    with pytest.raises(AssertionError, match='not accessible'):
        load_backend(tmp_path, monkeypatch, config_text=None)


def test_startup_rejects_invalid_config(tmp_path, monkeypatch):
    with pytest.raises(AssertionError, match='not loaded'):
        load_backend(tmp_path, monkeypatch, config_text='global: {}\n')


def test_startup_requires_password(tmp_path, monkeypatch):
    with pytest.raises(AssertionError, match='No password'):
        load_backend(tmp_path, monkeypatch, password=None)


def test_startup_password_from_config(tmp_path, monkeypatch):
    cfg = CONFIG.replace('private_key_file: x', 'password: cfgpw')
    backend = load_backend(
        tmp_path, monkeypatch,
        config_text=cfg, password=None,
    )
    client = backend.app.test_client()
    good = {'Authorization': 'Basic ' + base64.b64encode(b'u:cfgpw').decode()}
    assert client.get('/api/acl', headers=good).status_code == 200
    assert client.get('/api/acl', headers=AUTH).status_code == 401


def test_known_hosts_present_is_not_warned(tmp_path, monkeypatch):
    (tmp_path / 'config').mkdir()
    (tmp_path / 'config' / 'known_hosts').write_text('')
    load_backend(tmp_path, monkeypatch)
    assert 'NOT verified' not in (
        pathlib.Path('logs') / 'patyk.log'
    ).read_text()


def test_log_read_failure_does_not_mark_the_acl_failed(env):
    client, fake = env
    fake.fail_log = {'r1'}
    client.get('/api/candidates/refresh', headers=AUTH)
    results = post(
        client, '/api/acl/check', {'mac': MAC, 'interface': 'private'},
    ).get_json()['results']
    assert [r['device'] for r in results if 'verdict' in r] == ['r1', 'r2']
    assert 'r1 - log read failed' in (
        pathlib.Path('logs') / 'patyk.log'
    ).read_text()


def test_acl_fetch_failure_marks_device_failed_until_a_write_refetch_clears_it(
    env,
):
    client, fake = env
    fake.down_on_read = {'r2'}
    client.get('/api/candidates/refresh', headers=AUTH)

    def verdicts():
        results = post(
            client, '/api/acl/check', {'mac': MAC, 'interface': 'private'},
        ).get_json()['results']
        return {r['device']: r.get('verdict', r.get('error')) for r in results}
    assert verdicts()['r2'] == 'router error'
    fake.down_on_read = set()
    assert post(
        client, '/api/acl/disable', {'device': 'r2', 'id': '*9'},
    ).status_code == 200
    assert verdicts()['r2'] == 'default-accept'


def test_allow_without_a_master_adds_an_enabled_rule(env):
    client, fake = env
    r = post(client, '/api/candidate/allow', {'mac': MAC, 'comment': 'x'})
    assert r.status_code == 200
    added = [
        row for rows in fake.acl.values()
        for row in map(json.loads, rows) if row.get('mac-address') == MAC
    ]
    assert len(added) == 2
    assert not any('disabled' in row for row in added)


@pytest.mark.parametrize('reread', [True, False])
@pytest.mark.parametrize(
    'url, extra, field, value', [
        ('/api/acl/disable', {}, 'disabled', 'true'),
        ('/api/acl/enable', {}, 'disabled', 'false'),
        ('/api/acl/rule/update', {'comment': 'new'}, 'comment', 'new'),
    ],
)
def test_a_failed_acl_page_write_is_reread(
    env, url, extra, field, value, reread,
):
    client, fake = env
    fake.drop_write_after = {'r1': 1}  # applied, never confirmed
    fake.down_on_read_after_write = not reread
    r = post(client, url, {'device': 'r1', 'id': '*1', **extra})
    assert r.status_code == 502
    assert r.get_json() == {'success': False, 'error': 'router error'}
    assert json.loads(fake.acl['r1'][0])[field] == value
    assert fake.events[-1][0] == ('read' if reread else 'write')
    if reread:
        cached = client.get('/api/acl', headers=AUTH).get_json()[0]
        assert cached[field] == (
            value == 'true' if field == 'disabled'
            else value
        )
    errors = client.get('/api/master', headers=AUTH).get_json()['errors']
    assert ('r1' in errors) is not reread
