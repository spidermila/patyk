"""refresh_all: the ACL and the rejection log in one SSH exec per router."""
import json
import pathlib

from conftest import AUTH
from conftest import MAC
from conftest import post


def log_text():
    return (pathlib.Path('logs') / 'patyk.log').read_text()


def verdicts(client):
    results = post(
        client, '/api/acl/check', {'mac': MAC, 'interface': 'private'},
    ).get_json()['results']
    return {r['device']: r.get('verdict', r.get('error')) for r in results}


def candidates(client):
    return client.get('/api/candidates', headers=AUTH).get_json()


def test_startup_and_refresh_use_one_exec_per_router_each(env):
    client, fake = env
    assert [n for n, _ in fake.refreshes] == ['r1', 'r2']
    assert fake.read_attempts == ['r1', 'r2']
    for _, script in fake.refreshes:
        assert '("acl "' in script and '("rej "' in script
        assert 'registration-table' in script and 'lease' in script
    client.get('/api/candidates/refresh', headers=AUTH)
    assert [n for n, _ in fake.refreshes] == ['r1', 'r2', 'r1', 'r2']
    assert fake.polls == [] and fake.writes == []


def test_refresh_fills_the_acl_and_the_candidates(env):
    client, _ = env
    assert verdicts(client) == {'r1': 'reject', 'r2': 'reject'}
    assert [c['mac'] for c in candidates(client)] == [MAC]


def test_a_failed_acl_section_marks_the_router_failed_but_keeps_its_log(env):
    client, fake = env
    fake.poll_err = {('r1', 'acl')}
    fake.log[0] = json.dumps(
        {**json.loads(fake.log[0]), 'message': f'{MAC}@new-iface rejected'},
    )
    client.get('/api/candidates/refresh', headers=AUTH)
    assert verdicts(client) == {'r1': 'router error', 'r2': 'reject'}
    assert 'r1 - refresh failed: the ACL section failed on the router' in (
        log_text()
    )
    assert [c['interface'] for c in candidates(client)] == ['new-iface']


def test_a_failed_log_section_keeps_the_acl_and_says_so(env):
    client, fake = env
    fake.poll_err = {('r1', 'rej')}
    client.get('/api/candidates/refresh', headers=AUTH)
    assert verdicts(client) == {'r1': 'reject', 'r2': 'reject'}
    assert (
        'r1 - log read failed: section failed on the router' in log_text()
    )


def test_a_failed_insight_section_is_logged_like_a_partial_poll(env):
    client, fake = env
    fake.poll_err = {('r1', 'log'), ('r1', 'reg')}
    client.get('/api/candidates/refresh', headers=AUTH)
    text = log_text()
    assert 'r1 - partial: log, reg' in text
    assert 'r2 - partial' not in text


def test_a_failed_network_table_is_logged_in_the_partial_line(env):
    client, fake = env
    fake.poll_err = {('r1', 'dp'), ('r1', 'ap')}
    client.get('/api/candidates/refresh', headers=AUTH)
    assert 'r1 - partial: ap, dp' in log_text()


def test_an_unreachable_router_fails_both_sections_and_the_other_is_read(env):
    client, fake = env
    fake.down_on_read = {'r2'}
    client.get('/api/candidates/refresh', headers=AUTH)
    assert verdicts(client) == {'r1': 'reject', 'r2': 'router error'}
    assert 'r2 - refresh failed: router unreachable' in log_text()
    fake.down_on_read = set()
    client.get('/api/candidates/refresh', headers=AUTH)
    assert verdicts(client)['r2'] == 'reject'


def test_a_rule_id_the_router_sends_that_is_not_valid_fails_the_refresh(env):
    client, fake = env
    fake.acl['r1'] = [json.dumps({'.id': '*1;/x', 'action': 'reject'})]
    client.get('/api/candidates/refresh', headers=AUTH)
    assert verdicts(client)['r1'] == 'router error'
    assert 'r1 - refresh failed: router sent an invalid rule id' in log_text()


def test_a_log_row_with_a_numeric_message_does_not_fail_the_refresh(env):
    client, fake = env
    fake.log.insert(
        0, json.dumps(
            {'time': '2026-12-09 10:00:00', 'message': 5},
        ),
    )
    client.get('/api/candidates/refresh', headers=AUTH)
    assert verdicts(client) == {'r1': 'reject', 'r2': 'reject'}
    assert [c['mac'] for c in candidates(client)] == [MAC]


def test_a_router_rejecting_the_insight_sections_still_refreshes_the_acl(env):
    client, fake = env
    fake.refresh_fail_insight = {'r1'}
    before = len(fake.refreshes)
    client.get('/api/candidates/refresh', headers=AUTH)
    scripts = [(n, 'vlan ' in s) for n, s in fake.refreshes[before:]]
    assert scripts == [('r1', True), ('r1', False), ('r2', True)]
    assert verdicts(client) == {'r1': 'reject', 'r2': 'reject'}
    assert 'r1 - insight read failed, retrying without it' in log_text()
    assert fake.writes == []
