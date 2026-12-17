"""Rule last-used through the backend against the Fake router: what the API
shows after a refresh and a poll, the one-exec and read-only guarantees, and
the failure rules. The fixtures are anonymized samples shaped like RouterOS
`print detail` and `/log print` output."""
import json
import pathlib
import re
from datetime import datetime
from datetime import timedelta

import pytest
from backend_libs import lastused
from backend_libs.device import CORE
from backend_libs.device import INSIGHT
from conftest import AUTH
from conftest import post
from conftest import row

FIXTURES = pathlib.Path(__file__).parent / 'fixtures'
FORMAT = '%Y-%m-%d %H:%M:%S'
A, B = 'AA:00:00:00:00:01', 'AA:00:00:00:00:02'
REJECTED = '{}@wifi1 rejected, forbidden by access-list'


def ago(**delta):
    return (datetime.now() - timedelta(**delta)).strftime(FORMAT)


def log(message, when, topics=('caps', 'info')):
    return json.dumps(
        {
            '.id': '*9', 'time': when,
            'topics': list(topics), 'message': message,
        },
    )


def acl(client):
    rules = client.get('/api/acl', headers=AUTH).get_json()
    return {
        (r['device'], r['id']): (r['last_used'], r['last_used_kind'])
        for r in rules
    }


def refresh(client):
    assert client.get(
        '/api/candidates/refresh', headers=AUTH,
    ).status_code == 200


def lay(fake, when_connect, when_reject):
    fake.acl['r1'] = [
        row(**{'.id': '*1', 'action': 'accept', 'mac-address': A}),
        row(**{'.id': '*2', 'action': 'reject'}),
    ]
    fake.wifilog = {'r1': [log(f'{A}@wifi1 connected', when_connect)]}
    fake.log = [log(REJECTED.format(B), when_reject)]


def stored(mod):
    return (
        mod.store.query('SELECT * FROM rule_use ORDER BY device, rule_id'),
        mod.store.get_setting(lastused.STATE),
        mod.store.get_setting('_poll_cursor'),
    )


@pytest.fixture
def laid(env, mod):
    client, fake = env
    t_connect, t_reject = ago(hours=5), ago(hours=3)
    lay(fake, t_connect, t_reject)
    refresh(client)
    return mod, client, fake, t_connect, t_reject


def test_a_connect_and_a_rejection_give_each_rule_its_time(laid):
    _, client, _, t_connect, t_reject = laid
    got = acl(client)
    assert got[('r1', '*1')] == (t_connect, 'allowed')
    assert got[('r1', '*2')] == (t_reject, 'rejected')
    assert got[('r2', '*9')] == (None, None)


def test_a_second_refresh_over_the_same_log_changes_and_writes_nothing(laid):
    mod, client, fake, t_connect, t_reject = laid
    before = stored(mod)
    seen: list[str] = []
    mod.store.conn.set_trace_callback(
        lambda sql: seen.append(sql) if 'rule_use' in sql and (
            sql.split()[0] in ('INSERT', 'DELETE', 'UPDATE')
        ) else None,
    )
    execs = len(fake.refreshes)
    refresh(client)
    assert seen == []
    assert stored(mod) == before
    assert len(fake.refreshes) == execs + 2
    assert fake.writes == []


def test_the_second_refresh_asks_the_router_only_for_newer_lines(laid):
    _, client, fake, t_connect, t_reject = laid
    execs = len(fake.refreshes)
    refresh(client)
    scripts = dict(fake.refreshes[execs:])
    r1 = scripts['r1']
    back = datetime.strptime(t_connect, FORMAT) - timedelta(seconds=1)
    assert (
        f'message~"connected|roamed" and time>"{back.strftime(FORMAT)}"'
    ) in r1
    back = datetime.strptime(t_reject, FORMAT) - timedelta(seconds=1)
    assert (
        f'where message~"rejected" and time>"{back.strftime(FORMAT)}"] do='
    ) in r1
    assert 'time>' not in scripts['r2'].split('("rej "')[0].split('[')[-1]
    tags = re.findall(r'\("(\w+) "', r1)
    assert tags == [*CORE, *INSIGHT]


def test_a_rejection_newer_than_the_cursor_moves_only_its_rule(laid):
    mod, client, fake, t_connect, t_reject = laid
    newer = ago(minutes=1)
    fake.log = [*fake.log, log(REJECTED.format(B), newer)]
    refresh(client)
    got = acl(client)
    assert got[('r1', '*2')] == (newer, 'rejected')
    assert got[('r1', '*1')] == (t_connect, 'allowed')


def test_the_poller_credits_a_newer_connect_with_a_bounded_read(laid):
    mod, client, fake, t_connect, _ = laid
    newer = ago(minutes=2)
    fake.wifilog['r1'].append(log(f'{A}@wifi1 connected', newer))
    mod.poller.run_once()
    assert acl(client)[('r1', '*1')] == (newer, 'allowed')
    back = datetime.strptime(t_connect, FORMAT) - timedelta(seconds=1)
    (script,) = [s for n, s in fake.polls if n == 'r1'][-1:]
    assert f'time>"{back.strftime(FORMAT)}"' in script
    assert fake.writes == []


