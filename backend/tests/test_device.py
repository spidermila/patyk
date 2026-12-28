import json
import socket
from datetime import datetime

import paramiko
import pytest
from backend_libs import device as device_module
from backend_libs.config import Config
from backend_libs.device import CORE
from backend_libs.device import decode_line
from backend_libs.device import Device
from backend_libs.device import INSIGHT
from backend_libs.device import LEASE_PROPLIST
from backend_libs.device import NET_KEYS
from backend_libs.device import parse_rows
from backend_libs.device import parse_tagged
from backend_libs.device import RouterError
from backend_libs.device import RouterUnreachable
from backend_libs.device import to_log_entry
from backend_libs.device import to_rule
from backend_libs.logger import Logger
from backend_libs.sightings import merge
from conftest import Fake
from conftest import markers

MAC = '02:00:00:00:00:01'

CAPSMAN = '\n'.join(
    [
        '{".id":"*A1","action":"accept","comment":"Device A",'
        '"disabled":false,"interface":"guests",'
        '"mac-address":"02:00:00:00:00:01"}',
        '{".id":"*B2","action":"reject","comment":"Device B",'
        '"disabled":true,"interface":"wifi-2g.1",'
        '"mac-address":"02:00:00:00:00:02"}',
        '{".id":"*C3","interface":"bridge.10"}',
        '{".id":"*D4","action":"reject","interface":"private"}',
    ],
)

WIFI_NO_TRAILING_NEWLINE = '\n'.join(
    [
        '{".id":"*E5","action":"reject","disabled":true,'
        '"mac-address":"02:00:00:00:00:02"}',
        '{".id":"*F6","action":"accept","interface":"guests",'
        '"mac-address":"02:00:00:00:00:03"}',
        '{".id":"*17","action":"accept","mac-address":"02:00:00:00:00:04"}',
    ],
)


def rules(text, device='r1'):
    rows = parse_rows(text.split('\n'))
    return [to_rule(r, device, n) for n, r in enumerate(rows)]


def test_wifi_without_trailing_newline_gives_all_rows():
    r = rules(WIFI_NO_TRAILING_NEWLINE)
    assert [x['number'] for x in r] == [0, 1, 2]
    assert [x['disabled'] for x in r] == [True, False, False]
    assert r[1]['interface'] == 'guests'
    assert r[2]['interface'] == ''
    assert r[2]['id'] == '*17'


def test_capsman_fields_and_defaults():
    r = rules(CAPSMAN)
    assert r[1]['interface'] == 'wifi-2g.1'
    assert r[2]['interface'] == 'bridge.10'
    assert r[2]['action'] == 'accept'
    assert r[2]['comment'] == ''
    assert r[2]['mac'] == ''
    assert r[3]['mac'] == ''
    assert r[0]['disabled'] is False


def test_disabled_string_is_bool():
    row = {'.id': '*1', 'disabled': 'true'}
    assert to_rule(row, 'r1', 0)['disabled'] is True


def test_comment_with_special_characters_survives():
    comment = 'a "quoted"; b\nsecond line \\ end'
    line = json.dumps({'.id': '*1', 'comment': comment})
    assert rules(line)[0]['comment'] == comment


def test_error_line_raises():
    with pytest.raises(RouterError):
        parse_rows(['no such item (4) (/caps-man/access-list/set; line 1)'])


def test_blank_lines_are_skipped():
    assert parse_rows(['', '   ']) == []


def entry(time):
    return to_log_entry({'message': 'm', 'time': time})


def test_log_time_full_format():
    assert entry(
        '2026-10-04 11:22:33',
    ) == (datetime(2026, 10, 4, 11, 22, 33), 'm')


@pytest.mark.parametrize('t', ['08:01:02', 'oct/04 11:22:33'])
def test_log_time_other_formats_are_skipped(t):
    assert entry(t) is None


def test_log_unparsable_time_is_skipped():
    assert entry('garbage') is None


def test_each_log_row_keeps_its_own_timestamp():
    a = to_log_entry({'message': 'A', 'time': '2026-12-09 10:00:00'})
    b = to_log_entry({'message': 'B', 'time': '2026-12-09 11:00:00'})
    assert a == (datetime(2026, 12, 9, 10, 0, 0), 'A')
    assert b == (datetime(2026, 12, 9, 11, 0, 0), 'B')


class FakeDevice(Device):
    def __init__(self, name, output, tmp_path, capsman=False):
        super().__init__(
            Config(), name, 'addr', capsman, 22, 'u',
            Logger(str(tmp_path)),
        )
        self.output = output
        self.cmds = []

    def run(self, cmd):
        self.cmds.append(cmd)
        return markers(cmd) + self.output.split('\n')


def test_two_devices_both_have_rule_zero(tmp_path):
    a = FakeDevice('a', CAPSMAN, tmp_path, capsman=True).get_acl()
    b = FakeDevice('b', WIFI_NO_TRAILING_NEWLINE, tmp_path).get_acl()
    flat = a + b
    assert [(r['device'], r['number']) for r in flat if r['number'] == 0] == [
        ('a', 0), ('b', 0),
    ]


def test_acl_path_depends_on_type(tmp_path):
    a = FakeDevice('a', '', tmp_path, capsman=True)
    b = FakeDevice('b', '', tmp_path)
    a.get_acl()
    b.get_acl()
    assert '/caps-man/access-list/print' in a.cmds[0]
    assert '/interface/wifi/access-list/print' in b.cmds[0]


