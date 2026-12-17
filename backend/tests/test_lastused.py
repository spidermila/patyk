"""Rule last-used: the pure attribution, the store, and the router-side
bound. Fixtures acl_*.json, rej_*.json and net_*.json are anonymized samples
shaped like RouterOS `print detail` and `/log print` output; the log line
wording is RouterOS's."""
import json
import pathlib
from datetime import datetime
from datetime import timedelta

import pytest
from backend_libs import lastused
from backend_libs import sightings
from backend_libs.aclrules import evaluate
from backend_libs.device import Device
from backend_libs.device import parsed_time
from backend_libs.device import time_bound
from backend_libs.device import to_rule
from backend_libs.insights import interface_lists
from backend_libs.lastused import connect_hits
from backend_libs.lastused import credit
from backend_libs.lastused import decorate
from backend_libs.lastused import native
from backend_libs.lastused import rej_bound
from backend_libs.lastused import reject_hits
from backend_libs.store import MIGRATIONS
from backend_libs.store import Store

FIXTURES = pathlib.Path(__file__).parent / 'fixtures'
NOW = datetime(2026, 10, 18, 12, 0, 0)
T1, T2, T3 = ('2026-10-18 10:00:0' + x for x in '123')
A, B, C = ('AA:00:00:00:00:0' + x for x in '123')


def rule(n, mac='', interface='', action='accept', **kw):
    return {
        'device': 'r1', 'id': f'*{n}', 'number': n, 'disabled': False,
        'comment': '', 'mac': mac, 'interface': interface, 'action': action,
        'last_logged_in': None, **kw,
    }


def line(when, message):
    return (datetime.strptime(when, '%Y-%m-%d %H:%M:%S'), message)


def event(text, when='2026-10-18 10:00:00'):
    return sightings.parse_event(line(when, text))


def fixture(name):
    return json.loads((FIXTURES / name).read_text())


def acl_rules(name, device):
    return [
        to_rule(r, device, n)
        for n, r in enumerate(fixture(f'acl_{name}.json'))
    ]


def statements(store):
    """Every INSERT, DELETE or UPDATE the store runs from now on."""
    seen: list[str] = []
    store.conn.set_trace_callback(
        lambda sql: seen.append(sql) if sql.split()[0] in (
            'INSERT', 'DELETE', 'UPDATE',
        ) else None,
    )
    return seen


def used(store, device='r1'):
    return {
        r['rule_id']: r['last_used'] for r in store.query(
            'SELECT * FROM rule_use WHERE device=?', (device,),
        )
    }


# attribution (AC 1-7)

def test_a_connect_credits_the_accept_rule_and_a_reject_line_the_reject_rule():
    rules = [rule(0, A), rule(1, action='reject')]
    connect = connect_hits([event(f'{A}@wifi1 connected')])
    assert credit(rules, {}, connect, 'accept') == {
        '*0': '2026-10-18 10:00:00',
    }
    assert credit(rules, {}, connect, 'reject') == {}
    (hit,), _ = reject_hits(
        [
            line(
                '2026-10-18 10:05:00', f'{B}@wifi1 rejected, forbidden by '
                'access-list',
            ),
        ], None, NOW,
    )
    assert credit(rules, {}, [hit], 'reject') == {'*1': '2026-10-18 10:05:00'}
    assert credit(rules, {}, [hit], 'accept') == {}


def test_a_hit_whose_first_match_has_the_other_action_credits_nothing():
    rules = [rule(0, A), rule(1, action='reject')]
    assert credit(rules, {}, [('t', A, 'wifi1')], 'reject') == {}
    assert credit(rules, {}, [('t', C, 'wifi1')], 'accept') == {}
    assert credit([rule(0, A)], {}, [('t', C, 'wifi1')], 'accept') == {}


def test_a_disabled_rule_is_skipped_and_the_next_match_is_credited():
    rules = [rule(0, A, disabled=True), rule(1, A)]
    assert credit(rules, {}, [('t', A, 'w')], 'accept') == {'*1': 't'}


