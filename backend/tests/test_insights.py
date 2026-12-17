import json
import pathlib
from datetime import datetime

import pytest
from backend_libs import insights
from backend_libs.history import History
from backend_libs.logger import Logger
from conftest import REAL_LOAD_OUI

OUI = pathlib.Path(__file__).parent.parent / 'data' / 'oui.tsv'


class Log:
    def __init__(self):
        self.lines = []

    def log(self, severity, device, msg, stdout=False):
        self.lines.append((severity, device, msg))


TABLE = {
    '3C22FB': 'Apple, Inc.',
    '001BC5': 'IEEE Registration Authority',
    '001BC5001': 'OpenRB.com',
    '0050C2F': 'Medium Co',
    '0050C2': 'IEEE Registration Authority',
}


def test_load_oui_skips_bad_lines(tmp_path):
    path = tmp_path / 'oui.tsv'
    path.write_text(
        '# header\n'
        '3C22FB\tApple, Inc.\n'
        '001BC5001\t  OpenRB  \n'
        '3C22F\tshort\n'          # wrong length
        'ZZZZZZ\tnot hex\n'
        '001122\t   \n'           # no name
        'no tab here\n',
        encoding='utf-8',
    )
    log = Log()
    assert insights.load_oui(path, log) == {
        '3C22FB': 'Apple, Inc.', '001BC5001': 'OpenRB',
    }
    assert log.lines == []


@pytest.mark.parametrize('content', ['', '# only a header\n', 'junk\n'])
def test_load_oui_without_vendors_logs_one_error(tmp_path, content):
    path = tmp_path / 'oui.tsv'
    path.write_text(content, encoding='utf-8')
    log = Log()
    assert insights.load_oui(path, log) == {}
    assert len(log.lines) == (1 if content else 0)
    assert all(s == 'error' for s, _, _ in log.lines)


@pytest.mark.parametrize('kind', ['missing', 'binary'])
def test_load_oui_unreadable_file_logs_one_error(tmp_path, kind):
    path = tmp_path / 'oui.tsv'
    if kind == 'binary':
        path.write_bytes(b'\xff\xfe\x00')
    log = Log()
    assert insights.load_oui(path, log) == {}
    assert [s for s, _, _ in log.lines] == ['error']
    assert 'unreadable' in log.lines[0][2]


def test_load_oui_reads_a_file_with_a_bom_and_non_ascii(tmp_path):
    path = tmp_path / 'oui.tsv'
    path.write_bytes('\ufeff3C22FB\tŠkoda Čaj\n'.encode())
    assert insights.load_oui(path, Log()) == {'3C22FB': 'Škoda Čaj'}


def test_load_oui_missing_file_really_logs(tmp_path):
    logger = Logger(str(tmp_path / 'logs'))
    assert insights.load_oui(tmp_path / 'nope.tsv', logger) == {}
    assert 'vendor list unreadable' in logger.log_file.read_text()


def test_shipped_registry_loads_and_knows_apple():
    log = Log()
    table = REAL_LOAD_OUI(OUI, log)
    assert log.lines == []
    assert len(table) > 40000
    assert insights.vendor(table, '3C:22:FB:00:00:01') == 'Apple, Inc.'
    assert OUI.stat().st_size < 2_000_000  # N7: at most 2 MB in the image


def test_longest_prefix_wins():
    assert insights.vendor(TABLE, '00:1B:C5:00:10:00') == 'OpenRB.com'
    assert insights.vendor(TABLE, '00:50:C2:F0:00:00') == 'Medium Co'


def test_a_block_held_by_the_registry_itself_names_no_vendor():
    assert insights.vendor(TABLE, '00:1B:C5:00:20:00') is None
    assert insights.vendor(TABLE, '00:50:C2:E0:00:00') is None


@pytest.mark.parametrize(
    'mac', [
        '3c:22:fb:12:34:56', '3C-22-FB-12-34-56', '3c22.fb12.3456',
        '3C22FB123456',
    ],
)
def test_vendor_accepts_every_mac_form(mac):
    assert insights.vendor(TABLE, mac) == 'Apple, Inc.'


@pytest.mark.parametrize(
    'mac', [
        '44:44:44:00:00:01', 'garbage',
        '', None, 5, ['3C:22:FB:00:00:01'],
    ],
)
def test_vendor_is_none_for_unknown_or_invalid(mac):
    assert insights.vendor(TABLE, mac) is None