def test_a_failed_acl_read_leaves_that_device_alone_and_the_other_updated(
    laid,
):
    mod, client, fake, t_connect, t_reject = laid
    before = stored(mod)
    fake.poll_err = {('r1', 'acl')}
    fake.acl['r2'] = [row(**{'.id': '*9', 'action': 'reject'})]
    fake.log = [*fake.log, log(REJECTED.format(B), ago(minutes=1))]
    fake.log_device = 'r2'
    fake.wifilog['r1'].append(log(f'{A}@wifi1 connected', ago(minutes=2)))
    refresh(client)
    mod.poller.run_once()
    after = stored(mod)
    assert [tuple(r) for r in after[0] if r['device'] == 'r1'] == [
        tuple(r) for r in before[0] if r['device'] == 'r1'
    ]
    assert after[1]['r1'] == before[1]['r1']
    assert acl(client)[('r1', '*1')] == (t_connect, 'allowed')
    assert acl(client)[('r2', '*9')][1] == 'rejected'


def test_a_failed_rej_section_leaves_the_reject_values_and_cursor_alone(laid):
    mod, client, fake, _, t_reject = laid
    before = stored(mod)
    fake.poll_err = {('r1', 'rej')}
    fake.log = [*fake.log, log(REJECTED.format(B), ago(minutes=1))]
    refresh(client)
    assert stored(mod)[1] == before[1]
    assert acl(client)[('r1', '*2')] == (t_reject, 'rejected')


def test_a_failed_log_section_credits_no_connect_and_keeps_the_cursor(laid):
    mod, client, fake, t_connect, _ = laid
    before = stored(mod)
    fake.poll_err = {('r1', 'log')}
    fake.wifilog['r1'].append(log(f'{A}@wifi1 connected', ago(minutes=2)))
    refresh(client)
    assert stored(mod)[2] == before[2]
    assert acl(client)[('r1', '*1')] == (t_connect, 'allowed')


def test_a_failed_acl_read_does_not_replay_the_log_against_the_old_acl(laid):
    mod, client, fake, *_ = laid
    before = stored(mod)
    fake.poll_err = {('r1', 'acl')}
    fake.log = [*fake.log, log(REJECTED.format(B), ago(minutes=1))]
    refresh(client)
    assert stored(mod) == before


@pytest.mark.parametrize('name', ['refresh', 'save'])
def test_an_error_in_the_feature_is_logged_and_the_refresh_still_answers(
    laid, monkeypatch, name,
):
    mod, client, fake, *_ = laid

    def boom(*args, **kw):
        raise ValueError('oops')
    monkeypatch.setattr(lastused, name, boom)
    fake.wifilog['r1'].append(log(f'{A}@wifi1 connected', ago(minutes=2)))
    refresh(client)
    assert mod.poller.run_once() == {'r1': 'ok', 'r2': 'ok'}
    text = (pathlib.Path('logs') / 'patyk.log').read_text()
    assert "r1 - last-used failed: ValueError('oops')" in text
    assert len(client.get('/api/acl', headers=AUTH).get_json()) == 3


def test_a_removed_rule_loses_its_row_only_after_a_good_read(
    laid,
):
    mod, client, fake, *_ = laid
    kept = fake.acl['r1']
    fake.acl['r1'] = kept[1:]
    fake.poll_err = {('r1', 'acl')}
    refresh(client)
    assert {r['rule_id'] for r in stored(mod)[0]} == {'*1', '*2'}
    fake.poll_err = set()
    refresh(client)
    assert {r['rule_id'] for r in stored(mod)[0]} == {'*2'}


def test_a_refresh_without_the_interface_tables_keeps_the_cursor_and_rows(
    laid,
):
    mod, client, fake, _, t_reject = laid
    before = stored(mod)
    mod.net_rows['r1'] = {}
    fake.refresh_fail_insight = {'r1'}
    fake.log = [*fake.log, log(REJECTED.format(B), ago(minutes=1))]
    refresh(client)
    assert stored(mod) == before
    fake.refresh_fail_insight = set()
    refresh(client)
    assert stored(mod)[1]['r1']['rej'] != t_reject


def test_a_poll_without_the_interface_tables_credits_no_connect(laid):
    mod, client, fake, t_connect, _ = laid
    mod.net_rows['r1'] = {}
    fake.wifilog['r1'].append(log(f'{A}@wifi1 connected', ago(minutes=2)))
    mod.poller.run_once()
    assert acl(client)[('r1', '*1')] == (t_connect, 'allowed')