def test_interface_and_mac_matching():
    rules = [rule(0, A, 'wifi1'), rule(1, B), rule(2, C, 'wifi1')]
    hits = [
        ('t1', A, 'wifi2'), ('t2', A, 'wifi1'), ('t3', B, 'wifi9'),
        ('t4', C.lower(), 'wifi1'),
    ]
    assert credit(rules, {}, hits, 'accept') == {
        '*0': 't2', '*1': 't3',
    }
    assert reject_hits(
        [
            line(
                '2026-10-18 10:00:00', f'{A.lower()}@w rejected, forbidden by '
                'access-list',
            ),
        ], None, NOW,
    )[0] == [('2026-10-18 10:00:00', A, 'w')]


def test_the_newest_time_per_rule_wins_whatever_the_order():
    rules = [rule(0)]
    hits = [('2026-10-18 10:00:02', A, 'w'), ('2026-10-18 10:00:01', B, 'w')]
    assert credit(rules, {}, hits, 'accept') == {'*0': '2026-10-18 10:00:02'}


def test_a_roam_credits_the_destination_and_a_disconnect_nothing():
    rules = [rule(0, A, 'b'), rule(1, A, 'a', action='reject')]
    roam = event(f'{A}@a(s) roamed to {A}@b(s)')
    gone = event(f'{A}@b(s) disconnected')
    hits = connect_hits([roam, gone])
    assert hits == [('2026-10-18 10:00:00', A, 'b')]
    assert credit(rules, {}, hits, 'accept') == {'*0': '2026-10-18 10:00:00'}


def test_a_rule_naming_the_interface_list_of_the_ap_matches_it():
    net = fixture('net_ccr.json')
    lists = interface_lists(net)
    assert lists['2.4GHz-hub-Gallery-1'] == 'private'
    assert '2.4GHz-hub-Gallery-1-1' not in lists
    rules = [rule(0, interface='private', action='reject')]
    assert evaluate(rules, A, '2.4GHz-hub-Gallery-1', lists)[1] == 0
    assert evaluate(rules, A, '2.4GHz-hub-Gallery-1-1', lists)[1] is None
    assert evaluate(rules, A, '2.4GHz-hub-Gallery-1')[1] is None


def test_interface_lists_follows_interface_then_configuration_datapath():
    tables = {
        'ap': [
            {'name': 'w1', 'datapath': 'dp1'},
            {'name': 'w2', 'configuration': 'c2'},
            {'name': 'w3', 'configuration': 'missing'},
            {'name': 'w4', 'datapath': 'dp-text'},
            {'datapath': 'dp1'},
        ],
        'apcfg': [{'name': 'c2', 'datapath': 'dp2'}],
        'dp': [
            {'name': 'dp1', 'interface-list': 'one'},
            {'name': 'dp2', 'interface-list': 'two'},
            {'name': 'dp-text', 'interface-list': 7},
        ],
    }
    assert interface_lists(tables) == {'w1': 'one', 'w2': 'two'}
    assert interface_lists({}) == {}


# reject lines (AC 9, 10, 12)

REJECT = '{}@{} rejected, forbidden by access-list'


def test_reject_lines_of_both_routers_are_parsed():
    ccr = line('2026-10-13 18:31:18', REJECT.format(A, '2.4GHz-hub-Lynx-1'))
    ax3 = line(
        '2026-10-17 16:38:24',
        f'{B}@5g-apx-lemons(mynet2g) connection rejected, forbidden by '
        'access-list',
    )
    other = line('2026-10-17 16:38:24', f'{B}@w connected')
    hits, cursor = reject_hits([ccr, ax3, other], None, NOW)
    assert hits == [
        ('2026-10-13 18:31:18', A, '2.4GHz-hub-Lynx-1'),
        ('2026-10-17 16:38:24', B, '5g-apx-lemons'),
    ]
    assert cursor == '2026-10-17 16:38:24'


def test_lines_older_than_the_cursor_are_skipped_and_its_own_second_repeats():
    entries = [
        line('2026-10-18 09:00:00', REJECT.format(A, 'w')),
        line('2026-10-18 10:00:00', REJECT.format(B, 'w')),
        line('2026-10-18 10:00:00', REJECT.format(B, 'w')),
        line('2026-10-18 10:00:05', REJECT.format(C, 'w')),
    ]
    hits, cursor = reject_hits(entries, '2026-10-18 10:00:00', NOW)
    assert [h[0] for h in hits] == [
        '2026-10-18 10:00:00', '2026-10-18 10:00:00', '2026-10-18 10:00:05',
    ]
    assert cursor == '2026-10-18 10:00:05'
    assert reject_hits(entries, '2026-10-18 10:00:05', NOW)[1] == (
        '2026-10-18 10:00:05'
    )


