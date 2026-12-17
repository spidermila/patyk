from datetime import datetime

from backend_libs.candidates import Candidates

MAC = '02:00:00:00:00:01'


def item(mac, minute, interface='w1', device='r1'):
    return {
        'mac': mac, 'interface': interface, 'detail': 'd', 'device': device,
        'timestamp': datetime(2026, 12, 9, 10, minute),
    }


def test_newest_entry_per_mac_wins_in_any_order():
    c = Candidates()
    c.rebuild(
        [item(MAC, 5, 'new'), item(MAC, 1, 'old'), item(MAC, 3, 'mid')],
        exclude=set(),
    )
    assert [(x['interface'], x['timestamp']) for x in c.get_candidates()] == [
        ('new', '2026-12-09 10:05:00'),
    ]


def test_newer_entry_replaces_older_one():
    c = Candidates()
    c.rebuild([item(MAC, 1, 'a'), item(MAC, 9, 'b')], exclude=set())
    assert c.get_candidates()[0]['interface'] == 'b'


def test_excluded_macs_are_dropped_and_comment_starts_empty():
    c = Candidates()
    c.rebuild([item(MAC, 1), item('02:00:00:00:00:02', 1)], exclude={MAC})
    got = c.get_candidates()
    assert [x['mac'] for x in got] == ['02:00:00:00:00:02']
    assert got[0]['comment'] == ''


def test_the_candidate_keeps_the_device_of_its_newest_log_line():
    c = Candidates()
    c.rebuild(
        [item(MAC, 1, device='r2'), item(MAC, 9, device='r1')], exclude=set(),
    )
    assert [x['device'] for x in c.get_candidates()] == ['r1']