def test_private_mac_has_no_vendor_even_if_the_prefix_is_listed():
    table = {'3EAAAA': 'Someone', '02AAAA': 'Someone'}
    assert insights.vendor(table, '02:AA:AA:00:00:01') is None
    assert insights.vendor(table, '3E:AA:AA:00:00:01') is None


@pytest.mark.parametrize(
    'mac,expected', [
        ('02:00:00:00:00:01', True),
        ('DA:A1:19:00:00:01', True),
        ('DE:AD:BE:EF:00:01', True),
        ('3C:22:FB:00:00:01', False),
        ('01:00:5E:00:00:01', False),  # multicast bit is not the local bit
        ('00:00:00:00:00:00', False),
        ('nonsense', False),
        (None, False),
    ],
)
def test_randomized_is_the_locally_administered_bit(mac, expected):
    assert insights.randomized(mac) is expected


GUESSES = [
    ('hostname', 'Robins-iPhone', 'Apple iPhone'),
    ('hostname', 'iPad-von-X', 'Apple iPad'),
    ('hostname', 'MacBook-Pro', 'Apple Mac'),
    ('hostname', 'mac-mini', 'Apple Mac'),
    ('hostname', 'Apple-TV', 'Apple TV / HomePod'),
    ('hostname', 'Galaxy-S23', 'Android phone or tablet'),
    ('hostname', 'DESKTOP-K9M2X4B', 'Windows PC'),
    ('hostname', 'ESP_A1B2C3', 'ESP-based IoT device'),
    ('hostname', 'esp32-cam', 'ESP-based IoT device'),
    ('hostname', 'shelly1pm-AABBCC', 'Shelly smart relay/plug'),
    ('hostname', 'tasmota-1234', 'Tasmota IoT device'),
    ('hostname', 'NPI1A2B3C', 'HP printer'),
    ('hostname', 'BRW0123456789AB', 'Brother printer'),
    ('hostname', 'Chromecast', 'Google Cast / Nest device'),
    ('hostname', 'LGwebOSTV', 'Smart TV'),
    ('hostname', 'raspberrypi', 'Raspberry Pi'),
    ('class_id', 'android-dhcp-14', 'Android device'),
    ('class_id', 'MSFT 5.0', 'Windows PC'),
    ('class_id', 'dhcpcd-9.4.1', 'Linux or Android device'),
    ('class_id', 'udhcp 1.24.1', 'embedded Linux (IoT, camera, router)'),
    ('class_id', 'HP LaserJet 400', 'HP printer'),
    ('vendor', 'Espressif Inc.', 'IoT device (Espressif Wi-Fi chip)'),
    ('vendor', 'Shelly Group', 'smart-home device'),
    ('vendor', 'Apple, Inc.', 'Apple device'),
    ('vendor', 'Raspberry Pi Trading Ltd', 'Raspberry Pi'),
    ('vendor', 'Brother Industries', 'printer or office device'),
    (
        'vendor', 'Intel Corporate',
        'PC/laptop or device with a generic Wi-Fi module',
    ),
]


@pytest.mark.parametrize('field,value,expected', GUESSES)
def test_every_guess_rule(field, value, expected):
    args = {'vendor_name': None, 'hostname': None, 'class_id': None}
    args[{'vendor': 'vendor_name'}.get(field, field)] = value
    assert insights.guess(**args, private=False) == expected


def test_guess_rule_table_is_all_covered():
    assert len(GUESSES) >= len(insights.GUESS_RULES)
    covered = {
        next(
            i for i, (f, p, _) in enumerate(insights.GUESS_RULES)
            if f == field and p.search(value)
        )
        for field, value, _ in GUESSES
    }
    assert covered == set(range(len(insights.GUESS_RULES)))


def test_guess_prefers_hostname_then_class_id_then_vendor():
    assert insights.guess(
        'Apple, Inc.', 'Robins-iPhone', 'udhcp 1', False,
    ) == 'Apple iPhone'
    assert insights.guess('Apple, Inc.', 'x', 'udhcp 1', False) == (
        'embedded Linux (IoT, camera, router)'
    )
    assert insights.guess('Apple, Inc.', 'x', None, False) == 'Apple device'


def test_guess_none_without_a_match_and_private_fallback():
    assert insights.guess('Unknown Co', 'host', 'x', False) is None
    assert insights.guess(None, None, None, False) is None
    assert insights.guess(None, None, None, True) == (
        'phone, tablet or laptop using a private MAC'
    )
    assert insights.guess(None, 'iPhone-x', None, True) == 'Apple iPhone'


# ---- network topology, from sample router rows ----

FIXTURES = pathlib.Path(__file__).parent / 'fixtures'


