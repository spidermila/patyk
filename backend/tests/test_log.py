from datetime import datetime
from datetime import timedelta

from backend_libs.log import Logs

MSG = 'aa:bb:cc:dd:ee:ff@wifi-2g.1 rejected, forbidden by access-list'


def recent(msg=MSG):
    return [(datetime.now(), msg)]


def test_ingest_replaces_device_log():
    logs = Logs()
    for _ in range(10):
        logs.ingest('r1', recent())
    assert len(logs.logs) == 1
    assert len(logs.get_candidate_data()) == 1


def test_a_rejection_is_a_candidate_for_an_hour():
    logs = Logs()
    now = datetime.now()
    logs.ingest(
        'r1', [
            (now - timedelta(minutes=50), MSG),
            (now - timedelta(minutes=70), MSG),
        ],
    )
    assert len(logs.get_candidate_data()) == 1


def test_empty_first_device_does_not_hide_second():
    logs = Logs()
    logs.ingest('r1', [])
    logs.ingest('r2', recent())
    data = logs.get_candidate_data()
    assert [c['mac'] for c in data] == ['AA:BB:CC:DD:EE:FF']
    assert data[0]['interface'] == 'wifi-2g.1'


def detail(msg):
    logs = Logs()
    logs.ingest('r1', recent(msg))
    return logs.get_candidate_data()


def test_legacy_detail_has_no_rejected_prefix():
    assert detail(MSG)[0]['detail'] == 'forbidden by access-list'


# Synthetic: the real wifi-qcom debug wording is not captured yet.
def test_wifi_rejection_line_with_parenthesised_interface():
    msg = '02:00:00:00:00:01@2g-ap1(wifi2g) rejected, forbidden by access-list'
    data = detail(msg)
    assert data[0]['mac'] == '02:00:00:00:00:01'
    assert data[0]['interface'] == '2g-ap1(wifi2g)'


def test_wifi_line_without_rejected_word_but_access_list():
    data = detail('02:00:00:00:00:01@wifi131-2g denied by access-list')
    assert [c['mac'] for c in data] == ['02:00:00:00:00:01']


def test_connect_and_disconnect_lines_are_not_candidates():
    assert detail(
        '02:00:00:00:00:01@2g-ap1(wifi2g) connected, signal strength -26',
    ) == []
    assert detail(
        '02:00:00:00:00:01@2g-ap1(wifi2g) disconnected, connection lost',
    ) == []


def test_rejected_prefix_only_stripped_at_start():
    assert detail(
        '02:00:00:00:00:01@wifi1 disconnected, access list rejected',
    )[0]['detail'] == 'disconnected, access list rejected'


def test_audit_lines_are_not_candidates():
    for msg in (
        'wifi access-list rule added by ssh-cmd:u@h (*58 = /interface wifi '
        'access-list add action=reject mac-address=AA:BB:CC:DD:EE:FF)',
        'caps-man access-list rule added by ssh-cmd:u@h (*58 = /caps-man '
        'access-list add action=reject mac-address=AA:BB:CC:DD:EE:FF)',
    ):
        assert detail(msg) == []


def test_candidate_data_names_the_device_whose_log_it_came_from():
    logs = Logs()
    logs.ingest('r1', [])
    logs.ingest('r2', recent())
    assert [c['device'] for c in logs.get_candidate_data()] == ['r2']
