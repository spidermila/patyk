"""POST /api/acl/check and GET /api/acl/interfaces."""
import pytest
from conftest import AUTH
from conftest import Fake
from conftest import load_backend
from conftest import MAC
from conftest import post
from conftest import row


def check(client, mac=MAC, interface='private'):
    return post(client, '/api/acl/check', {'mac': mac, 'interface': interface})


def by_device(r):
    return {x['device']: x for x in r.get_json()['results']}


def test_check_reports_the_catch_all_per_device(env):
    client, fake = env
    r = by_device(check(client))
    assert r['r1']['verdict'] == 'reject'
    assert r['r1']['reason'] == 'matched rule 0'
    assert r['r1']['rule'] == {
        'id': '*1', 'number': 0, 'mac': '', 'interface': 'private',
        'action': 'reject', 'comment': '',
    }
    assert r['r2']['rule']['id'] == '*9'


def test_check_accepts_pasted_mac_and_matches_specific_rule(env):
    client, fake = env
    fake.acl['r1'].insert(
        0,
        row(**{'.id': '*A', 'mac-address': MAC, 'interface': 'private'}),
    )
    client.get('/api/candidates/refresh', headers=AUTH)
    r = by_device(check(client, mac=MAC.replace(':', '-').lower()))
    assert r['r1']['verdict'] == 'accept'
    assert r['r1']['rule']['id'] == '*A'
    assert r['r2']['verdict'] == 'reject'


def test_check_default_accept_has_no_rule(env):
    client, _ = env
    r = by_device(check(client, interface='guests'))
    assert r['r1'] == {
        'device': 'r1', 'verdict': 'default-accept', 'rule': None,
        'reason': 'no rule matches, accepted by default',
    }


def test_check_unspecified_interface_skips_scoped_rules(env):
    client, _ = env
    r = by_device(check(client, interface=''))
    assert r['r1']['verdict'] == 'default-accept'
    r = by_device(post(client, '/api/acl/check', {'mac': MAC}))
    assert r['r1']['verdict'] == 'default-accept'


def test_check_with_one_device_down_still_evaluates_the_other(
    tmp_path, monkeypatch,
):
    fake = Fake()
    fake.down_on_read = {'r2'}
    app = load_backend(tmp_path, monkeypatch, fake).app.test_client()
    r = by_device(check(app))
    assert r['r2'] == {'device': 'r2', 'error': 'router error'}
    assert r['r1']['verdict'] == 'reject'


@pytest.mark.parametrize(
    'body,field', [
        ({'mac': 'xyz', 'interface': ''}, 'mac'),
        ({'interface': ''}, 'mac'),
        ({'mac': MAC, 'interface': 'a b'}, 'interface'),
        ({'mac': MAC, 'interface': 5}, 'interface'),
    ],
)
def test_check_rejects_bad_input_with_field(env, body, field):
    client, _ = env
    r = post(client, '/api/acl/check', body)
    assert r.status_code == 400
    assert r.get_json()['field'] == field


def test_check_requires_auth(env):
    client, _ = env
    assert client.post('/api/acl/check', json={}).status_code == 401


def test_interfaces_is_sorted_union_without_empty(env):
    client, fake = env
    fake.acl['r2'] += [
        row(**{'.id': '*B', 'interface': 'IOT'}),
        row(**{'.id': '*C', 'interface': 'any'}),
        row(**{'.id': '*D'}),
    ]
    client.get('/api/candidates/refresh', headers=AUTH)
    r = client.get('/api/acl/interfaces', headers=AUTH)
    assert r.get_json() == ['IOT', 'private']


def test_check_reports_a_device_whose_latest_fetch_failed_as_error(env):
    client, fake = env
    assert by_device(check(client))['r2']['verdict'] == 'reject'
    fake.down_on_read = {'r2'}
    client.get('/api/candidates/refresh', headers=AUTH)
    r = by_device(check(client))
    assert r['r2'] == {'device': 'r2', 'error': 'router error'}
    assert r['r1']['verdict'] == 'reject'
    fake.down_on_read = set()
    client.get('/api/candidates/refresh', headers=AUTH)
    assert by_device(check(client))['r2']['verdict'] == 'reject'


def test_failed_refetch_after_a_write_marks_the_device_stale(env):
    client, fake = env
    fake.down_on_read_after_write = True
    post(client, '/api/acl/disable', {'device': 'r1', 'id': '*1'})
    assert by_device(check(client))['r1'] == {
        'device': 'r1', 'error': 'router error',
    }