def net(name):
    return json.loads((FIXTURES / f'net_{name}.json').read_text())


ORDER = ['ccr', 'ax3']
CAPTURE = {'ccr': net('ccr'), 'ax3': net('ax3')}


@pytest.fixture
def topo():
    return insights.topology(CAPTURE, ORDER)


def test_ccr_interface_to_configuration_to_datapath_to_vlan_comment(topo):
    assert insights.ap_network(topo, 'ccr', '2.4GHz-hub-Sauna-1-2') == {
        'vlan_id': 190, 'label': 'IOT', 'ssid': 'mynet-iot',
    }
    assert insights.ap_network(topo, 'ccr', '2.4GHz-AP-Lynx-1') == {
        'vlan_id': 131, 'label': 'private', 'ssid': 'mynet2g',
    }


def test_the_dhcp_router_names_the_vlan_not_the_ax3_comment(topo):
    # ax3 says `Guest VLAN`, the ccr (which serves the network) `guests`
    assert insights.ap_network(topo, 'ax3', 'wifi141-2g') == {
        'vlan_id': 141, 'label': 'guests', 'ssid': 'mynet-obstacle',
    }
    assert topo.labels == {131: 'private', 141: 'guests', 190: 'IOT'}


def test_the_authority_wins_whatever_the_config_order():
    topo = insights.topology(CAPTURE, ['ax3', 'ccr'])
    assert topo.labels == {131: 'private', 141: 'guests', 190: 'IOT'}


def test_ax3_inline_datapath_vlan_id_is_used_first(topo):
    assert insights.ap_network(
        topo, 'ax3', '2g-2g-apx-lemons--virtual2',
    ) == {'vlan_id': 190, 'label': 'IOT', 'ssid': 'mynet-iot'}
    assert insights.ap_network(topo, 'ax3', 'wifi131-5g')['label'] == (
        'private'
    )


def test_a_vlan_without_a_serving_router_takes_the_first_comment_in_order():
    rows = {
        'a': {'vlan': [{'name': 'V9', 'vlan-id': 9, 'comment': 'Lab VLAN'}]},
        'b': {'vlan': [{'name': 'V9', 'vlan-id': 9, 'comment': 'other'}]},
    }
    assert insights.topology(rows, ['a', 'b']).labels == {9: 'Lab'}
    assert insights.topology(rows, ['b', 'a']).labels == {9: 'other'}


def test_a_vlan_without_a_comment_has_no_label_but_keeps_its_id():
    rows = {
        'a': {
            'vlan': [{'name': 'V5', 'vlan-id': 5, 'comment': ' VLAN '}],
            'ap': [{'name': 'w', 'datapath.vlan-id': 5}],
        },
    }
    topo = insights.topology(rows, ['a'])
    assert topo.labels == {}
    assert insights.ap_network(topo, 'a', 'w') == {
        'vlan_id': 5, 'label': None, 'ssid': None,
    }


def ap_topo(ap, apcfg=(), dp=()):
    rows = {'a': {'ap': [ap], 'apcfg': list(apcfg), 'dp': list(dp)}}
    return insights.topology(rows, ['a'])


@pytest.mark.parametrize(
    'ap,apcfg,dp,expected', [
        # datapath named by the interface itself
        (
            {'name': 'w', 'datapath': 'd1'}, [], [
                {'name': 'd1', 'vlan-id': 7},
            ],
            (7, None),
        ),
        # configuration with an inline vlan id, ssid kept
        (
            {'name': 'w', 'configuration': 'c'},
            [{'name': 'c', 'ssid': 's', 'datapath.vlan-id': 8}], [], (8, 's'),
        ),
        # configuration naming a datapath
        (
            {'name': 'w', 'configuration': 'c'},
            [{'name': 'c', 'ssid': 's', 'datapath': 'd'}],
            [{'name': 'd', 'vlan-id': '9'}], (9, 's'),
        ),
        # the interface wins over its configuration
        (
            {'name': 'w', 'configuration': 'c', 'datapath.vlan-id': 1},
            [{'name': 'c', 'datapath.vlan-id': 2}], [], (1, None),
        ),
    ],
)
def test_every_step_of_the_derivation_chain(ap, apcfg, dp, expected):
    got = insights.ap_network(ap_topo(ap, apcfg, dp), 'a', 'w')
    assert (got['vlan_id'], got['ssid']) == expected


