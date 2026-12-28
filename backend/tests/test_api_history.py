"""Every router write path stores one snapshot of the pre-write state."""
import sqlite3

import pytest
from conftest import AUTH
from conftest import CONFIG
from conftest import Fake
from conftest import load_backend
from conftest import MAC
from conftest import post
from conftest import row


def snapshots(client):
    return client.get('/api/history', headers=AUTH).get_json()


def reads(fake):
    return [e for e in fake.events if e[0] == 'read']


def pre_state(disabled=False):
    return {
        'r1': [{
            'id': '*1', 'mac': '', 'interface': 'private',
            'action': 'reject', 'comment': '', 'disabled': disabled,
        }],
        'r2': [{
            'id': '*9', 'mac': '', 'interface': 'private',
            'action': 'reject', 'comment': '', 'disabled': False,
        }],
    }


# url, body, expected writes, r1 *1 disabled before the write
WRITES = {
    'allow': ('/api/candidate/allow', {'mac': MAC, 'comment': 'x'}, 2, False),
    'reject': (
        '/api/candidate/reject', {'mac': MAC, 'comment': 'x'}, 2, False,
    ),
    'enable': ('/api/acl/enable', {'device': 'r1', 'id': '*1'}, 1, True),
    'disable': ('/api/acl/disable', {'device': 'r1', 'id': '*1'}, 1, False),
    'update': (
        '/api/acl/rule/update',
        {'device': 'r1', 'id': '*1', 'comment': 'new'}, 1, False,
    ),
}


@pytest.mark.parametrize('name', WRITES)
def test_write_leaves_one_snapshot_with_the_pre_write_state(
    mod, monkeypatch, name,
):
    client, fake = mod.app.test_client(), mod.fake
    url, body, count, disabled = WRITES[name]
    if disabled:
        fake.acl['r1'] = [
            row(
                **{
                    '.id': '*1', 'action': 'reject',
                    'interface': 'private', 'disabled': 'true',
                },
            ),
        ]
        client.get('/api/candidates/refresh', headers=AUTH)
    writes_at_save = []
    save = mod.history.save

    def spy(*a):
        writes_at_save.append(len(fake.writes))
        return save(*a)
    monkeypatch.setattr(mod.history, 'save', spy)
    assert snapshots(client) == []
    assert post(client, url, body).status_code == 200
    assert writes_at_save == [0]
    assert len(fake.writes) == count
    (summary,) = snapshots(client)
    snap = client.get(
        f"/api/history/{summary['id']}", headers=AUTH,
    ).get_json()
    assert snap['devices'] == pre_state(disabled)
    assert snap['master'] is None
    assert snap['trigger']['action'] == {
        'allow': 'candidate_allow', 'reject': 'candidate_reject',
        'enable': 'enable_rule', 'disable': 'disable_rule',
        'update': 'update_rule',
    }[name]
    assert summary['counts'] == {'r1': 1, 'r2': 1}


def test_trigger_summary_names_the_action_and_mac(env):
    client, _ = env
    post(client, '/api/candidate/allow', {'mac': MAC, 'comment': 'x'})
    assert snapshots(client)[0]['trigger']['summary'] == f'accept {MAC}'


def test_other_routes_use_the_path_as_summary(env):
    client, _ = env
    post(client, '/api/acl/disable', {'device': 'r1', 'id': '*1'})
    assert snapshots(client)[0]['trigger']['summary'] == '/api/acl/disable'


def test_allow_reads_each_device_once_before_the_write(env):
    client, fake = env
    n = len(reads(fake))
    post(client, '/api/candidate/allow', {'mac': MAC, 'comment': 'x'})
    new = fake.events[n:]
    # fetch r1, r2 (plan), then writes; the snapshot adds no extra reads;
    # after_write refetches the two changed devices
    assert new == [
        ('read', 'r1'), ('read', 'r2'), ('write', 'r1'), ('write', 'r2'),
        ('read', 'r1'), ('read', 'r2'),
    ]


def test_single_device_write_reads_every_device_once_for_the_snapshot(env):
    client, fake = env
    n = len(reads(fake))
    post(client, '/api/acl/disable', {'device': 'r1', 'id': '*1'})
    assert fake.events[n:] == [
        ('read', 'r1'), ('read', 'r2'), ('write', 'r1'), ('read', 'r1'),
    ]


def test_two_writes_in_one_request_snapshot_once(env):
    client, fake = env
    fake.acl['r1'] = [
        row(**{'.id': '*1', 'action': 'reject', 'interface': 'private'}),
        row(
            **{
                '.id': '*2', 'action': 'accept', 'mac-address': MAC,
                'disabled': 'true',
            },
        ),
    ]
    client.get('/api/candidates/refresh', headers=AUTH)
    r = post(client, '/api/candidate/allow', {'mac': MAC, 'comment': 'x'})
    assert r.status_code == 200
    assert len([w for w in fake.writes if w[0] == 'r1']) == 2
    assert fake.events.count(('write', 'r1')) == 1
    assert len(snapshots(client)) == 1


def test_identical_pre_state_is_not_stored_twice(env):
    client, fake = env
    fake.fail_writes = True
    assert post(
        client, '/api/acl/disable', {'device': 'r1', 'id': '*1'},
    ).status_code == 502
    assert len(snapshots(client)) == 1
    fake.fail_writes = False
    assert post(
        client, '/api/acl/disable', {'device': 'r1', 'id': '*1'},
    ).status_code == 200
    assert len(snapshots(client)) == 1
    post(client, '/api/acl/enable', {'device': 'r1', 'id': '*1'})
    (newest, first) = snapshots(client)
    pre = client.get(f"/api/history/{newest['id']}", headers=AUTH).get_json()
    assert pre['devices']['r1'][0]['disabled'] is True


