"""The details of a master rule or a MAC, for the drawer."""
import json

import pytest
from backend_libs.lastused import FIELDS
from conftest import AUTH
from conftest import MAC
from conftest import post
from samples import CCR_REG
from test_api_plan import lay_out
from test_api_plan import M2
from test_api_plan import M3
from test_api_plan import REJECT_ALL
from test_api_plan import rule

TV = ('tv', M2, '', 'accept')
ALLOW_M3 = ('allow', M3, 'private', 'accept')
RULE = '/api/master/rule'
CCR_ROW = {
    'id': '*1', 'mac': '', 'interface': '', 'action': 'accept',
    'comment': '', 'disabled': False,
}


def get(client, url):
    return client.get(url, headers=AUTH)


@pytest.fixture
def ready(mod):
    client = mod.app.test_client()
    lay_out(mod.fake, [ALLOW_M3, TV, REJECT_ALL])
    assert post(client, '/api/master/import', {}).status_code == 200
    mod.fake.writes.clear()
    return mod, client


def ids(mod):
    return {r['comment']: r['id'] for r in mod.master.load(mod.store)}


def poll_tv(mod):
    mod.fake.regs = {'r1': [json.dumps({**CCR_REG, 'mac-address': M2})]}
    mod.poller.run_once()


def details(client, rule_id):
    r = get(client, f'{RULE}/{rule_id}/details')
    assert r.status_code == 200
    return r.get_json()


def test_a_master_rule_with_everything_the_poller_knows(ready):
    mod, client = ready
    poll_tv(mod)
    body = details(client, ids(mod)['tv'])
    assert body['mac'] == M2
    assert body['focus'] == ids(mod)['tv']
    (entry,) = body['rules']
    assert entry['rule'] == {
        'id': ids(mod)['tv'], 'mac': M2, 'interface': '',
        'action': 'accept', 'comment': 'tv', 'disabled': False,
    }
    assert entry['number'] == 1
    assert {d: s['state'] for d, s in entry['status'].items()} == {
        'r1': 'in_sync', 'r2': 'in_sync',
    }
    assert all(set(FIELDS) <= set(s) for s in entry['status'].values())
    assert entry['origin']['kind'] == 'import'
    assert entry['origin']['sources'] == ['r1', 'r2']
    assert entry['origin']['approx'] is False
    assert [
        (d['device'], d['number'], d['in_master'], d['comment'])
        for d in body['device_rules']
    ] == [('r1', 1, True, 'tv'), ('r2', 1, True, 'tv')]
    assert set(body['device_rules'][0]) == {
        'device', 'number', 'in_master', 'id', 'mac', 'interface',
        'action', 'comment', 'disabled',
    }
    assert body['sighting']['ap'] == 'ap-room-1-2g'
    assert body['sighting']['signal'] == -58
    assert [(c['device'], c['ap']) for c in body['connected']] == [
        ('r1', 'ap-room-1-2g'),
    ]
    assert len(body['sessions']) == 1
    assert body['findings'] == []
    assert body['candidate'] is None
    assert body['poll']['devices'] == {'r1': 'ok', 'r2': 'ok'}
    assert body['poll']['time'] is not None


def test_the_details_of_a_mac_have_no_focus_and_every_rule_of_the_mac(ready):
    mod, client = ready
    r = post(
        client, RULE, {
            'mac': M2, 'interface': 'guests', 'action': 'reject',
            'comment': 'tv guests',
        },
    )
    assert r.status_code == 200
    body = get(client, f'/api/mac/{M2}/details').get_json()
    assert body['focus'] is None
    assert [(e['rule']['comment'], e['number']) for e in body['rules']] == [
        ('tv guests', 1), ('tv', 2),
    ]
    by_rule = details(client, ids(mod)['tv'])
    assert by_rule['rules'] == body['rules']
    assert by_rule['focus'] == ids(mod)['tv']
    assert len(body['device_rules']) == 4


@pytest.mark.parametrize(
    'form', [
        '02:00:00:00:00:02', '02-00-00-00-00-02', '0200.0000.0002',
        '020000000002', '02:00:00:00:00:02'.lower(),
    ],
)
def test_a_pasted_mac_in_any_form_is_accepted(ready, form):
    mod, client = ready
    body = get(client, f'/api/mac/{form}/details').get_json()
    assert body['mac'] == M2
    assert len(body['rules']) == 1


@pytest.mark.parametrize(
    'bad', ['nope', '02:00:00:00:00', '02:00:00:00:00:GG'],
)
def test_a_bad_mac_is_400_with_the_field(ready, bad):
    r = get(ready[1], f'/api/mac/{bad}/details')
    assert r.status_code == 400
    assert r.get_json()['field'] == 'mac'


def test_unknown_rule_and_uninitialised_master_are_404(env):
    client, _ = env
    assert get(client, f'{RULE}/nope/details').status_code == 404
    assert get(client, f'{RULE}/nope/details').get_json()['error'] == (
        'rule not found'
    )


def test_unknown_id_with_an_initialised_master_is_404(ready):
    assert get(ready[1], f'{RULE}/nope/details').status_code == 404