@pytest.mark.parametrize(
    'ap,apcfg,dp', [
        ({'name': 'w'}, [], []),
        ({'name': 'w', 'configuration': 'missing'}, [], []),
        ({'name': 'w', 'datapath': 'missing'}, [], []),
        ({'name': 'w', 'datapath': 'd'}, [], [{'name': 'd'}]),
        ({'name': 'w', 'datapath': 'd'}, [], [{'name': 'd', 'vlan-id': 'x'}]),
        ({'name': 'w', 'datapath.vlan-id': True}, [], []),
        ({'name': 'w', 'datapath': 5, 'configuration': ['c']}, [], []),
    ],
)
def test_nothing_resolving_gives_none_not_a_guess(ap, apcfg, dp):
    assert insights.ap_network(ap_topo(ap, apcfg, dp), 'a', 'w') is None


@pytest.mark.parametrize(
    'device,interface', [
        ('a', 'other'), ('nodevice', 'w'), (None, 'w'), ('a', None),
        ('a', ''),
    ],
)
def test_an_unknown_device_or_interface_has_no_network(device, interface):
    topo = ap_topo({'name': 'w', 'datapath.vlan-id': 5})
    assert insights.ap_network(topo, device, interface) is None


def test_dhcp_server_to_vlan_interface_to_comment(topo):
    iot = {'vlan_id': 190, 'label': 'IOT', 'ssid': None}
    assert insights.server_network(topo, 'iot-dhcp', 'ccr') == iot
    assert insights.server_network(topo, 'iot-dhcp') == iot
    assert insights.server_network(topo, 'guest-dhcp')['label'] == 'guests'
    assert insights.server_network(topo, 'private-dhcp')['vlan_id'] == 131


def test_a_dhcp_server_on_a_plain_interface_has_no_vlan():
    rows = {
        'a': {
            'dhcp': [{'name': 's', 'interface': 'bridge'}],
            'vlan': [{'name': 'V1', 'vlan-id': 1, 'comment': 'x'}],
        },
    }
    topo = insights.topology(rows, ['a'])
    assert insights.server_network(topo, 's') == {
        'vlan_id': None, 'label': None, 'ssid': None,
    }


@pytest.mark.parametrize(
    'server,device', [
        ('nope', None), (None, None), ('iot-dhcp', 'ax3'),
        ('iot-dhcp', 'nodevice'),
    ],
)
def test_an_unknown_dhcp_server_has_no_network(topo, server, device):
    assert insights.server_network(topo, server, device) is None


def test_odd_rows_never_raise():
    rows = {
        'a': {
            'vlan': [
                {'name': 5, 'vlan-id': 1}, {'name': 'V', 'comment': 'x'},
                {'name': 'W', 'vlan-id': 'x', 'comment': 5},
            ],
            'dhcp': [{'name': 'd', 'interface': ['V']}, {'name': None}],
            'ap': [{'name': 'w', 'datapath': {}, 'configuration': 5}],
        },
    }
    topo = insights.topology(rows, ['a', 'missing'])
    assert topo.labels == {}
    assert insights.ap_network(topo, 'a', 'w') is None
    assert insights.server_network(topo, 'd') == {
        'vlan_id': None, 'label': None, 'ssid': None,
    }


@pytest.mark.parametrize(
    'value,expected', [
        (131, 131), ('190', 190), (0, 0), (True, None), ('1a', None),
        ('', None), ('١٢', None), (5.0, None), (None, None),
        ([1], None),
    ],
)
def test_vlan_id_forms(value, expected):
    assert insights.vlan_id(value) == expected


@pytest.mark.parametrize(
    'comment,expected', [
        ('IOT VLAN', 'IOT'), ('Guest VLAN', 'Guest'),
        ('Private VLAN', 'Private'),
        ('private', 'private'), ('vlan 12', '12'), ('  - IOT, ', 'IOT'),
        ('VLANs and more', 'and more'), ('myvlan', 'myvlan'),
        ('', None), ('VLAN', None), (' ; ', None), (5, None), (None, None),
    ],
)
def test_vlan_label_drops_the_word_vlan_and_punctuation(comment, expected):
    assert insights.vlan_label(comment) == expected


# ---- live leases ----

NOW = datetime(2026, 12, 16, 12, 0, 0)
LEASE = {
    '.id': '*1', 'address': '203.0.113.225', 'comment': 'peter.lan',
    'dynamic': False, 'host-name': 'Peter', 'last-seen': '1h',
    'mac-address': '3c:22:fb:00:00:01', 'server': 'iot-dhcp',
    'status': 'bound', 'class-id': 'udhcp 1.24.1',
}


