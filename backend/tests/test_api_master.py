"""Master list API: import preview/confirm, storage, snapshot coupling."""
import sqlite3

import pytest
from conftest import AUTH
from conftest import post
from conftest import row

M1, M2, M3 = ('0A:BC:00:00:00:01', '02:00:00:00:00:02', '02:00:00:00:00:03')
KEY3 = f'{M3}|guests|accept'
KEY_DIS = f'{M2}|private|accept'


def fill(fake):
    fake.acl['r1'] = [
        row(
            **{
                '.id': '*1', 'mac-address': M1.lower(), 'interface': 'any',
                'comment': 'one',
            },
        ),
        row(
            **{
                '.id': '*2', 'action': 'accept', 'interface': 'private',
                'mac-address': M2, 'comment': 'two',
            },
        ),
        row(
            **{
                '.id': '*3', 'action': 'accept', 'interface': 'guests',
                'mac-address': M3, 'comment': 'from r1',
            },
        ),
        row(**{'.id': '*4', 'action': 'reject', 'interface': 'private'}),
    ]
    fake.acl['r2'] = [
        row(
            **{
                '.id': '*A', 'action': 'accept', 'interface': 'guests',
                'mac-address': M3, 'comment': 'from r2',
            },
        ),
        row(
            **{
                '.id': '*B', 'action': 'accept', 'interface': 'private',
                'mac-address': M2, 'comment': 'two', 'disabled': 'true',
            },
        ),
        row(
            **{
                '.id': '*C', 'mac-address': M1, 'comment': 'one',
            },
        ),
        row(**{'.id': '*D', 'action': 'reject', 'interface': 'private'}),
    ]


@pytest.fixture
def filled(env):
    client, fake = env
    fill(fake)
    return client, fake


CHOICES = {
    KEY3: {'comment': 'from r2'},
    KEY_DIS: {'disabled': True},
}


def master(client):
    return client.get('/api/master', headers=AUTH).get_json()


def history(client):
    return client.get('/api/history', headers=AUTH).get_json()


def test_uninitialised_master(env):
    client, _ = env
    assert master(client) == {
        'initialised': False, 'rules': [], 'devices': ['r1', 'r2'],
        'status': {}, 'extra': {'r1': [], 'r2': []},
        'order_drift': {'r1': False, 'r2': False}, 'errors': {},
    }


def test_master_needs_auth(env):
    client, _ = env
    assert client.get('/api/master').status_code == 401
    assert client.post('/api/master/import/preview').status_code == 401
    assert client.post('/api/master/import').status_code == 401


def test_preview_merges_and_normalises(filled):
    client, fake = filled
    r = post(client, '/api/master/import/preview', {})
    assert r.status_code == 200
    p = r.get_json()
    assert [
        (x['mac'], x['interface'], x['action'], x['sources'])
        for x in p['rules']
    ] == [
        (M1, '', 'accept', ['r1', 'r2']),
        (M2, 'private', 'accept', ['r1', 'r2']),
        (M3, 'guests', 'accept', ['r1', 'r2']),
        ('', 'private', 'reject', ['r1', 'r2']),
    ]
    assert [(c['key'], c['field'], c['default']) for c in p['conflicts']] == [
        (KEY_DIS, 'disabled', False), (KEY3, 'comment', 'from r1'),
    ]
    assert p['conflicts'][1]['values'] == {'r1': 'from r1', 'r2': 'from r2'}
    assert p['contradictions'] == [] and p['duplicates'] == []
    assert fake.writes == []
    assert history(client) == []
    assert master(client)['initialised'] is False


def test_preview_is_502_when_a_device_is_down(filled):
    client, fake = filled
    fake.down_on_read.add('r2')
    r = post(client, '/api/master/import/preview', {})
    assert r.status_code == 502
    assert r.get_json()['error'] == 'router error'


def test_import_with_unresolved_conflicts_is_409_and_stores_nothing(filled):
    client, fake = filled
    r = post(
        client, '/api/master/import', {
            'choices': {
                KEY3: {
                    'comment': 'x',
                },
            },
        },
    )
    assert r.status_code == 409
    assert r.get_json()['error'] == 'unresolved conflicts'
    assert master(client)['initialised'] is False
    assert history(client) == []