def test_refresh_gives_the_rules_and_the_log_lines_and_skips_bad_log_rows(
    tmp_path,
):
    out = '\n'.join(
        [
            'acl {".id":"*1","action":"reject","interface":"private"}',
            'rej {".id":"*1","message":"x","time":"2026-12-09 10:00:00"}',
            'rej {".id":"*2","message":"y","time":"nonsense"}',
        ],
    )
    d = FakeDevice('a', out, tmp_path)
    rules, entries, _ = d.refresh()
    assert [
        (r['id'], r['device'], r['number'], r['action']) for r in rules
    ] == [('*1', 'a', 0, 'reject')]
    assert entries == [(datetime(2026, 12, 9, 10, 0, 0), 'x')]
    assert len(d.cmds) == 1


def test_a_failed_section_is_none_and_the_other_is_still_read(tmp_path):
    out = 'err acl\nrej {"message":"x","time":"2026-12-09 10:00:00"}'
    rules, entries, _ = FakeDevice('a', out, tmp_path).refresh()
    assert rules is None
    assert entries == [(datetime(2026, 12, 9, 10, 0, 0), 'x')]
    rules, entries, _ = FakeDevice(
        'a', 'acl {".id":"*1"}\nerr rej', tmp_path,
    ).refresh()
    assert [r['id'] for r in rules] == ['*1']
    assert entries is None


def test_an_invalid_rule_id_from_the_router_fails_the_refresh(tmp_path):
    with pytest.raises(RouterError, match='invalid rule id'):
        FakeDevice('a', 'acl {".id":"*1;/x"}', tmp_path).refresh()


def test_refresh_reads_the_acl_and_the_rejection_log_of_its_type(tmp_path):
    a = FakeDevice('a', '', tmp_path, capsman=True)
    b = FakeDevice('b', '', tmp_path)
    a.refresh()
    b.refresh()
    assert '[/caps-man/access-list/print as-value]' in a.cmds[0]
    assert (
        '[/interface/wifi/access-list/print as-value proplist=disabled,'
        'comment,mac-address,interface,action,last-logged-in]'
    ) in b.cmds[0]
    assert '[/log/print as-value where message~"rejected"]' in a.cmds[0]
    assert 'topics~"wireless" and' not in a.cmds[0]
    assert (
        '[/log/print as-value where topics~"wireless" and '
        'message~"reject|access.\\?list"]'
    ) in b.cmds[0]


@pytest.mark.parametrize(
    'exc', [
        TimeoutError('t'), paramiko.AuthenticationException('a'),
        FileNotFoundError('/secret/key'),
    ],
)
def test_run_wraps_transport_errors(tmp_path, monkeypatch, exc):
    def boom(*a, **k):
        raise exc
    monkeypatch.setattr(paramiko.SSHClient, 'connect', boom)
    d = Device(
        Config(), 'a', 'addr', False, 22, 'u', Logger(str(tmp_path)),
    )
    with pytest.raises(RouterUnreachable) as e:
        d.run('x')
    assert str(e.value).startswith('router unreachable')


def test_decode_line_utf8_then_cp1250_and_undecodable_becomes_u_fffd():
    # by design: display only, an edit would write U+FFFD back
    assert decode_line('Kuchy\u0148'.encode()) == 'Kuchy\u0148'
    assert decode_line('\u010d\u0159'.encode('cp1250')) == '\u010d\u0159'
    assert decode_line(b'a\x81b') == 'a\ufffdb'


class Chan:
    def __init__(self, data, status=0):
        self.data = data
        self.channel = type('C', (), {'recv_exit_status': lambda s: status})()

    def read(self):
        return self.data


def test_run_decodes_each_line_on_its_own(tmp_path, monkeypatch):
    lines = ['{"c":"\u010d"}'.encode(), '{"c":"\u0159"}'.encode('cp1250')]
    monkeypatch.setattr(paramiko.SSHClient, 'connect', lambda *a, **k: None)
    monkeypatch.setattr(
        paramiko.SSHClient, 'exec_command',
        lambda *a, **k: (None, Chan(b'\n'.join(lines) + b'\n'), Chan(b'')),
    )
    d = Device(Config(), 'a', 'addr', False, 22, 'u', Logger(str(tmp_path)))
    assert d.run('x') == ['{"c":"\u010d"}', '{"c":"\u0159"}']


AX3_SHAPED = '\n'.join(
    [
        '{".id":"*7B","action":"accept","comment":"Phone A",'
        '"disabled":false,"last-logged-out":"2026-10-09 06:14:51",'
        '"mac-address":"02:00:00:00:00:0A","match-count":417}',
        '{".id":"*8C","action":"accept","disabled":false,'
        '"interface":"any","mac-address":"02:00:00:00:00:0B",'
        '"match-count":2890,"time":"mon-fri","signal-range":"-80..120"}',
        '{".id":"*9D","action":"reject","disabled":false,'
        '"interface":"private","match-count":0}',
    ],
)


def test_acl_parser_ignores_unknown_keys(tmp_path):
    r = FakeDevice('ax', AX3_SHAPED, tmp_path).get_acl()
    assert [(x['id'], x['mac'], x['interface'], x['action']) for x in r] == [
        ('*7B', '02:00:00:00:00:0A', '', 'accept'),
        ('*8C', '02:00:00:00:00:0B', '', 'accept'),
        ('*9D', '', 'private', 'reject'),
    ]
    assert set(r[0]) == {
        'device', 'id', 'number', 'disabled', 'comment', 'mac',
        'interface', 'action', 'last_logged_in',
    }


