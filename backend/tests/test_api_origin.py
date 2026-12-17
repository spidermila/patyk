"""Rule provenance: one rule_origin row per master rule id, written by
save_master with the reason that the route set."""
import pytest
from conftest import AUTH
from conftest import MAC
from conftest import post
from test_api_fix import fix_apply
from test_api_fix import fix_preview
from test_api_fix import one
from test_api_plan import lay_out
from test_api_plan import M2
from test_api_plan import M3
from test_api_plan import REJECT_ALL
from test_api_plan import rule
from test_api_plan import SYNC

TV = ('tv', M2, '', 'accept')
ALLOW_M3 = ('allow', M3, 'private', 'accept')
OTHER = '02:00:00:00:00:09'
RULE = '/api/master/rule'
ORIGIN_KEYS = (
    'kind', 'device', 'interface', 'rejected_at', 'sources', 'approx',
)


@pytest.fixture
def ready(mod):
    client = mod.app.test_client()
    lay_out(mod.fake, [ALLOW_M3, TV, REJECT_ALL])
    assert post(client, '/api/master/import', {}).status_code == 200
    mod.fake.writes.clear()
    return mod, client


def origins(mod):
    """{master comment: origin row as a dict}."""
    comments = {r['id']: r['comment'] for r in mod.master.load(mod.store)}
    return {
        comments[r['rule_id']]: dict(r)
        for r in mod.store.query('SELECT * FROM rule_origin')
        if r['rule_id'] in comments
    }


def candidate_time(client, mac):
    (c,) = (
        c for c in client.get('/api/candidates', headers=AUTH).get_json()
        if c['mac'] == mac
    )
    return c['timestamp']


def test_import_records_the_devices_that_had_each_rule(mod):
    client = mod.app.test_client()
    lay_out(
        mod.fake, [ALLOW_M3, TV, REJECT_ALL],
        other=[rule('*A', *ALLOW_M3[1:], comment='allow')],
    )
    assert post(client, '/api/master/import', {}).status_code == 200
    got = origins(mod)
    assert {
        c: (o['kind'], o['sources'], o['approx']) for c, o in got.items()
    } == {
        'allow': ('import', '["r1", "r2"]', 0),
        'tv': ('import', '["r1"]', 0),
        'reject-all': ('import', '["r1"]', 0),
    }
    assert all(
        o['device'] is None and o['rejected_at'] is None
        for o in got.values()
    )
    assert got['allow']['created_at'][:4].isdigit()


def test_a_manual_create_is_manual(ready):
    mod, client = ready
    r = post(
        client, RULE, {
            'mac': OTHER, 'interface': '', 'action': 'accept',
            'comment': 'new',
        },
    )
    assert r.status_code == 200
    got = origins(mod)['new']
    assert [got[k] for k in ORIGIN_KEYS] == [
        'manual', None, None, None, None, 0,
    ]


@pytest.mark.parametrize(
    'path, kind', [
        ('/api/candidate/allow', 'candidate_allow'),
        ('/api/candidate/reject', 'candidate_reject'),
    ],
)
def test_a_candidate_rule_records_the_log_line(ready, path, kind):
    mod, client = ready
    seen = candidate_time(client, MAC)
    r = post(client, path, {'mac': MAC, 'comment': 'cand'})
    assert r.status_code == 200
    got = origins(mod)['cand']
    assert [got[k] for k in ORIGIN_KEYS] == [
        kind, 'r1', 'wifi-2g.1', seen, None, 0,
    ]


def test_candidate_origin_comes_from_the_server_not_the_request(ready):
    mod, client = ready
    seen = candidate_time(client, MAC)
    post(
        client, '/api/candidate/allow', {
            'mac': MAC, 'comment': 'cand', 'device': 'evil',
            'interface': 'evil', 'rejected_at': 'evil', 'kind': 'import',
        },
    )
    got = origins(mod)['cand']
    assert (
        got['kind'], got['device'], got['interface'], got['rejected_at'],
    ) == ('candidate_allow', 'r1', 'wifi-2g.1', seen)


def test_a_mac_that_is_not_a_candidate_has_empty_log_fields(ready):
    mod, client = ready
    post(client, '/api/candidate/reject', {'mac': OTHER, 'comment': 'none'})
    got = origins(mod)['none']
    assert [got[k] for k in ORIGIN_KEYS] == [
        'candidate_reject', None, None, None, None, 0,
    ]


def test_adopt_records_the_device_and_interface_of_the_extra(ready):
    mod, client = ready
    mod.fake.acl['r2'] = [
        *mod.fake.acl['r2'], rule('*F1', M3, 'guests', comment='x'),
    ]
    finding = one(client, 'extra_on_device', 'r2')
    state = fix_preview(client, finding, 'adopt')['state']
    assert fix_apply(client, finding, 'adopt', state).status_code == 200
    got = origins(mod)['x']
    assert [got[k] for k in ORIGIN_KEYS] == [
        'fix_adopt', 'r2', 'guests', None, None, 0,
    ]