def test_a_lease_with_an_absurd_age_keeps_the_others():
    huge = {
        **LEASE, 'mac-address': '3c:22:fb:00:00:02',
        'last-seen': '99999999w',
    }
    junk = {**LEASE, 'mac-address': '3c:22:fb:00:00:03', 'last-seen': 'x'}
    got = insights.lease_rows([huge, junk, LEASE], 'ccr', NOW)
    assert [(r['mac'][-2:], r['seen']) for r in got] == [
        ('02', None), ('03', None), ('01', '2026-12-16 11:00:00'),
    ]


def test_a_lease_row_is_normalised():
    (lease,) = insights.lease_rows([LEASE], 'ccr', NOW)
    assert lease == {
        'mac': '3C:22:FB:00:00:01', 'device': 'ccr', 'ip': '203.0.113.225',
        'hostname': 'Peter', 'server': 'iot-dhcp', 'status': 'bound',
        'class_id': 'udhcp 1.24.1', 'comment': 'peter.lan', 'kind': 'static',
        'seen': '2026-12-16 11:00:00',
    }


@pytest.mark.parametrize(
    'dynamic,kind', [
        (False, 'static'), ('no', 'static'), ('false', 'static'),
        ('No', 'static'), (True, 'dynamic'), ('yes', 'dynamic'),
        ('true', 'dynamic'), ('YES', 'dynamic'), ('maybe', 'unknown'),
        (None, 'unknown'), (0, 'unknown'), ([], 'unknown'),
    ],
)
def test_lease_kind_matrix(dynamic, kind):
    (lease,) = insights.lease_rows([{**LEASE, 'dynamic': dynamic}], 'r', NOW)
    assert lease['kind'] == kind


def test_a_lease_without_the_dynamic_key_is_unknown():
    row = {k: v for k, v in LEASE.items() if k != 'dynamic'}
    assert insights.lease_rows([row], 'r', NOW)[0]['kind'] == 'unknown'


def test_a_never_used_lease_is_kept_without_a_time_and_a_bad_mac_is_not():
    rows = [
        {**LEASE, 'last-seen': 'never'},
        {**LEASE, 'mac-address': 'junk'},
        {**LEASE, 'mac-address': None},
    ]
    (lease,) = insights.lease_rows(rows, 'r', NOW)
    assert lease['seen'] is None


ODD: list = [None, 5, True, [], {}, '', 'x']


@pytest.mark.parametrize('value', ODD)
@pytest.mark.parametrize('field', list(LEASE))
def test_lease_rows_survive_any_json_value_in_any_field(field, value):
    for rows in ([{**LEASE, field: value}], [{**LEASE, field: value}] * 2):
        for lease in insights.lease_rows(rows, 'r', NOW):
            assert set(lease) >= {'mac', 'kind', 'seen'}
    row = {k: v for k, v in LEASE.items() if k != field}
    assert len(insights.lease_rows([row], 'r', NOW)) == (
        field != 'mac-address'
    )


def lease(status, seen, device):
    return {'status': status, 'seen': seen, 'device': device}


def test_pick_lease_prefers_bound_then_newest_then_first_router():
    waiting_new = lease('waiting', '2026-12-16 11:00:00', 'a')
    bound_old = lease('bound', '2026-12-01 11:00:00', 'b')
    bound_new = lease('bound', '2026-12-10 11:00:00', 'c')
    bound_never = lease('bound', None, 'd')
    twin = lease('bound', '2026-12-10 11:00:00', 'e')
    assert insights.pick_lease([waiting_new, bound_old]) is bound_old
    assert insights.pick_lease([bound_old, bound_new]) is bound_new
    assert insights.pick_lease([bound_never, bound_old]) is bound_old
    assert insights.pick_lease([bound_new, twin]) is bound_new
    assert insights.pick_lease([twin, bound_new]) is twin
    assert insights.pick_lease([waiting_new]) is waiting_new
    assert insights.pick_lease([]) is None


# ---- history and enrich ----

class Rig:
    def __init__(self, store, **kw):
        self.log = Log()
        self.history = History(store, 200)
        self.store = store
        self.kw = {
            'oui': TABLE, 'net_rows': CAPTURE, 'leases_now': {},
            'order': ORDER, **kw,
        }

    def ctx(self, **over):
        return insights.Ctx(
            self.store, self.history, logger=self.log, **{**self.kw, **over},
        )


@pytest.fixture
def rig(store):
    return Rig(store)