def test_import_stores_master_in_initial_order_and_writes_no_router(filled):
    client, fake = filled
    r = post(client, '/api/master/import', {'choices': CHOICES})
    assert r.status_code == 200
    assert r.get_json() == {'success': True, 'count': 4}
    body = master(client)
    assert body['initialised'] is True
    rules = body['rules']
    assert [
        (x['mac'], x['interface'], x['action'], x['comment'], x['disabled'])
        for x in rules
    ] == [
        (M1, '', 'accept', 'one', False),
        (M2, 'private', 'accept', 'two', True),
        (M3, 'guests', 'accept', 'from r2', False),
        ('', 'private', 'reject', '', False),
    ]
    assert len({x['id'] for x in rules}) == 4
    assert all(len(x['id']) == 32 for x in rules)
    assert fake.writes == []


def test_import_takes_the_snapshot_of_the_routers_in_the_same_commit(filled):
    client, _ = filled
    post(client, '/api/master/import', {'choices': CHOICES})
    (summary,) = history(client)
    assert summary['master'] is None
    assert summary['counts'] == {'r1': 4, 'r2': 4}
    assert summary['trigger'] == {
        'action': 'master_import', 'summary': 'import master list',
    }


def test_import_reads_each_router_once(filled):
    client, fake = filled
    n = len(fake.read_attempts)
    post(client, '/api/master/import', {'choices': CHOICES})
    assert fake.read_attempts[n:] == ['r1', 'r2']


def test_import_on_initialised_master_is_409_and_unchanged(filled):
    client, _ = filled
    post(client, '/api/master/import', {'choices': CHOICES})
    before = master(client)
    r = post(client, '/api/master/import', {'choices': CHOICES})
    assert r.status_code == 409
    assert r.get_json()['error'] == 'master already initialised'
    assert master(client) == before
    assert len(history(client)) == 1


@pytest.mark.parametrize('replace', [1, 'true', None])
def test_only_boolean_true_replaces(filled, replace):
    client, _ = filled
    post(client, '/api/master/import', {'choices': CHOICES})
    r = post(
        client, '/api/master/import',
        {'choices': CHOICES, 'replace': replace},
    )
    assert r.status_code == 409


def test_replace_snapshots_the_previous_master(filled):
    client, fake = filled
    post(client, '/api/master/import', {'choices': CHOICES})
    old = master(client)['rules']
    fake.acl['r2'] = fake.acl['r2'][:1]
    r = post(
        client, '/api/master/import',
        {'choices': {KEY3: {'comment': 'from r2'}}, 'replace': True},
    )
    assert r.status_code == 200
    newest = history(client)[0]
    snap = client.get(f"/api/history/{newest['id']}", headers=AUTH).get_json()
    assert snap['master'] == {'version': 1, 'rules': old}
    assert [x['comment'] for x in master(client)['rules']] == [
        'one', 'two', 'from r2', '',
    ]
    assert {x['mac'] for x in master(client)['rules']} == {M1, M2, M3, ''}


@pytest.mark.parametrize(
    'choices', [
        'x', [], None,
        {**CHOICES, KEY3: {'comment': 'x' * 201}},
        {**CHOICES, KEY3: {'comment': 5}},
        {**CHOICES, KEY_DIS: {'disabled': 'yes'}},
        {**CHOICES, KEY_DIS: {'disabled': 1}},
    ],
)
def test_import_with_bad_choices_is_400(filled, choices):
    client, _ = filled
    r = post(client, '/api/master/import', {'choices': choices})
    assert r.status_code == 400
    assert r.get_json()['field'] == 'choices'
    assert master(client)['initialised'] is False


LONG = 'é' * 300


@pytest.mark.parametrize('comment', ['tv\xa0lemons', LONG, 'a\u200bb'])
def test_router_comments_are_imported_verbatim(env, comment):
    client, fake = env
    fake.acl['r1'] = [
        row(
            **{
                '.id': '*1', 'action': 'accept', 'interface': 'guests',
                'mac-address': M3, 'comment': comment,
            },
        ),
    ]
    fake.acl['r2'] = []
    r = post(client, '/api/master/import', {})
    assert r.status_code == 200
    assert master(client)['rules'][0]['comment'] == comment


def test_conflicting_router_comment_can_be_chosen_verbatim(env):
    client, fake = env
    fake.acl['r1'] = [
        row(
            **{
                '.id': '*1', 'action': 'accept', 'interface': 'guests',
                'mac-address': M3, 'comment': 'tv\xa0x',
            },
        ),
    ]
    fake.acl['r2'] = [
        row(
            **{
                '.id': '*A', 'action': 'accept', 'interface': 'guests',
                'mac-address': M3, 'comment': LONG,
            },
        ),
    ]
    r = post(
        client, '/api/master/import', {'choices': {KEY3: {'comment': LONG}}},
    )
    assert r.status_code == 200
    assert master(client)['rules'][0]['comment'] == LONG