def test_a_buffer_that_rotated_past_the_cursor_is_read_whole():
    entries = [line('2026-10-18 09:00:00', REJECT.format(A, 'w'))]
    hits, cursor = reject_hits(entries, '2026-10-11 00:00:00', NOW)
    assert len(hits) == 1 and cursor == '2026-10-18 09:00:00'


def test_a_line_more_than_a_day_ahead_is_ignored_and_the_cursor_stays():
    ahead = line('2026-10-19 12:00:01', REJECT.format(A, 'w'))
    edge = line('2026-10-19 12:00:00', REJECT.format(A, 'w'))
    assert reject_hits([ahead], '2026-10-18 10:00:00', NOW) == (
        [], '2026-10-18 10:00:00',
    )
    assert reject_hits([ahead], None, NOW) == ([], None)
    assert len(reject_hits([edge], None, NOW)[0]) == 1


# the router's own time (AC with ax3 native)

def test_native_times_come_from_accept_rules_only():
    rules = [
        rule(0, last_logged_in='2026-10-18 11:13:45'),
        rule(1, action='reject', last_logged_in='2026-10-18 11:00:00'),
        rule(2),
        {
            k: v for k, v in rule(3, last_logged_in='x').items()
            if k != 'last_logged_in'
        },
    ]
    assert native(rules) == {'*0': '2026-10-18 11:13:45'}


def test_to_rule_reads_last_logged_in_when_it_is_a_log_time():
    base = {'.id': '*1'}
    assert to_rule(base, 'r', 0)['last_logged_in'] is None
    ok = to_rule({**base, 'last-logged-in': '2026-10-18 11:13:45'}, 'r', 0)
    assert ok['last_logged_in'] == '2026-10-18 11:13:45'
    for bad in ('yesterday', 5, None):
        assert to_rule({**base, 'last-logged-in': bad}, 'r', 0)[
            'last_logged_in'
        ] is None


# the store (AC 8, 11, 12, 13, 19)

def test_save_keeps_the_newest_time_and_writes_only_a_change(store):
    rules = [rule(0), rule(1, A)]
    lastused.save(store, 'r1', rules, {'*0': '2026-10-18 10:00:00'}, NOW)
    seen = statements(store)
    lastused.save(store, 'r1', rules, {'*0': '2026-10-18 10:00:00'}, NOW)
    lastused.save(store, 'r1', rules, {'*0': '2026-10-18 09:00:00'}, NOW)
    assert seen == []
    lastused.save(
        store, 'r1', rules, {'*0': '2026-10-18 10:00:01', '*1': T1}, NOW,
    )
    assert len(seen) == 2
    assert used(store) == {'*0': '2026-10-18 10:00:01', '*1': T1}


def test_a_time_more_than_a_day_ahead_is_not_saved(store):
    lastused.save(
        store, 'r1', [rule(0)], {'*0': '2026-10-19 12:00:01'}, NOW,
    )
    assert used(store) == {}
    lastused.save(
        store, 'r1', [rule(0)], {'*0': '2026-10-19 12:00:00'}, NOW,
    )
    assert used(store) == {'*0': '2026-10-19 12:00:00'}


def test_an_edited_rule_loses_its_time_at_once_and_its_row_at_the_next_save(
    store,
):
    lastused.save(store, 'r1', [rule(0, A)], {'*0': T1}, NOW)
    edited = [rule(0, B)]
    assert decorate(store, edited)[0]['last_used'] is None
    assert decorate(store, [rule(0, A)])[0]['last_used'] == T1
    lastused.save(store, 'r1', edited, {}, NOW)
    assert used(store) == {}
    lastused.save(store, 'r1', [rule(0, A)], {'*0': T2}, NOW)
    lastused.save(store, 'r1', [rule(0, A, action='reject')], {}, NOW)
    assert used(store) == {}


def test_a_new_time_replaces_the_row_of_a_changed_rule(store):
    lastused.save(store, 'r1', [rule(0, A)], {'*0': T2}, NOW)
    lastused.save(store, 'r1', [rule(0, B)], {'*0': T1}, NOW)
    assert used(store) == {'*0': T1}