def sight(store, mac, **kw):
    cols = {
        'first_seen': '2026-01-01 00:00:00',
        'last_seen': '2026-12-10 10:00:00',
        'device': 'ccr', 'ap': '2.4GHz-hub-Sauna-1-2', 'ssid': 'mynet-iot',
        'signal': -60, **kw,
    }
    store.execute(
        f'INSERT INTO sightings (mac, {", ".join(cols)}) '
        f'VALUES (?, {", ".join("?" * len(cols))})', (mac, *cols.values()),
    )


def decide(rig, summary, n=[0]):
    n[0] += 1
    rig.history.save({'r': [{'n': n[0]}]}, None, {'summary': summary})


M1 = '3C:22:FB:00:00:01'
M2 = '3C:22:FB:00:00:02'
M3 = 'DA:A1:19:00:00:03'


def cand(mac, device='ccr', interface='2.4GHz-hub-Sauna-1-2'):
    return {
        'mac': mac, 'interface': interface, 'detail': 'd',
        'timestamp': 't', 'device': device, 'comment': '',
    }


def test_history_of_a_mac_seen_before(rig, store):
    sight(
        store, M1, ip='203.0.113.225', hostname='Peter', lease_status='bound',
        lease_seen='2026-12-10 09:00:00', lease_server='iot-dhcp',
        class_id='udhcp 1',
    )
    for i in range(3):
        store.execute(
            "INSERT INTO sessions (mac, device, ap, started, last_seen) "
            "VALUES (?, 'ccr', 'x', ?, 'b')", (M1, f'2026-12-0{i + 1}'),
        )
    decide(rig, f'accept {M1}')
    decide(rig, f'reject {M1}')
    decide(rig, f'accept {M2}')
    (got,) = insights.enrich([cand(M1)], rig.ctx())
    h = got['history']
    assert h['seen_before'] is True
    assert (h['first_seen'], h['last_seen']) == (
        '2026-01-01 00:00:00', '2026-12-10 10:00:00',
    )
    assert (h['last_device'], h['last_ap'], h['last_ssid']) == (
        'ccr', '2.4GHz-hub-Sauna-1-2', 'mynet-iot',
    )
    assert h['last_signal'] == -60 and h['sessions'] == 3
    assert h['last_network'] == {
        'vlan_id': 190, 'label': 'IOT', 'ssid': 'mynet-iot',
    }
    assert h['past_lease'] == {
        'ip': '203.0.113.225', 'hostname': 'Peter', 'server': 'iot-dhcp',
        'class_id': 'udhcp 1', 'seen': '2026-12-10 09:00:00',
        'network': {'vlan_id': 190, 'label': 'IOT', 'ssid': None},
    }
    assert [d['summary'] for d in h['decisions']] == [
        f'reject {M1}', f'accept {M1}',
    ]
    assert h['last_decision']['action'] == 'reject'
    assert h['last_decision']['time'] == h['decisions'][0]['time']


def test_a_mac_nobody_knows_has_an_explicit_empty_history(rig):
    (got,) = insights.enrich([cand(M3)], rig.ctx())
    assert got['history'] == {
        'seen_before': False, 'first_seen': None, 'last_seen': None,
        'last_device': None, 'last_ap': None, 'last_ssid': None,
        'last_signal': None, 'last_network': None, 'sessions': 0,
        'past_lease': None, 'decisions': [], 'last_decision': None,
    }


def test_seen_before_from_a_snapshot_alone_or_sessions_alone(rig, store):
    decide(rig, f'reject {M1}')
    store.execute(
        "INSERT INTO sessions (mac, device, ap, started, last_seen) "
        "VALUES (?, 'ccr', 'x', 'a', 'b')", (M2,),
    )
    one, two, three = insights.enrich(
        [cand(M1), cand(M2), cand(M3)], rig.ctx(),
    )
    assert [c['history']['seen_before'] for c in (one, two, three)] == [
        True, True, False,
    ]
    assert one['history']['last_decision']['action'] == 'reject'
    assert two['history']['sessions'] == 1


def test_a_summary_that_only_mentions_the_mac_is_no_decision(rig):
    decide(rig, f'add master rule {M1}')
    (got,) = insights.enrich([cand(M1)], rig.ctx())
    assert got['history']['seen_before'] is True
    assert len(got['history']['decisions']) == 1
    assert got['history']['last_decision'] is None


def test_decisions_are_the_newest_five(rig):
    for _ in range(7):
        decide(rig, f'accept {M1}')
    (got,) = insights.enrich([cand(M1)], rig.ctx())
    assert len(got['history']['decisions']) == insights.LIST_DECISIONS