def test_log_entry_without_message_or_time_is_skipped():
    assert to_log_entry({'time': '2026-12-09 10:00:00'}) is None
    assert to_log_entry({'message': 'm'}) is None


@pytest.mark.parametrize('message', [5, 1.5, True, ['m'], {'a': 1}])
def test_log_entry_with_a_message_that_is_not_text_is_skipped(message):
    assert to_log_entry({'message': message, 'time': '2026-12-09 10:00:00'}) \
        is None


@pytest.mark.parametrize('time', [5, None, ['t'], {'a': 1}, True])
def test_log_entry_with_a_time_that_is_not_text_is_skipped(time):
    assert to_log_entry({'message': 'm', 'time': time}) is None


MISSING = sentinel('MISSING')
ODD: list = [5, None, [], {}, True, MISSING]
FULL_ROW = {
    '.id': '*1', 'comment': 'c', 'mac-address': '02:00:00:00:00:0A',
    'interface': 'private', 'action': 'accept', 'disabled': 'false',
    'message': '02:00:00:00:00:0A@private(s) connected',
    'time': '2026-12-09 10:00:00', 'ssid': 's',
    'signal': '-60', 'rx-signal': '-60', 'uptime': '1m', 'address': '1.1.1.1',
    'host-name': 'h', 'status': 'bound', 'last-seen': '1m',
}


@pytest.mark.parametrize('value', ODD)
@pytest.mark.parametrize('field', FULL_ROW)
def test_every_row_parser_survives_any_json_value_in_any_field(field, value):
    row = {**FULL_ROW, field: value}
    if value is MISSING:
        del row[field]
    try:
        to_rule(row, 'r1', 0)
    except RouterError:
        pass
    to_log_entry(row)
    merge(
        'r1', [], {'reg': [row], 'lease': [row], 'log': [row]},
        '2026-12-14 12:00:00', None,
    )
    line = 'reg ' + json.dumps(row)
    assert parse_tagged([line], ('reg',)) == ({'reg': [row]}, set())


def make_ssh(monkeypatch, status=0, out=b'{"a":1}\n'):
    calls = {}
    monkeypatch.setattr(paramiko.SSHClient, 'connect', lambda *a, **k: None)
    monkeypatch.setattr(
        paramiko.SSHClient, 'load_host_keys',
        lambda self, f: calls.setdefault('keys', f),
    )
    monkeypatch.setattr(
        paramiko.SSHClient, 'exec_command',
        lambda *a, **k: (None, Chan(out, status), Chan(b'bad\n')),
    )
    return calls


def test_run_with_known_hosts_loads_them(tmp_path, monkeypatch):
    (tmp_path / 'config').mkdir()
    (tmp_path / 'config' / 'known_hosts').write_text('')
    monkeypatch.chdir(tmp_path)
    calls = make_ssh(monkeypatch)
    d = Device(Config(), 'a', 'addr', False, 22, 'u', Logger(str(tmp_path)))
    assert d.run('x') == ['{"a":1}', 'bad']
    assert calls['keys'] == 'config/known_hosts'