def test_a_rule_gone_from_the_router_loses_its_row_other_devices_keep_theirs(
    store,
):
    lastused.save(store, 'r1', [rule(0), rule(1)], {'*0': T1, '*1': T1}, NOW)
    lastused.save(
        store, 'r2', [rule(0, device='r2')], {'*0': T1}, NOW,
    )
    lastused.save(store, 'r1', [rule(1)], {}, NOW)
    assert used(store) == {'*1': T1}
    assert used(store, 'r2') == {'*0': T1}


def test_decorate_adds_kind_and_the_first_observation(store):
    rules = [rule(0), rule(1, action='reject'), rule(2), rule(3, device='r2')]
    lastused.save(store, 'r1', rules[:3], {'*0': T1, '*1': T2}, NOW)
    store.set_setting(
        lastused.STATE,
        {'r1': {'rej': None, 'since': '2026-10-18 09:00:00'}},
    )
    got = decorate(store, rules)
    assert [(r['last_used'], r['last_used_kind']) for r in got] == [
        (T1, 'allowed'), (T2, 'rejected'), (None, None), (None, None),
    ]
    assert [r['last_used_since'] for r in got] == [
        '2026-10-18 09:00:00', '2026-10-18 09:00:00', '2026-10-18 09:00:00',
        None,
    ]
    assert 'last_used' not in rules[0]


def test_refresh_credits_rejects_and_native_times_and_keeps_the_cursor(store):
    rules = [
        rule(0, A, last_logged_in='2026-10-18 11:13:45'),
        rule(1, action='reject'),
    ]
    entries = [line('2026-10-18 10:31:45', REJECT.format(B, 'w'))]
    lastused.refresh(store, 'r1', rules, {}, entries, NOW)
    assert used(store) == {
        '*0': '2026-10-18 11:13:45', '*1': '2026-10-18 10:31:45',
    }
    assert store.get_setting(lastused.STATE) == {
        'r1': {'rej': '2026-10-18 10:31:45', 'since': '2026-10-18 12:00:00'},
    }
    later = NOW + timedelta(hours=1)
    lastused.refresh(store, 'r1', rules, {}, [], later)
    assert store.get_setting(lastused.STATE)['r1'] == {
        'rej': '2026-10-18 10:31:45', 'since': '2026-10-18 12:00:00',
    }


def test_a_refresh_over_the_same_log_writes_nothing(store):
    rules = [rule(0, last_logged_in='2026-10-18 11:13:45'), rule(1, B)]
    entries = [
        line('2026-10-18 10:31:45', REJECT.format(B, 'w')),
        line('2026-10-18 10:31:45', REJECT.format(B, 'w')),
    ]
    lastused.refresh(store, 'r1', rules, {}, entries, NOW)
    snapshot = (
        store.query('SELECT * FROM rule_use ORDER BY rule_id'),
        store.get_setting(lastused.STATE),
    )
    seen = statements(store)
    lastused.refresh(store, 'r1', rules, {}, entries, NOW)
    assert seen == []
    assert snapshot == (
        store.query('SELECT * FROM rule_use ORDER BY rule_id'),
        store.get_setting(lastused.STATE),
    )


def test_a_refresh_without_reject_lines_keeps_a_null_cursor(store):
    lastused.refresh(store, 'r1', [rule(0)], {}, [], NOW)
    assert store.get_setting(lastused.STATE) == {
        'r1': {'rej': None, 'since': '2026-10-18 12:00:00'},
    }
    assert rej_bound(store, 'r1', NOW) is None


def test_the_rej_bound_never_passes_the_candidate_window(store):
    assert rej_bound(store, 'r1', NOW) is None
    for cursor, bound in (
        ('2026-10-18 10:00:00', '2026-10-18 10:00:00'),
        ('2026-10-18 11:59:00', '2026-10-18 11:00:00'),
    ):
        store.set_setting(
            lastused.STATE, {'r1': {'rej': cursor, 'since': 's'}},
        )
        assert rej_bound(store, 'r1', NOW) == bound
    assert rej_bound(store, 'r2', NOW) is None