def test_unusable_router_rule_is_400_naming_the_key_and_rules_field(env):
    client, fake = env
    fake.acl['r1'] = [
        row(
            **{
                '.id': '*1', 'action': 'accept', 'interface': 'bad iface!',
                'mac-address': M3,
            },
        ),
    ]
    fake.acl['r2'] = []
    r = post(client, '/api/master/import', {})
    assert r.status_code == 400
    body = r.get_json()
    assert body['field'] == 'rules'
    assert body['error'].startswith(f'{M3}|bad iface!|accept: ')
    assert master(client)['initialised'] is False


def test_import_is_502_when_a_device_is_down(filled):
    client, fake = filled
    fake.down_on_read.add('r1')
    r = post(client, '/api/master/import', {'choices': CHOICES})
    assert r.status_code == 502
    assert master(client)['initialised'] is False


def test_import_without_conflicts_needs_no_choices(env):
    client, _ = env
    r = post(client, '/api/master/import', {})
    assert r.status_code == 200
    assert master(client)['rules'] == [{
        'id': master(client)['rules'][0]['id'], 'mac': '',
        'interface': 'private', 'action': 'reject', 'comment': '',
        'disabled': False,
    }]


def test_import_of_zero_rules_initialises_an_empty_master(env):
    client, fake = env
    fake.acl = {'r1': [], 'r2': []}
    assert post(client, '/api/master/import', {}).get_json()['count'] == 0
    assert master(client) == {
        'initialised': True, 'rules': [], 'devices': ['r1', 'r2'],
        'status': {}, 'extra': {'r1': [], 'r2': []},
        'order_drift': {'r1': False, 'r2': False}, 'errors': {},
    }


def test_import_emits_master_update(filled, mod, monkeypatch):
    client, _ = filled
    sent = []
    monkeypatch.setattr(mod.socketio, 'emit', lambda *a: sent.append(a))
    post(client, '/api/master/import', {'choices': CHOICES})
    (event, body), = (s for s in sent if s[0] == 'master_update')
    assert body['initialised'] is True and len(body['rules']) == 4


def test_failed_master_write_rolls_back_the_snapshot_too(
    filled, mod, monkeypatch,
):
    client, _ = filled

    def boom(*a):
        raise sqlite3.OperationalError('disk full')
    monkeypatch.setattr(mod.master, 'save', boom)
    r = post(client, '/api/master/import', {'choices': CHOICES})
    assert r.status_code == 502
    assert r.get_json() == {'success': False, 'error': 'storage error'}
    assert history(client) == []
    assert master(client)['initialised'] is False


def test_snapshot_failure_is_502_and_master_untouched(
    filled, mod, monkeypatch,
):
    client, _ = filled

    def boom(*a):
        raise sqlite3.OperationalError('locked')
    monkeypatch.setattr(mod.history, 'save', boom)
    r = post(client, '/api/master/import', {'choices': CHOICES})
    assert r.status_code == 502
    assert master(client)['initialised'] is False


def test_save_master_fetches_each_router_once_outside_the_transaction(
    filled, mod, monkeypatch,
):
    _, fake = filled
    n = len(fake.read_attempts)
    in_txn = []
    real = mod.refetch_acl

    def spy(d):
        in_txn.append(mod.store.conn.in_transaction)
        return real(d)
    monkeypatch.setattr(mod, 'refetch_acl', spy)
    with mod.app.test_request_context('/x'):
        mod.save_master([])
    assert in_txn == [False, False]
    assert fake.read_attempts[n:] == ['r1', 'r2']


def test_save_master_with_a_down_router_snapshots_the_error_once(filled, mod):
    client, fake = filled
    fake.down_on_read.add('r2')
    n = len(fake.read_attempts)
    with mod.app.test_request_context('/x'):
        mod.save_master([])
    assert fake.read_attempts[n:] == ['r1', 'r2']
    (summary,) = history(client)
    assert summary['counts'] == {'r1': 4, 'r2': None}
    assert master(client)['initialised'] is True


def test_later_router_write_snapshots_the_current_master(filled):
    client, _ = filled
    post(client, '/api/master/import', {'choices': CHOICES})
    rules = master(client)['rules']
    post(client, '/api/acl/disable', {'device': 'r1', 'id': '*1'})
    newest = history(client)[0]
    snap = client.get(f"/api/history/{newest['id']}", headers=AUTH).get_json()
    assert snap['master'] == {'version': 1, 'rules': rules}
    assert newest['master'] == 4