def test_a_trigger_summary_that_is_unreadable_or_not_text_is_skipped(
    rig, store,
):
    for trigger in ('not json', '{"nosummary": 1}', '[1]', '{"summary": 5}'):
        store.execute(
            "INSERT INTO snapshots VALUES (?, 't', ?, 'h', '{}', NULL, '{}')",
            (f'id{trigger[:3]}{len(trigger)}', trigger),
        )
    (got,) = insights.enrich([cand(M1)], rig.ctx())
    assert got['history']['seen_before'] is False


def test_history_only_looks_at_the_snapshots_it_keeps(rig):
    decide(rig, f'accept {M1}')
    decide(rig, f'accept {M2}')
    decide(rig, f'accept {M3}')
    rig.history.limit = 2
    (got,) = insights.enrich([cand(M1)], rig.ctx())
    assert got['history']['decisions'] == []


def test_hostname_peers_ignore_case_the_mac_itself_and_empty_names(rig, store):
    sight(store, M1, hostname='Peter')
    sight(store, M2, hostname='PETER')
    sight(store, M3, hostname='')
    sight(store, 'DA:A1:19:00:00:04', hostname='peter')
    sight(store, 'DA:A1:19:00:00:05', hostname='other')
    got = {
        c['mac']: c['device_info']['others_with_hostname']
        for c in insights.enrich([cand(M1), cand(M2), cand(M3)], rig.ctx())
    }
    assert got == {
        M1: [M2, 'DA:A1:19:00:00:04'],
        M2: [M1, 'DA:A1:19:00:00:04'],
        M3: [],
    }


def test_hostname_peers_are_at_most_five(rig, store):
    for i in range(8):
        sight(store, f'DA:A1:19:00:01:{i:02X}', hostname='same')
    named = {**LEASE, 'host-name': 'same', 'mac-address': M1}
    leases = {'ccr': insights.lease_rows([named], 'ccr', NOW)}
    (got,) = insights.enrich([cand(M1)], rig.ctx(leases_now=leases))
    assert len(got['device_info']['others_with_hostname']) == 5


def test_a_live_lease_names_the_device_and_beats_the_stored_hostname(
    rig, store,
):
    sight(store, M1, hostname='old-name', class_id='old-class')
    leases = {
        'ccr': insights.lease_rows([LEASE], 'ccr', NOW), 'ax3': [],
    }
    (got,) = insights.enrich([cand(M1)], rig.ctx(leases_now=leases))
    assert got['lease'] == {
        'ip': '203.0.113.225', 'hostname': 'Peter', 'server': 'iot-dhcp',
        'status': 'bound', 'kind': 'static', 'class_id': 'udhcp 1.24.1',
        'comment': 'peter.lan', 'seen': '2026-12-16 11:00:00',
        'device': 'ccr',
        'network': {'vlan_id': 190, 'label': 'IOT', 'ssid': None},
    }
    assert got['lease_state'] == 'found'
    info = got['device_info']
    assert (info['hostname'], info['class_id']) == ('Peter', 'udhcp 1.24.1')
    assert info['vendor'] == 'Apple, Inc.'
    assert info['randomized'] is False
    assert info['guess'] == 'embedded Linux (IoT, camera, router)'


def test_without_a_live_lease_the_stored_hostname_and_class_id_are_used(
    rig, store,
):
    sight(store, M1, hostname='Robins-iPhone', class_id='')
    leases = {'ccr': [], 'ax3': []}
    (got,) = insights.enrich([cand(M1)], rig.ctx(leases_now=leases))
    assert got['lease'] is None and got['lease_state'] == 'none'
    info = got['device_info']
    assert (info['hostname'], info['class_id']) == ('Robins-iPhone', None)
    assert info['guess'] == 'Apple iPhone'


def test_lease_state_is_unknown_when_a_router_lease_read_failed(rig):
    for leases in (
        {'ccr': [], 'ax3': None}, {'ccr': []}, {},
    ):
        (got,) = insights.enrich([cand(M1)], rig.ctx(leases_now=leases))
        assert got['lease'] is None and got['lease_state'] == 'unknown'
    leases = {'ccr': insights.lease_rows([LEASE], 'ccr', NOW), 'ax3': None}
    (got,) = insights.enrich([cand(M1)], rig.ctx(leases_now=leases))
    assert got['lease_state'] == 'found'