def test_values_and_cursor_read_back_after_a_restart(tmp_path):
    path = tmp_path / 'p.db'
    store = Store.open(path)
    lastused.refresh(
        store, 'r1', [rule(0, action='reject')], {},
        [line('2026-10-18 10:31:45', REJECT.format(B, 'w'))], NOW,
    )
    store.conn.close()
    again = Store.open(path)
    assert used(again) == {'*0': '2026-10-18 10:31:45'}
    assert again.get_setting(lastused.STATE)['r1']['rej'] == (
        '2026-10-18 10:31:45'
    )
    again.conn.close()


def test_migration_4_keeps_v3_data_and_a_v6_database_is_refused(tmp_path):
    path = tmp_path / 'v3.db'
    store = Store.open(path)
    store.conn.execute('DROP TABLE rule_use')
    store.conn.execute('DROP TABLE network_members')
    store.conn.execute('DROP TABLE networks')
    store.conn.execute('PRAGMA user_version=3')
    store.set_setting('keep', {'a': 1})
    store.conn.close()
    store = Store.open(path)
    assert store.query('PRAGMA user_version')[0][0] == len(MIGRATIONS) == 5
    assert store.get_setting('keep') == {'a': 1}
    assert store.query('SELECT count(*) FROM rule_use')[0][0] == 0
    store.execute('PRAGMA user_version=6')
    store.conn.close()
    with pytest.raises(AssertionError, match='newer'):
        Store.open(path)


# the router-side bound

def test_time_bound_reads_from_one_second_before_the_cursor():
    assert time_bound('2026-10-18 10:00:00') == (
        ' and time>"2026-10-18 09:59:59"'
    )
    assert time_bound('2026-10-18 00:00:00') == (
        ' and time>"2026-10-17 23:59:59"'
    )
    for bad in (None, '', 'x" ] ; /system reset', 7):
        assert time_bound(bad) == ''
    assert parsed_time('2026-10-18 10:00:00') == '2026-10-18 10:00:00'
    assert parsed_time('2026-10-18') is None


class Recording(Device):
    def __init__(self, capsman):
        super().__init__(None, 'a', 'addr', capsman, 22, 'u', None)
        self.cmds = []

    def run(self, cmd):
        self.cmds.append(cmd)
        return []


@pytest.mark.parametrize('capsman', [True, False])
def test_only_the_rej_and_log_sections_are_bounded(capsman):
    d = Recording(capsman)
    d.read(
        ('acl', 'rej', 'reg', 'log', 'dp'),
        {'rej': '2026-10-18 10:00:00', 'log': '2026-10-18 11:00:00'},
    )
    (script,) = d.cmds
    assert script.count('time>"') == 2
    assert 'message~' in script
    assert 'time>"2026-10-18 09:59:59"] do={:put ("rej "' in script
    assert 'time>"2026-10-18 10:59:59"] do={:put ("log "' in script
    d.read(('rej', 'log'), {'rej': 'junk'})
    d.read(('rej', 'log'))
    assert 'time>' not in d.cmds[1] and 'time>' not in d.cmds[2]
    d.poll('2026-10-18 11:00:00')
    assert d.cmds[3].count('time>"2026-10-18 10:59:59"') == 1
    assert 'proplist=name,vlan-id,interface-list' in script
    assert (
        'proplist=disabled,comment,mac-address,interface,action,'
        'last-logged-in' in script
    ) is (not capsman)


# the captures, end to end through the pure functions (AC 20)

@pytest.mark.parametrize('name', ['ccr', 'ax3'])
def test_the_main_deny_rule_is_credited_from_the_capture(name):
    rules = acl_rules(name, 'r1')
    entries = [
        line(r['time'], r['message']) for r in fixture(f'rej_{name}.json')
    ]
    lists = interface_lists(fixture(f'net_{name}.json'))
    hits, cursor = reject_hits(entries, None, NOW)
    found = credit(rules, lists, hits, 'reject')
    (rule_39,) = (
        r for r in rules if r['comment'] == 'private reject the rest'
    )
    assert found[rule_39['id']] == '2026-10-18 10:31:45' == cursor
    assert all(
        rules[int(i[1:], 16) - 1]['action'] == 'reject' for i in found
    )


def test_the_ax3_native_time_is_taken_and_a_never_matched_rule_stays_empty():
    rules = acl_rules('ax3', 'r1')
    got = native(rules)
    assert got['*1'] == '2026-10-18 11:13:45'
    assert rules[4]['comment'] == 'c20devicexxxxxxxxxxxxx'
    assert '*5' not in got