def test_edit_reorder_sync_and_delete_keep_every_origin_row(ready):
    mod, client = ready
    before = {c: dict(o) for c, o in origins(mod).items()}
    mod.store.execute(
        "UPDATE rule_origin SET created_at='2001-01-01 00:00:00'",
    )
    before = {
        c: {**o, 'created_at': '2001-01-01 00:00:00'}
        for c, o in before.items()
    }
    rid = {r['comment']: r['id'] for r in mod.master.load(mod.store)}
    post(client, f'{RULE}/update', {'id': rid['tv'], 'comment': 'tv2'})
    post(client, f'{RULE}/disable', {'id': rid['allow']})
    post(client, '/api/master/order', {'dry_run': True})
    state = post(client, SYNC, {'dry_run': True}).get_json()['state']
    post(client, SYNC, {'confirm': True, 'state': state})
    got = origins(mod)
    assert got['tv2'] == before['tv']
    assert got['allow'] == before['allow']
    assert post(client, f'{RULE}/delete', {'id': rid['tv']}).status_code == 200
    kept = mod.store.query(
        'SELECT kind FROM rule_origin WHERE rule_id=?', (rid['tv'],),
    )
    assert [r['kind'] for r in kept] == ['import']


def test_replace_import_keeps_the_origin_of_a_rule_that_survives(ready):
    mod, client = ready
    rid = {r['comment']: r['id'] for r in mod.master.load(mod.store)}
    mod.store.execute(
        "UPDATE rule_origin SET created_at='2001-01-01 00:00:00', "
        "kind='manual' WHERE rule_id=?", (rid['allow'],),
    )
    assert post(
        client, '/api/master/import', {'replace': True},
    ).status_code == 200
    now = {r['comment']: r['id'] for r in mod.master.load(mod.store)}
    assert now['allow'] == rid['allow']
    got = origins(mod)
    assert (got['allow']['kind'], got['allow']['created_at']) == (
        'manual', '2001-01-01 00:00:00',
    )
    assert now == rid
    assert len(mod.store.query('SELECT 1 FROM rule_origin')) == len(rid)


def test_replace_import_gives_a_new_id_to_a_rule_whose_action_changed(ready):
    mod, client = ready
    rid = {r['comment']: r['id'] for r in mod.master.load(mod.store)}
    lay_out(mod.fake, [ALLOW_M3, ('tv', M2, '', 'reject'), REJECT_ALL])
    assert post(
        client, '/api/master/import', {'replace': True},
    ).status_code == 200
    now = {r['comment']: r['id'] for r in mod.master.load(mod.store)}
    assert now['allow'] == rid['allow']
    assert now['tv'] != rid['tv']
    kinds = [
        r['kind'] for r in mod.store.query(
            'SELECT kind FROM rule_origin WHERE rule_id=?', (now['tv'],),
        )
    ]
    assert kinds == ['import']
    assert mod.store.query(
        'SELECT 1 FROM rule_origin WHERE rule_id=?', (rid['tv'],),
    )


def snapshot_before_delete(client):
    return client.get('/api/history', headers=AUTH).get_json()[0]['id']


def test_rollback_restores_a_deleted_id_with_its_old_origin(ready):
    mod, client = ready
    rid = {r['comment']: r['id'] for r in mod.master.load(mod.store)}
    post(client, f'{RULE}/delete', {'id': rid['tv']})
    then = snapshot_before_delete(client)
    mod.store.execute(
        "UPDATE rule_origin SET kind='manual', "
        "created_at='2001-01-01 00:00:00'"
        ' WHERE rule_id=?', (rid['tv'],),
    )
    state = post(
        client, f'/api/history/{then}/rollback', {'dry_run': True},
    ).get_json()['state']
    r = post(
        client, f'/api/history/{then}/rollback', {
            'confirm': True, 'state': state, 'accept_verdict_changes': True,
        },
    )
    assert r.status_code == 200
    assert rid['tv'] in {m['id'] for m in mod.master.load(mod.store)}
    got = origins(mod)['tv']
    assert (got['kind'], got['created_at']) == (
        'manual', '2001-01-01 00:00:00',
    )


def test_rollback_gives_an_id_without_a_row_the_rollback_kind(ready):
    mod, client = ready
    rid = {r['comment']: r['id'] for r in mod.master.load(mod.store)}
    post(client, f'{RULE}/delete', {'id': rid['tv']})
    then = snapshot_before_delete(client)
    mod.store.execute('DELETE FROM rule_origin WHERE rule_id=?', (rid['tv'],))
    state = post(
        client, f'/api/history/{then}/rollback', {'dry_run': True},
    ).get_json()['state']
    post(
        client, f'/api/history/{then}/rollback', {
            'confirm': True, 'state': state, 'accept_verdict_changes': True,
        },
    )
    assert origins(mod)['tv']['kind'] == 'rollback'
    assert origins(mod)['allow']['kind'] == 'import'


def test_a_rollback_that_keeps_the_master_records_nothing(ready):
    mod, client = ready
    then = client.get('/api/history', headers=AUTH).get_json()[0]['id']
    mod.store.execute('DELETE FROM rule_origin')
    state = post(
        client, f'/api/history/{then}/rollback',
        {'dry_run': True, 'restore_master': False},
    ).get_json()['state']
    post(
        client, f'/api/history/{then}/rollback', {
            'confirm': True, 'state': state, 'restore_master': False,
            'accept_verdict_changes': True,
        },
    )
    assert origins(mod) == {}


def test_a_failing_origin_write_rolls_back_the_master_and_the_snapshot(ready):
    mod, client = ready
    snapshots = len(client.get('/api/history', headers=AUTH).get_json())
    before = mod.master.load(mod.store)
    mod.store.execute('ALTER TABLE rule_origin RENAME TO gone')
    r = post(
        client, RULE, {
            'mac': OTHER, 'interface': '', 'action': 'accept',
            'comment': 'new',
        },
    )
    assert r.status_code == 502
    assert r.get_json()['error'] == 'storage error'
    assert mod.master.load(mod.store) == before
    after = client.get('/api/history', headers=AUTH).get_json()
    assert len(after) == snapshots
    assert mod.fake.writes == []