def test_a_lease_on_another_router_than_the_rejecting_one_is_found(rig):
    # AC10: the ax3 rejects, the ccr serves DHCP
    leases = {'ccr': insights.lease_rows([LEASE], 'ccr', NOW), 'ax3': []}
    (got,) = insights.enrich(
        [cand(M1, 'ax3', 'wifi141-2g')], rig.ctx(leases_now=leases),
    )
    assert got['network']['label'] == 'guests'
    assert got['lease']['device'] == 'ccr'
    assert got['lease']['network']['label'] == 'IOT'


def test_a_private_mac_has_no_vendor_and_gets_the_private_guess(rig):
    (got,) = insights.enrich([cand(M3)], rig.ctx())
    info = got['device_info']
    assert info['vendor'] is None and info['randomized'] is True
    assert info['guess'] == 'phone, tablet or laptop using a private MAC'
    assert info['others_with_hostname'] == []


def test_enrich_keeps_the_base_fields_and_adds_only_the_new_ones(rig):
    c = cand(M1)
    (got,) = insights.enrich([c], rig.ctx())
    assert {k: got[k] for k in insights.BASE_KEYS} == c
    assert set(got) - set(insights.BASE_KEYS) == {
        'network', 'lease', 'lease_state', 'history', 'device_info',
    }
    assert insights.enrich([], rig.ctx()) == []


def test_enrich_does_not_mutate_its_input(rig):
    c = cand(M1)
    before = dict(c)
    insights.enrich([c], rig.ctx())
    assert c == before


def count_statements(rig, store, n):
    seen = []
    store.conn.set_trace_callback(seen.append)
    macs = [f'DA:A1:19:{i // 256:02X}:{i % 256:02X}:01' for i in range(n)]
    insights.enrich([cand(m) for m in macs], rig.ctx())
    store.conn.set_trace_callback(None)
    return seen


def test_history_costs_four_statements_whatever_the_candidate_count(
    rig, store,
):
    decide(rig, f'accept {M1}')
    one = count_statements(rig, store, 1)
    hundred = count_statements(rig, store, 100)
    assert len(one) == len(hundred) == 4
    assert all(s.lstrip().upper().startswith('SELECT') for s in hundred)


def boom(*a, **k):
    raise RuntimeError('boom')


def test_a_failing_history_source_empties_only_the_history(
    rig, store, monkeypatch,
):
    monkeypatch.setattr(store, 'query', boom)
    leases = {'ccr': insights.lease_rows([LEASE], 'ccr', NOW), 'ax3': []}
    (got,) = insights.enrich([cand(M1)], rig.ctx(leases_now=leases))
    assert got['history'] is None
    assert got['device_info']['others_with_hostname'] == []
    assert got['device_info']['vendor'] == 'Apple, Inc.'
    assert got['device_info']['hostname'] == 'Peter'
    assert got['network']['label'] == 'IOT'
    assert got['lease']['ip'] == '203.0.113.225'
    assert [(s, d) for s, d, _ in rig.log.lines] == [('error', 'insights')]
    assert rig.log.lines[0][2].startswith('history failed')


def test_a_failing_topology_empties_every_network_but_not_the_rest(
    rig, store, monkeypatch,
):
    sight(store, M1, lease_seen='2026-12-10 09:00:00', lease_server='iot-dhcp')
    monkeypatch.setattr(insights, 'topology', boom)
    leases = {'ccr': insights.lease_rows([LEASE], 'ccr', NOW), 'ax3': []}
    (got,) = insights.enrich([cand(M1)], rig.ctx(leases_now=leases))
    assert got['network'] is None
    assert got['lease']['network'] is None and got['lease']['ip']
    assert got['history']['last_network'] is None
    assert got['history']['past_lease']['network'] is None
    assert got['history']['seen_before'] is True
    assert [m[:16] for _, _, m in rig.log.lines] == ['network topology']


def test_a_failing_lease_lookup_leaves_the_lease_unknown(rig):
    class Broken(dict):
        def get(self, *a):
            raise RuntimeError('boom')

    (got,) = insights.enrich([cand(M1)], rig.ctx(leases_now=Broken()))
    assert got['lease'] is None and got['lease_state'] == 'unknown'
    assert got['network']['label'] == 'IOT'
    assert [m[:11] for _, _, m in rig.log.lines] == ['lease looku']


def test_no_source_touches_the_network(rig, monkeypatch):
    import socket
    monkeypatch.setattr(socket.socket, 'connect', boom)
    monkeypatch.setattr(socket, 'create_connection', boom)
    monkeypatch.setattr(socket, 'getaddrinfo', boom)
    (got,) = insights.enrich([cand(M1)], rig.ctx())
    assert got['device_info']['vendor'] == 'Apple, Inc.'
    assert rig.log.lines == []