def test_reads_and_rejected_requests_take_no_snapshot(env):
    client, fake = env
    client.get('/api/acl', headers=AUTH)
    client.get('/api/candidates/refresh', headers=AUTH)
    post(client, '/api/acl/enable', {'device': 'r1', 'id': '*77'})
    post(client, '/api/candidate/allow', {'mac': 'xyz', 'comment': 'x'})
    post(client, '/api/acl/rule/update', {'device': 'r1', 'id': '*1'})
    assert snapshots(client) == []
    assert fake.writes == []


def test_conflict_takes_no_snapshot(env):
    client, fake = env
    fake.acl['r2'].append(
        row(**{'.id': '*A', 'action': 'reject', 'mac-address': MAC}),
    )
    assert post(
        client, '/api/candidate/allow', {'mac': MAC, 'comment': 'x'},
    ).status_code == 409
    assert snapshots(client) == []
    assert fake.writes == []


def test_exists_takes_no_snapshot_and_no_write(env):
    client, fake = env
    for d in ('r1', 'r2'):
        fake.acl[d].insert(
            0, row(**{'.id': '*A', 'action': 'accept', 'mac-address': MAC}),
        )
    client.get('/api/candidates/refresh', headers=AUTH)
    r = post(client, '/api/candidate/allow', {'mac': MAC, 'comment': 'x'})
    assert r.status_code == 200
    assert snapshots(client) == []
    assert fake.writes == []


def test_corrupt_newest_snapshot_does_not_block_writes_or_listing(mod):
    client, fake = mod.app.test_client(), mod.fake
    mod.store.execute(
        "INSERT INTO snapshots VALUES ('29990101T000000000000-deadbeef', "
        "'t', '{', 'h', '{', NULL, '{')",
    )
    assert client.get('/api/history', headers=AUTH).status_code == 200
    r = post(client, '/api/acl/disable', {'device': 'r1', 'id': '*1'})
    assert r.status_code == 200
    assert len(fake.writes) == 1
    assert len(snapshots(client)) == 1
    assert mod.history.get('29990101T000000000000-deadbeef') is None


def test_unexpected_history_error_is_a_502_without_a_write(mod, monkeypatch):
    client, fake = mod.app.test_client(), mod.fake

    def boom(*a):
        raise ValueError('not serialisable')
    monkeypatch.setattr(mod.history, 'save', boom)
    r = post(client, '/api/acl/disable', {'device': 'r1', 'id': '*1'})
    assert r.status_code == 502
    assert fake.writes == []


def test_unreachable_device_is_recorded_as_error_and_write_proceeds(
    tmp_path, monkeypatch,
):
    fake = Fake()
    mod = load_backend(tmp_path, monkeypatch, fake)
    client = mod.app.test_client()
    fake.down_on_read = {'r2'}
    r = post(client, '/api/acl/disable', {'device': 'r1', 'id': '*1'})
    assert r.status_code == 200
    (s,) = snapshots(client)
    assert s['counts'] == {'r1': 1, 'r2': None}
    snap = client.get(f"/api/history/{s['id']}", headers=AUTH).get_json()
    assert snap['devices']['r2'] == {'error': 'router error'}


def test_snapshot_failure_aborts_the_write_with_502(mod, monkeypatch):
    client, fake = mod.app.test_client(), mod.fake

    def boom(*a):
        raise sqlite3.OperationalError('disk full')
    monkeypatch.setattr(mod.history, 'save', boom)
    r = post(client, '/api/acl/disable', {'device': 'r1', 'id': '*1'})
    assert r.status_code == 502
    assert r.get_json()['error'] == 'router error'
    assert fake.writes == []
    r = post(client, '/api/candidate/allow', {'mac': MAC, 'comment': 'x'})
    assert r.status_code == 502
    assert fake.writes == []
    assert client.get('/api/acl/rule/r1/*1', headers=AUTH).get_json()[
        'disabled'
    ] is False


def test_history_get_unknown_and_malformed_ids_are_404(env):
    client, _ = env
    post(client, '/api/acl/disable', {'device': 'r1', 'id': '*1'})
    for bad in ('20260101T000000000000-abcdef12', 'nope'):
        r = client.get(f'/api/history/{bad}', headers=AUTH)
        assert r.status_code == 404
        assert r.get_json()['success'] is False


def test_history_requires_auth(env):
    client, _ = env
    assert client.get('/api/history').status_code == 401
    assert client.get('/api/history/x').status_code == 401


def test_retention_follows_history_limit_from_config(tmp_path, monkeypatch):
    fake = Fake()
    mod = load_backend(
        tmp_path, monkeypatch, fake,
        config_text=CONFIG.replace('private_key_file: x', 'history_limit: 2'),
    )
    client = mod.app.test_client()
    for _ in range(3):
        post(client, '/api/acl/disable', {'device': 'r1', 'id': '*1'})
        post(client, '/api/acl/enable', {'device': 'r1', 'id': '*1'})
    assert len(snapshots(client)) == 2


@pytest.mark.parametrize('limit', ['0', '-1', '"x"', 'true', '1.5'])
def test_invalid_history_limit_stops_startup(tmp_path, monkeypatch, limit):
    cfg = CONFIG.replace('private_key_file: x', f'history_limit: {limit}')
    with pytest.raises(AssertionError, match='history_limit'):
        load_backend(tmp_path, monkeypatch, config_text=cfg)


def test_default_history_limit_is_200(mod):
    assert mod.history.limit == 200