def test_a_bad_stored_cursor_is_logged_and_the_refresh_still_answers(laid):
    mod, client, fake, *_ = laid
    mod.store.set_setting(lastused.STATE, {'r1': None})
    refresh(client)
    text = (pathlib.Path('logs') / 'patyk.log').read_text()
    assert "r1 - last-used failed: AttributeError" in text
    assert len(client.get('/api/acl', headers=AUTH).get_json()) == 3


def test_an_edited_rule_loses_its_row_even_when_the_rej_section_failed(laid):
    mod, client, fake, *_ = laid
    fake.acl['r1'][0] = row(**{'.id': '*1', 'action': 'accept'})
    fake.poll_err = {('r1', 'rej')}
    refresh(client)
    assert {r['rule_id'] for r in stored(mod)[0]} == {'*2'}


def test_an_event_a_day_ahead_is_ignored_and_the_cursor_stays(laid):
    mod, client, fake, _, t_reject = laid
    fake.log = [*fake.log, log(REJECTED.format(B), ago(hours=-30))]
    refresh(client)
    assert mod.store.get_setting(lastused.STATE)['r1']['rej'] == t_reject
    assert acl(client)[('r1', '*2')] == (t_reject, 'rejected')


def test_the_master_status_carries_the_values_per_router(laid):
    mod, client, fake, t_connect, t_reject = laid
    fake.acl['r2'] = [fake.acl['r1'][0]]
    assert post(client, '/api/master/import', {}).status_code == 200
    refresh(client)
    body = client.get('/api/master', headers=AUTH).get_json()
    by_mac = {r['mac']: r['id'] for r in body['rules']}
    allow = body['status'][by_mac[A]]
    assert allow['r1']['last_used'] == t_connect
    assert allow['r1']['last_used_kind'] == 'allowed'
    assert allow['r2']['last_used'] is None
    assert allow['r2']['last_used_since'] is not None
    deny = body['status'][by_mac['']]
    assert deny['r1']['last_used_kind'] == 'rejected'
    assert deny['r2'] == {'state': 'missing'}
    drawer = client.get(
        f'/api/master/rule/{by_mac[A]}/details', headers=AUTH,
    ).get_json()
    (entry,) = drawer['rules']
    assert entry['status']['r1']['last_used'] == t_connect
    assert set(lastused.FIELDS) <= set(entry['status']['r2'])


# the captures (AC 20)

def capture(fake, name, device):
    fake.acl[device] = [
        json.dumps(r) for r in json.loads(
            (FIXTURES / f'acl_{name}.json').read_text(),
        )
    ]
    fake.net = {
        tag: {**fake.net.get(tag, {}), device: [json.dumps(r) for r in rows]}
        for tag, rows in json.loads(
            (FIXTURES / f'net_{name}.json').read_text(),
        ).items()
    }
    fake.log = [
        json.dumps(r) for r in json.loads(
            (FIXTURES / f'rej_{name}.json').read_text(),
        )
    ]
    fake.log_device = device


@pytest.mark.parametrize(
    'name, device', [('ccr', 'r1'), ('ax3', 'r2')],
)
def test_the_captured_routers_credit_the_main_deny_rule(
    env, name, device,
):
    client, fake = env
    capture(fake, name, device)
    refresh(client)
    rules = client.get('/api/acl', headers=AUTH).get_json()
    (deny,) = (
        r for r in rules
        if r['device'] == device and r['comment'] == 'private reject the rest'
    )
    assert (deny['last_used'], deny['last_used_kind']) == (
        '2026-10-18 10:31:45', 'rejected',
    )
    if name == 'ax3':
        native = {
            r['comment']: r['last_used'] for r in rules
            if r['device'] == device
        }
        assert native['c08devicexxxxxx'] == '2026-10-18 11:13:45'
        assert native['c20devicexxxxxxxxxxxxx'] is None
        assert fake.writes == []


@pytest.mark.parametrize(
    'name, device', [('ccr', 'r1'), ('ax3', 'r2')],
)
def test_a_second_refresh_over_a_capture_asks_newer_lines_and_writes_nothing(
    mod, env, name, device,
):
    client, fake = env
    capture(fake, name, device)
    refresh(client)
    cursor = mod.store.get_setting(lastused.STATE)[device]['rej']
    assert cursor == '2026-10-18 10:31:45'
    before = stored(mod)
    seen: list[str] = []
    mod.store.conn.set_trace_callback(
        lambda sql: seen.append(sql) if sql.split()[0] in (
            'INSERT', 'DELETE', 'UPDATE',
        ) and 'rule_use' in sql else None,
    )
    execs = len(fake.refreshes)
    refresh(client)
    script = dict(fake.refreshes[execs:])[device]
    # one second back from the cursor, but never past the 60-minute window
    rej = script.split('("rej "')[0].split('[')[-1]
    (bound,) = re.findall(r'time>"([^"]+)"', rej)
    # one second back from the cursor, or the 60-minute window if older
    assert bound <= '2026-10-18 10:31:44'
    assert seen == []
    assert stored(mod) == before
    assert fake.writes == []