def test_run_nonzero_exit_status_is_router_error(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    make_ssh(monkeypatch, status=1)
    d = Device(Config(), 'a', 'addr', False, 22, 'u', Logger(str(tmp_path)))
    with pytest.raises(RouterError, match='bad'):
        d.run('x')


def test_a_failing_script_error_carries_a_bounded_excerpt(
    tmp_path, monkeypatch,
):
    monkeypatch.chdir(tmp_path)
    make_ssh(monkeypatch, status=1, out=b'x' * 5000 + b'\n')
    d = Device(Config(), 'a', 'addr', False, 22, 'u', Logger(str(tmp_path)))
    with pytest.raises(RouterError) as e:
        d.run('x')
    msg = str(e.value)
    assert msg.startswith('x' * 500 + '... (') and 'chars)' in msg
    assert len(msg) < 600


def test_update_rule_sends_mac_and_interface_only(tmp_path):
    d = FakeDevice('a', '', tmp_path)
    d.update_rule('*5', {'mac': MAC, 'interface': 'w1'})
    assert d.cmds == [
        f'/interface/wifi/access-list/set *5 mac-address={MAC} interface=w1; '
        ':put "ok 1"',
    ]


REMOVE = {'op': 'remove', 'id': '*5'}
MOVE = {'op': 'move', 'id': '*5', 'before': '*6'}


def test_before_write_runs_once_before_the_exec_and_can_abort(
    tmp_path, monkeypatch,
):
    monkeypatch.setattr(device_module, 'MAX_SCRIPT', 1)  # one op per part
    d = FakeDevice('a', '', tmp_path)
    calls = []
    d.before_write = lambda: calls.append(list(d.cmds))
    d.execute([REMOVE, MOVE])
    assert calls == [[]]
    assert len(d.cmds) == 2

    def abort():
        raise RouterError('snapshot failed')
    d.before_write = abort
    with pytest.raises(RouterError):
        d.execute([MOVE])
    assert len(d.cmds) == 2


def test_reads_do_not_call_before_write(tmp_path):
    d = FakeDevice('a', CAPSMAN, tmp_path, capsman=True)
    d.before_write = lambda: pytest.fail('hook called on a read')
    d.get_acl()


WIFI = '/interface/wifi/access-list'
CAPS = '/caps-man/access-list'


def test_command_covers_every_op(tmp_path):
    d = FakeDevice('a', '', tmp_path)
    assert d.command({'op': 'remove', 'id': '*5'}) == f'{WIFI}/remove *5'
    assert d.command({'op': 'move', 'id': '*5', 'before': '*6'}) == (
        f'{WIFI}/move *5 destination=*6'
    )
    assert d.command(
        {
            'op': 'set', 'id': '*5',
            'fields': {'comment': 'x', 'disabled': True},
        },
    ) == f'{WIFI}/set *5 comment="x" disabled=yes'
    assert d.command(
        {'op': 'set', 'id': '*5', 'fields': {'disabled': False}},
    ) == f'{WIFI}/set *5 disabled=no'
    rule = {
        'mac': MAC, 'interface': 'guests', 'action': 'reject',
        'comment': 'c', 'disabled': False,
    }
    assert d.command({'op': 'add', 'rule': rule, 'before': '*7'}) == (
        f'{WIFI}/add mac-address={MAC} interface=guests action=reject '
        'comment="c" place-before=*7'
    )
    assert d.command(
        {'op': 'add', 'rule': {**rule, 'disabled': True}, 'before': None},
    ) == (
        f'{WIFI}/add mac-address={MAC} interface=guests action=reject '
        'comment="c" disabled=yes'
    )


def test_command_uses_the_capsman_path_and_omits_empty_mac_and_interface(
    tmp_path,
):
    d = FakeDevice('a', '', tmp_path, capsman=True)
    rule = {
        'mac': '', 'interface': '', 'action': 'reject', 'comment': '',
        'disabled': False,
    }
    assert d.command({'op': 'add', 'rule': rule, 'before': None}) == (
        f'{CAPS}/add action=reject comment=""'
    )


GOOD_RULE = {
    'mac': MAC, 'interface': 'guests', 'action': 'reject', 'comment': 'c',
    'disabled': False,
}


@pytest.mark.parametrize(
    'op', [
        {'op': 'remove', 'id': '*5 ; /x'},
        {'op': 'move', 'id': '*5 x=1', 'before': '*6'},
        {'op': 'move', 'id': '*5', 'before': '*6 x=1'},
        {'op': 'move', 'id': '*5', 'before': None},
        {'op': 'set', 'id': '5', 'fields': {'disabled': True}},
        {'op': 'set', 'id': '*5', 'fields': {'mac': MAC + ' action=accept'}},
        {'op': 'set', 'id': '*5', 'fields': {'interface': 'a b'}},
        {'op': 'set', 'id': '*5', 'fields': {'action': 'accept action=x'}},
        {'op': 'add', 'rule': GOOD_RULE, 'before': '*7;/x'},
        {
            'op': 'add', 'before': None,
            'rule': {**GOOD_RULE, 'interface': 'a;/system/reboot'},
        },
        {'op': 'add', 'rule': {**GOOD_RULE, 'mac': 'zz'}, 'before': None},
        {'op': 'add', 'rule': {**GOOD_RULE, 'action': 'x'}, 'before': None},
    ],
)
def test_command_refuses_values_that_would_add_arguments(tmp_path, op):
    with pytest.raises(ValueError):
        FakeDevice('a', '', tmp_path).command(op)


def test_wrappers_send_one_set_op(tmp_path):
    d = FakeDevice('a', '', tmp_path)
    d.update_rule('*5', {'disabled': True})
    d.set_disabled('*5', False)
    assert d.cmds == [
        f'{WIFI}/set *5 disabled=yes; :put "ok 1"',
        f'{WIFI}/set *5 disabled=no; :put "ok 1"',
    ]


@pytest.mark.parametrize('bad', ['5', '*', '*G1', '*1 ; /x', '*1\n', ''])
def test_router_sent_id_that_is_not_a_hex_id_is_a_router_error(bad):
    with pytest.raises(RouterError, match='invalid rule id'):
        to_rule({'.id': bad}, 'r1', 0)


TAGS = ('reg', 'lease', 'log')


def test_tagged_lines_are_rows_of_their_section():
    rows, failed = parse_tagged(
        [
            '', 'reg {"a":1}', '  lease {"b":2}  ', 'reg {"a":3}',
            'log {"time":"x"}',
        ], TAGS,
    )
    assert rows == {
        'reg': [{'a': 1}, {'a': 3}], 'lease': [{'b': 2}],
        'log': [{'time': 'x'}],
    }
    assert failed == set()


def test_an_err_line_marks_only_its_section_failed():
    rows, failed = parse_tagged(['err lease', 'reg {"a":1}'], TAGS)
    assert (rows['lease'], rows['reg'], failed) == ([], [{'a': 1}], {'lease'})


@pytest.mark.parametrize(
    'line', [
        'no such item (4)', 'err', 'err other', 'other {"a":1}', 'reg',
        'reg not-json', 'reg {"a":', '{"a":1}', 'reg 5', 'reg [1]',
    ],
)
def test_any_other_line_is_a_router_error(line):
    with pytest.raises(RouterError):
        parse_tagged([line], TAGS)


def test_poll_is_one_read_only_exec_per_device(tmp_path):
    out = 'reg {"mac-address":"x"}\nerr lease\nlog {"time":"t"}'
    ccr = FakeDevice('a', out, tmp_path, capsman=True)
    wifi = FakeDevice('b', out, tmp_path)
    for d in (ccr, wifi):
        rows, failed = d.poll()
        assert (rows['reg'], rows['log'], failed) == (
            [{'mac-address': 'x'}], [{'time': 't'}], {'lease'},
        )
        assert len(d.cmds) == 1
    assert '[/caps-man/registration-table/print as-value]' in ccr.cmds[0]
    assert '/interface/wifi' not in ccr.cmds[0]
    assert '[/interface/wifi/registration-table/print as-value]' in (
        wifi.cmds[0]
    )
    assert '/caps-man' not in wifi.cmds[0]


def test_the_poll_script_runs_each_section_on_its_own(tmp_path):
    d = FakeDevice('a', '', tmp_path, capsman=True)
    d.poll()
    assert d.cmds[0] == '; '.join(
        f':do {{:foreach r in=[{command}] do={{:put ("{tag} " . '
        f'[:serialize to=json $r])}}}} on-error={{:put "err {tag}"}}'
        for tag, command in (
            ('reg', '/caps-man/registration-table/print as-value'),
            (
                'lease', '/ip/dhcp-server/lease/print as-value '
                'proplist=' + ','.join(LEASE_PROPLIST),
            ),
            (
                'log', '/log/print as-value where '
                'topics~"wireless|caps" and message~"connected|roamed"',
            ),
        )
    )


def test_poll_only_reads(tmp_path):
    d = FakeDevice('a', '', tmp_path)
    d.before_write = lambda: pytest.fail('a poll must not write')
    d.poll()
    assert not any(
        verb in d.cmds[0] for verb in ('/add ', '/set ', '/remove ', '/move ')
    )


class Scripted(Device):
    """Answers each exec with the next item: text, or an exception."""

    def __init__(self, tmp_path, results, capsman=True):
        super().__init__(
            Config(), 'a', 'addr', capsman, 22, 'u', Logger(str(tmp_path)),
        )
        self.results = list(results)
        self.cmds = []

    def run(self, cmd):
        self.cmds.append(cmd)
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result.split('\n')


CORE_OUT = (
    'acl {".id":"*1","action":"reject","interface":"private"}\n'
    'rej {"message":"x","time":"2026-12-09 10:00:00"}'
)
NET_OUT = '\n'.join(
    [
        'reg {".id":"*1","mac-address":"02:00:00:00:00:01"}',
        'lease {".id":"*2","address":"192.0.2.9","class-id":"udhcp 1"}',
        'log {"message":"x","time":"2026-12-09 10:00:00"}',
        'vlan {".id":"*A","name":"VLAN190","vlan-id":190,"comment":"IOT",'
        '"mtu":1500}',
        'dhcp {"name":"iot-dhcp","interface":"VLAN190","lease-time":"10m"}',
        'ap {"name":"w1","configuration":"c1","datapath":"d1",'
        '"datapath.vlan-id":5,"security.passphrase":"hunter2",'
        '"passphrase":"hunter2"}',
        'apcfg {"name":"c1","ssid":"net","datapath":"d1",'
        '"security":{"passphrase":"hunter2"}}',
        'dp {"name":"d1","vlan-id":190,"bridge":"bridge"}',
    ],
)


def test_refresh_returns_the_extra_sections_cut_to_their_whitelist(tmp_path):
    d = Scripted(tmp_path, [CORE_OUT + '\n' + NET_OUT])
    rules, entries, extra = d.refresh()
    assert len(d.cmds) == 1
    assert extra == {
        'reg': [{'.id': '*1', 'mac-address': '02:00:00:00:00:01'}],
        'lease': [
            {'.id': '*2', 'address': '192.0.2.9', 'class-id': 'udhcp 1'},
        ],
        'log': [{'message': 'x', 'time': '2026-12-09 10:00:00'}],
        'vlan': [{'name': 'VLAN190', 'vlan-id': 190, 'comment': 'IOT'}],
        'dhcp': [{'name': 'iot-dhcp', 'interface': 'VLAN190'}],
        'ap': [
            {
                'name': 'w1', 'configuration': 'c1', 'datapath': 'd1',
                'datapath.vlan-id': 5,
            },
        ],
        'apcfg': [{'name': 'c1', 'ssid': 'net', 'datapath': 'd1'}],
        'dp': [{'name': 'd1', 'vlan-id': 190}],
    }
    assert 'hunter2' not in repr(extra)
    assert [r['id'] for r in rules] == ['*1'] and len(entries) == 1


@pytest.mark.parametrize('tag', list(INSIGHT))
def test_a_failed_extra_section_is_none_and_the_rest_is_kept(tmp_path, tag):
    out = '\n'.join(
        line for line in (CORE_OUT + '\n' + NET_OUT).split('\n')
        if not line.startswith(tag + ' ')
    ) + f'\nerr {tag}'
    rules, entries, extra = Scripted(tmp_path, [out]).refresh()
    assert extra[tag] is None
    assert all(v is not None for k, v in extra.items() if k != tag)
    assert rules and entries


TABLES = {
    True: [
        '/caps-man/access-list', '/caps-man/registration-table',
        '/caps-man/interface', '/caps-man/configuration',
        '/caps-man/datapath',
    ],
    False: [
        '/interface/wifi/access-list', '/interface/wifi/registration-table',
        '/interface/wifi', '/interface/wifi/configuration',
        '/interface/wifi/datapath',
    ],
}


@pytest.mark.parametrize('capsman', [True, False])
def test_the_refresh_script_reads_the_tables_of_its_type(tmp_path, capsman):
    d = Scripted(tmp_path, [CORE_OUT], capsman=capsman)
    d.refresh()
    script = d.cmds[0]
    for path in (
        TABLES[capsman] + ['/interface/vlan', '/ip/dhcp-server/lease']
    ):
        assert f'[{path}/print as-value' in script, path
    assert '[/ip/dhcp-server/print as-value proplist=name,interface]' in script
    assert ('/interface/wifi' in script) is (not capsman)
    assert ('/caps-man' in script) is capsman
    assert script.count('proplist=') == 6 + (not capsman)
    assert (
        '[/ip/dhcp-server/lease/print as-value proplist=address,'
        'mac-address,host-name,server,dynamic,status,class-id,comment,'
        'last-seen]'
    ) in script
    for keys in NET_KEYS.values():
        assert f'proplist={",".join(keys)}]' in script
    assert script.count(':do {') == len(CORE) + len(INSIGHT)


@pytest.mark.parametrize('capsman', [True, False])
def test_the_refresh_script_names_no_secret_and_never_writes(
    tmp_path, capsman,
):
    d = Scripted(tmp_path, [CORE_OUT], capsman=capsman)
    d.before_write = lambda: pytest.fail('a refresh must not write')
    d.refresh()
    script = d.cmds[0].lower()
    for word in ('security', 'passphrase', 'password', 'key'):
        assert word not in script
    assert not any(
        verb in script for verb in ('/add ', '/set ', '/remove ', '/move ')
    )


@pytest.mark.parametrize(
    'bad', [
        RouterError('bad command name vlan (line 1)'),
        'vlan not-json',
        'syntax error somewhere',
    ],
)
def test_a_router_that_rejects_the_script_gets_a_second_core_only_exec(
    tmp_path, bad,
):
    first = bad if isinstance(bad, Exception) else CORE_OUT + '\n' + bad
    d = Scripted(tmp_path, [first, CORE_OUT])
    rules, entries, extra = d.refresh()
    assert len(d.cmds) == 2
    assert 'proplist' in d.cmds[0] and 'proplist' not in d.cmds[1]
    assert '("reg "' not in d.cmds[1]
    assert [r['id'] for r in rules] == ['*1'] and len(entries) == 1
    assert extra == dict.fromkeys(INSIGHT)
    log = (tmp_path / 'patyk.log').read_text()
    assert 'a - insight read failed, retrying without it' in log


def test_an_unreachable_router_is_not_retried(tmp_path):
    d = Scripted(tmp_path, [RouterUnreachable('router unreachable: x')])
    with pytest.raises(RouterUnreachable):
        d.refresh()
    assert len(d.cmds) == 1


def test_the_retry_failing_too_raises(tmp_path):
    d = Scripted(tmp_path, [RouterError('a'), RouterError('b')])
    with pytest.raises(RouterError, match='b'):
        d.refresh()
    assert len(d.cmds) == 2
    d = Scripted(tmp_path, [RouterError('a'), RouterUnreachable('down')])
    with pytest.raises(RouterUnreachable):
        d.refresh()


def test_the_poll_script_has_no_network_sections(tmp_path):
    d = Scripted(tmp_path, ['reg {"a":1}'])
    d.poll()
    assert d.cmds[0].count('proplist=') == 1  # the lease section only
    assert 'vlan' not in d.cmds[0]


def reason_of(tmp_path, port, key_file):
    d = Device(
        Config(private_key_file=str(key_file)), 'router-1', '127.0.0.1',
        False, port, 'u', Logger(str(tmp_path)),
    )
    with pytest.raises(RouterUnreachable) as e:
        d.run('x')
    return e.value.reason


@pytest.mark.parametrize('key', ['rsa', 'ecdsa'])
def test_a_refused_key_is_auth_failed(
    tmp_path, monkeypatch, keys, ssh_server, key,
):
    monkeypatch.chdir(tmp_path)
    assert reason_of(tmp_path, ssh_server(), keys / key) == 'auth_failed'


@pytest.mark.parametrize(
    'key, reason', [
        ('missing', 'error'), ('.', 'error'), ('broken', 'error'),
        ('empty', 'error'), ('binary', 'error'),
        ('locked_ed25519', 'error'), ('locked_rsa', 'error'),
    ],
)
def test_an_unusable_key_file_is_an_error(
    tmp_path, monkeypatch, keys, ssh_server, key, reason,
):
    monkeypatch.chdir(tmp_path)
    assert reason_of(tmp_path, ssh_server(), keys / key) == reason


@pytest.mark.parametrize(
    'entry', [
        '',  # unlisted host
        '[127.0.0.1]:{port} {other}',  # listed with another key
    ],
)
def test_a_host_key_that_does_not_match_is_host_key_rejected(
    tmp_path, monkeypatch, keys, ssh_server, entry,
):
    monkeypatch.chdir(tmp_path)
    port = ssh_server()
    other = paramiko.ECDSAKey.generate()
    (tmp_path / 'config').mkdir()
    (tmp_path / 'config' / 'known_hosts').write_text(
        entry.format(
            port=port,
            other=f'{other.get_name()} {other.get_base64()}',
        ) + '\n',
    )
    assert reason_of(tmp_path, port, keys / 'rsa') == 'host_key_rejected'


def test_a_closed_port_is_unreachable(tmp_path, monkeypatch, keys):
    monkeypatch.chdir(tmp_path)
    with socket.create_server(('127.0.0.1', 0)) as sock:
        port = sock.getsockname()[1]
    assert reason_of(tmp_path, port, keys / 'rsa') == 'unreachable'


def test_a_peer_that_closes_in_the_handshake_is_unreachable(
    tmp_path, monkeypatch, keys, ssh_server,
):
    monkeypatch.chdir(tmp_path)
    assert reason_of(tmp_path, ssh_server(close=True), keys / 'rsa') == (
        'unreachable'
    )


def test_eof_during_connect_is_unreachable(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise EOFError
    monkeypatch.setattr(paramiko.SSHClient, 'connect', boom)
    assert reason_of(tmp_path, 22, '') == 'unreachable'


def test_an_authentication_error_is_auth_failed(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise paramiko.AuthenticationException
    monkeypatch.setattr(paramiko.SSHClient, 'connect', boom)
    assert reason_of(tmp_path, 22, '') == 'auth_failed'


def test_a_failure_after_login_is_read_failed(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise TimeoutError
    monkeypatch.setattr(paramiko.SSHClient, 'connect', lambda *a, **k: None)
    monkeypatch.setattr(paramiko.SSHClient, 'exec_command', boom)
    assert reason_of(tmp_path, 22, '') == 'read_failed'


@pytest.mark.parametrize('content', [b'\xff\xfe junk', None])
def test_an_unreadable_known_hosts_is_an_error(tmp_path, monkeypatch, content):
    monkeypatch.chdir(tmp_path)
    hosts = tmp_path / 'config' / 'known_hosts'
    hosts.parent.mkdir()
    if content is None:
        hosts.mkdir()
    else:
        hosts.write_bytes(content)
    assert reason_of(tmp_path, 22, '') == 'error'


def test_a_refused_login_without_a_key_file_is_auth_failed(
    tmp_path, monkeypatch,
):
    def boom(client, *a, **k):
        client._transport = type(
            'T', (), {
                'initial_kex_done': True, 'close': lambda s: None,
            },
        )()
        raise paramiko.SSHException('x')
    monkeypatch.setattr(paramiko.SSHClient, 'connect', boom)
    assert reason_of(tmp_path, 22, '') == 'auth_failed'


def test_no_ops_means_no_snapshot_and_no_exec(tmp_path):
    d = FakeDevice('a', '', tmp_path)
    d.before_write = lambda: pytest.fail('no snapshot without an op')
    d.execute([])
    assert d.cmds == []


def test_the_script_numbers_each_command(tmp_path):
    d = FakeDevice('a', '', tmp_path)
    d.execute([REMOVE, MOVE])
    assert d.cmds == [
        f'{WIFI}/remove *5; :put "ok 1"; '
        f'{WIFI}/move *5 destination=*6; :put "ok 2"',
    ]


def test_an_invalid_op_after_a_valid_one_sends_nothing(tmp_path):
    d = FakeDevice('a', '', tmp_path)
    d.before_write = lambda: pytest.fail('nothing to snapshot')
    with pytest.raises(ValueError):
        d.execute([REMOVE, {'op': 'remove', 'id': 'x'}])
    assert d.cmds == []


def test_markers_with_blank_lines_and_spaces_are_success(tmp_path):
    Scripted(tmp_path, ['\n ok 1 \n\nok 2\n']).execute([REMOVE, MOVE])


def unconfirmed(k, output=''):
    text = f'no confirmation of op {k} of 3; ops {k}-3 may have been applied'
    return text + (f'; router output: {output}' if output else '')


CONFIRMED = 'ops 1-3 of 3 confirmed, but the exec failed'


@pytest.mark.parametrize(
    'result, message', [
        ('', unconfirmed(1)),
        ('ok 1', unconfirmed(2)),
        ('ok 1\nok 2', unconfirmed(3)),
        ('ok 1\nok 2\nok', unconfirmed(3, 'ok')),
        ('ok 1\nno such item (4)', unconfirmed(2, 'no such item (4)')),
        ('note\nok 1\nok 2\nboom', unconfirmed(3, 'note boom')),
        ('ok 1\nok 1', unconfirmed(2)),
        ('noteok 1\nok 2', unconfirmed(3, 'noteok 1')),
        ('ok 1\nok 2\nok 3\nodd', f'{CONFIRMED}; router output: odd'),
        ('odd\nok 1\nok 2\nok 3', f'{CONFIRMED}; router output: odd'),
        (
            'max line length 65535 exceeded!',
            unconfirmed(1, 'max line length 65535 exceeded!'),
        ),
        (RouterError('x', ['ok 1', 'ok 2', 'ok 3']), CONFIRMED),
        (RouterError('x', ['ok 1', 'boom']), unconfirmed(2, 'boom')),
        (
            RouterError('x', ['z' * 5000]),
            unconfirmed(1, f"{'z' * 500}... (5000 chars)"),
        ),
        (
            RouterUnreachable('down'),
            'ops 1-3 of 3 not sent: down',
        ),
        (
            RouterUnreachable('down', 'read_failed'),
            'exec not completed, ops 1-3 of 3 may have been applied: down',
        ),
    ],
)
def test_anything_but_every_marker_is_a_failure(tmp_path, result, message):
    d = Scripted(tmp_path, [result])
    with pytest.raises(RouterError) as e:
        d.execute([REMOVE, MOVE, REMOVE])
    assert str(e.value) == message
    assert type(e.value) is (
        RouterUnreachable if isinstance(result, RouterUnreachable)
        else RouterError
    )
    if isinstance(result, RouterUnreachable):
        assert e.value.reason == result.reason
    assert len(d.cmds) == 1


def test_a_nonzero_exit_keeps_the_uncut_output(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    make_ssh(monkeypatch, status=1, out=b'ok 1\n' * 200)
    d = Device(Config(), 'a', 'addr', False, 22, 'u', Logger(str(tmp_path)))
    with pytest.raises(RouterError) as e:
        d.run('x')
    assert e.value.output == ['ok 1'] * 200 + ['bad']


def on_fake(tmp_path, capsman=True):
    fake = Fake()
    d = Device(
        Config(), 'r1', 'addr', capsman, 22, 'u', Logger(str(tmp_path)),
    )
    sent = []

    def run(cmd):
        sent.append(cmd)
        return fake.run_on(d, cmd)
    d.run = run
    return fake, d, sent


def add_op(comment):
    return {
        'op': 'add', 'rule': {**GOOD_RULE, 'comment': comment},
        'before': None,
    }


HOSTILE = [
    '"; /system reset-configuration; "', '$x', '[y]', '{z}', '?', 'a\\b',
    'Kuchy\u0148 \U0001F4F6', ':put "ok 2"', 'x"; :put "ok 9',
    '/access-list/print',
]


@pytest.mark.parametrize('capsman', [True, False])
def test_hostile_comments_stay_literal_in_a_batch(tmp_path, capsman):
    fake, d, sent = on_fake(tmp_path, capsman)
    d.execute([add_op(c) for c in HOSTILE])
    stored = [json.loads(r).get('comment') for r in fake.acl['r1'][1:]]
    assert stored == HOSTILE
    assert len(fake.writes) == len(HOSTILE)
    assert len(sent) == 1
    assert sent[0].isascii() and sent[0].isprintable()


def step_length(d, k):
    return len(f'{d.command(REMOVE)}; :put "ok {k}"')


@pytest.mark.parametrize('spare, execs', [(0, 2), (-1, 4)])
def test_a_part_holds_as_many_ops_as_fit(
    tmp_path, monkeypatch, spare, execs,
):
    d = FakeDevice('a', '', tmp_path)
    monkeypatch.setattr(
        device_module, 'MAX_SCRIPT',
        step_length(d, 1) + 2 + step_length(d, 2) + spare,
    )
    d.execute([REMOVE] * 4)
    assert len(d.cmds) == execs
    assert all(len(c) <= device_module.MAX_SCRIPT for c in d.cmds)
    assert markers(' '.join(d.cmds)) == ['ok 1', 'ok 2', 'ok 3', 'ok 4']


BIG = '\U0001F4F6' * 200  # 2400 bytes on the wire


def test_a_large_batch_is_split_below_the_router_limit(tmp_path):
    fake, d, sent = on_fake(tmp_path)
    d.execute([add_op(BIG) for _ in range(60)])
    total = len('; '.join(sent))
    assert len(sent) == total // device_module.MAX_SCRIPT + 1 == 3
    assert all(len(c) <= device_module.MAX_SCRIPT for c in sent)
    assert len(fake.acl['r1']) == 61


@pytest.mark.parametrize('capsman', [True, False])
def test_a_failure_in_a_later_part_stops_the_rest(tmp_path, capsman):
    fake, d, sent = on_fake(tmp_path, capsman)
    ops = [add_op(BIG) for _ in range(60)]
    ops[29] = {'op': 'remove', 'id': '*FFFF'}
    with pytest.raises(
        RouterError, match=r'^no confirmation of op 30 of 60; .*: no such',
    ):
        d.execute(ops)
    assert len(sent) == 2
    assert len(fake.acl['r1']) == 30


def test_a_lost_later_part_names_its_ops(tmp_path, monkeypatch):
    monkeypatch.setattr(device_module, 'MAX_SCRIPT', 1)
    d = Scripted(tmp_path, ['ok 1', RouterUnreachable('down')])
    with pytest.raises(RouterUnreachable, match=r'^ops 2-2 of 3 not sent'):
        d.execute([REMOVE, MOVE, REMOVE])
    assert len(d.cmds) == 2


@pytest.mark.parametrize(
    'first, message', [
        (
            RouterError('x', ['ok 1']),
            'ops 1-1 of 3 confirmed, but the exec failed',
        ),
        (
            '',
            'no confirmation of op 1 of 3; ops 1-1 may have been applied',
        ),
    ],
)
def test_a_failed_part_never_names_unsent_ops(
    tmp_path, monkeypatch, first, message,
):
    monkeypatch.setattr(device_module, 'MAX_SCRIPT', 1)
    d = Scripted(tmp_path, [first])
    with pytest.raises(RouterError) as e:
        d.execute([REMOVE, MOVE, REMOVE])
    assert str(e.value) == message
    assert len(d.cmds) == 1