def test_a_rule_without_a_mac_shows_only_itself_and_no_sighting(ready):
    mod, client = ready
    poll_tv(mod)
    mod.fake.acl['r2'] = [
        r for r in mod.fake.acl['r2']
        if json.loads(r)['comment'] != 'reject-all'
    ]
    client.get('/api/candidates/refresh', headers=AUTH)
    rid = ids(mod)['reject-all']
    body = details(client, rid)
    assert body['mac'] == ''
    assert [e['rule']['id'] for e in body['rules']] == [rid]
    assert body['rules'][0]['number'] == 2
    assert [d['device'] for d in body['device_rules']] == ['r1']
    assert (body['sighting'], body['connected'], body['sessions']) == (
        None, [], [],
    )
    assert body['snapshots'] == [] and body['candidate'] is None
    assert [(f['type'], f['device']) for f in body['findings']] == [
        ('missing_on_device', 'r2'),
    ]
    assert set(body['findings'][0]) == {'id', 'type', 'device', 'description'}
    assert body['poll']['devices']['r1'] == 'ok'


def test_a_second_rule_without_a_mac_does_not_leak_into_the_first(ready):
    mod, client = ready
    assert post(
        client, RULE, {
            'mac': '', 'interface': 'guests', 'action': 'reject',
            'comment': 'guests-all',
        },
    ).status_code == 200
    mod.fake.acl['r2'] = [
        r for r in mod.fake.acl['r2']
        if json.loads(r)['comment'] != 'guests-all'
    ]
    client.get('/api/candidates/refresh', headers=AUTH)
    first = details(client, ids(mod)['reject-all'])
    assert [e['rule']['comment'] for e in first['rules']] == ['reject-all']
    assert [d['comment'] for d in first['device_rules']] == [
        'reject-all', 'reject-all',
    ]
    assert first['findings'] == []
    second = details(client, ids(mod)['guests-all'])
    assert [e['rule']['comment'] for e in second['rules']] == ['guests-all']
    assert [d['comment'] for d in second['device_rules']] == ['guests-all']
    assert [f['device'] for f in second['findings']] == ['r2']


def test_findings_of_other_rules_are_not_listed(ready):
    mod, client = ready
    mod.fake.acl['r2'] = [
        r for r in mod.fake.acl['r2'] if json.loads(r)['comment'] != 'tv'
    ]
    client.get('/api/candidates/refresh', headers=AUTH)
    assert details(client, ids(mod)['allow'])['findings'] == []
    assert len(details(client, ids(mod)['tv'])['findings']) == 1
    assert len(
        get(client, f'/api/mac/{M2}/details').get_json()['findings'],
    ) == 1
    assert get(client, f'/api/mac/{M3}/details').get_json()['findings'] == []


def test_a_mac_that_is_only_on_a_router_shows_its_extra_rule(ready):
    mod, client = ready
    extra = '02:00:00:00:00:0E'
    mod.fake.acl['r2'] = [
        *mod.fake.acl['r2'], rule('*F1', extra, 'guests', comment='extra'),
    ]
    client.get('/api/candidates/refresh', headers=AUTH)
    body = get(client, f'/api/mac/{extra}/details').get_json()
    assert body['rules'] == []
    assert [
        (d['device'], d['comment'], d['in_master'])
        for d in body['device_rules']
    ] == [('r2', 'extra', False)]
    assert [f['type'] for f in body['findings']] == ['extra_on_device']
    assert body['sighting'] is None


def test_a_candidate_only_mac_shows_the_log_line(ready):
    mod, client = ready
    body = get(client, f'/api/mac/{MAC}/details').get_json()
    assert body['rules'] == [] and body['device_rules'] == []
    assert body['candidate']['device'] == 'r1'
    assert body['candidate']['interface'] == 'wifi-2g.1'
    assert body['candidate']['detail'] == 'forbidden'
    assert body['candidate']['timestamp'] == client.get(
        '/api/candidates', headers=AUTH,
    ).get_json()[0]['timestamp']
    assert set(body['candidate']) == {
        'device', 'interface', 'detail', 'timestamp',
    }


def test_the_candidate_of_another_mac_is_not_shown(ready):
    assert get(
        ready[1], f'/api/mac/{M2}/details',
    ).get_json()['candidate'] is None


def test_snapshots_that_named_the_mac_newest_first(ready):
    mod, client = ready
    post(client, '/api/candidate/allow', {'mac': MAC, 'comment': 'cand'})
    post(client, f'{RULE}/disable', {'id': ids(mod)['cand']})
    post(client, f'{RULE}/disable', {'id': ids(mod)['tv']})
    body = get(client, f'/api/mac/{MAC}/details').get_json()
    assert [s['summary'] for s in body['snapshots']] == [
        f'edit master rule {MAC}||accept', f'accept {MAC}',
    ]
    assert body['snapshots'][0].keys() == {'id', 'time', 'summary'}
    assert body['snapshots'][0]['id'] > body['snapshots'][1]['id']
    other = get(client, f'/api/mac/{M3}/details').get_json()['snapshots']
    assert other == []


def test_at_most_twenty_snapshots_are_listed(ready):
    mod, client = ready
    for i in range(21):
        mod.history.save(
            {'r1': [{**CCR_ROW, 'comment': str(i)}]}, None,
            {'action': 'x', 'summary': f'{i} {M2}'},
        )
    got = get(client, f'/api/mac/{M2}/details').get_json()['snapshots']
    assert len(got) == 20
    assert got[0]['summary'] == f'20 {M2}'
    assert got[-1]['summary'] == f'1 {M2}'


def test_details_are_read_only_and_need_auth(ready):
    mod, client = ready
    mod.fake.read_attempts.clear()
    get(client, f'{RULE}/{ids(mod)["tv"]}/details')
    get(client, f'/api/mac/{M2}/details')
    assert mod.fake.writes == [] and mod.fake.read_attempts == []
    assert mod.fake.polls == []
    assert client.get(f'/api/mac/{M2}/details').status_code == 401
    assert client.get(f'{RULE}/x/details').status_code == 401
