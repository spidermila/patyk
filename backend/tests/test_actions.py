import pytest
from backend_libs import validators
from backend_libs.aclrules import plan_mac_rule
from backend_libs.aclrules import validate_rules
from backend_libs.config import Config
from backend_libs.device import Device
from backend_libs.device import ros_str
from backend_libs.device import RouterError
from backend_libs.logger import Logger
from conftest import markers

MAC = '02:00:00:00:00:01'


def rule(id, mac='', action='accept', disabled=False, interface=''):
    return {
        'id': id, 'mac': mac, 'action': action, 'disabled': disabled,
        'interface': interface,
    }


def catch_all(id='*C'):
    return rule(id, '', 'reject', interface='private')


def plan(rules, action='accept'):
    return plan_mac_rule(rules, MAC, action)


def test_plan_conflict_first():
    rules = [rule('*1', MAC, 'reject'), rule('*2', MAC)]
    assert plan(rules) == ('conflict', None)


def test_plan_conflict_beats_move_over_explicit_reject():
    rules = [
        catch_all('*0'), rule('*1', MAC, 'reject', interface='private'),
        rule('*2', MAC),
    ]
    assert plan(rules) == ('conflict', None)


def test_plan_conflict_beats_enable():
    rules = [rule('*1', MAC, 'reject'), rule('*2', MAC, disabled=True)]
    assert plan(rules) == ('conflict', None)


def test_plan_disabled_opposite_rule_is_no_conflict():
    rules = [rule('*1', MAC, 'reject', disabled=True)]
    assert plan(rules) == ('add', None)


def test_plan_exists_active():
    rules = [rule('*1', MAC), catch_all()]
    assert plan(rules) == ('exists', None)


def test_plan_exists_reject_behind_catch_all():
    rules = [catch_all(), rule('*2', MAC, 'reject')]
    assert plan(rules, 'reject') == ('exists', None)


def test_plan_exists_if_one_accept_is_live():
    rules = [rule('*0', MAC), catch_all(), rule('*2', MAC)]
    assert plan(rules) == ('exists', None)


def test_plan_scoped_accept_does_not_allow_everywhere():
    rules = [catch_all(), rule('*2', MAC, interface='private')]
    assert plan(rules) == ('add', '*C')


def test_plan_scoped_reject_does_not_reject_everywhere():
    rules = [catch_all(), rule('*2', MAC, 'reject', interface='private')]
    assert plan(rules, 'reject') == ('add', '*C')


def test_plan_empty_interface_accept_after_catch_all_is_shadowed():
    rules = [catch_all(), rule('*2', MAC)]
    assert plan(rules) == ('move', ('*2', '*C'))


def test_plan_accept_on_other_interface_is_ignored():
    rules = [catch_all(), rule('*2', MAC, interface='guests')]
    assert plan(rules) == ('add', '*C')


def test_plan_disabled_scoped_accept_is_ignored_next_to_unscoped_one():
    rules = [
        catch_all('*0'),
        rule('*1', MAC, interface='guests', disabled=True),
        rule('*2', MAC, disabled=True),
    ]
    assert plan(rules) == ('move_enable', ('*2', '*0'))


def test_plan_conflict_beats_scoped_accept():
    rules = [rule('*1', MAC, interface='guests'), rule('*2', MAC, 'reject')]
    assert plan(rules) == ('conflict', None)


def test_plan_move_targets_first_covering_reject():
    rules = [
        catch_all('*0'),
        rule('*1', '', 'reject'),
        rule('*2', MAC),
    ]
    assert plan(rules) == ('move', ('*2', '*0'))


def test_plan_disabled_reject_does_not_shadow():
    rules = [
        rule('*0', '', 'reject', disabled=True, interface='private'),
        rule('*1', MAC),
    ]
    assert plan(rules) == ('exists', None)


def test_plan_disabled_and_active_leads_to_enable():
    rules = [
        rule('*1', MAC, disabled=True), rule('*2', MAC, disabled=True),
        catch_all(),
    ]
    assert plan(rules) == ('enable', '*1')


def test_plan_disabled_and_shadowed_leads_to_move_enable():
    rules = [catch_all(), rule('*2', MAC, disabled=True)]
    assert plan(rules) == ('move_enable', ('*2', '*C'))


def test_plan_enables_disabled_rule_that_is_not_shadowed():
    rules = [
        rule('*1', MAC, disabled=True), catch_all(),
        rule('*3', MAC, disabled=True),
    ]
    assert plan(rules) == ('enable', '*1')


def test_plan_disabled_reject_is_enabled_in_place():
    rules = [catch_all(), rule('*2', MAC, 'reject', disabled=True)]
    assert plan(rules, 'reject') == ('enable', '*2')


def test_plan_missing_leads_to_add_before_first_covering_reject():
    rules = [
        rule('*1', '02:00:00:00:00:09'),
        rule('*2', '', 'reject', disabled=True),
        catch_all('*3'),
        rule('*4', '', 'reject'),
    ]
    assert plan(rules) == ('add', '*3')


def test_plan_appends_without_catch_all():
    rules = [rule('*1', '02:00:00:00:00:09', 'reject')]
    assert plan(rules, 'reject') == ('add', None)


def numbered(rules):
    for n, r in enumerate(rules):
        r['number'] = n
    validate_rules(rules)
    return {r['id']: r for r in rules}


def test_validate_deactivated_by_is_first_covering_reject():
    r = numbered(
        [
            catch_all('*0'), rule('*1', '', 'reject'),
            rule('*2', MAC, interface='private'),
        ],
    )
    assert r['*2']['deactivated_by'] == 0
    assert r['*2']['active'] is False


def test_validate_empty_interface_accept_after_catch_all_not_flagged():
    r = numbered([catch_all('*0'), rule('*1', MAC)])
    assert r['*1']['deactivated_by'] is None


def test_validate_accept_after_catch_all_on_same_interface_is_deactivated():
    r = numbered([catch_all('*0'), rule('*1', MAC, interface='private')])
    assert r['*1']['deactivated_by'] == 0


def test_ros_str_escapes():
    assert ros_str('a"b') == '"a\\"b"'
    assert ros_str('a\\b') == '"a\\\\b"'
    assert ros_str('$x $[/system reboot]') == '"\\$x \\$[/system reboot]"'
    assert ros_str('why?') == '"why\\?"'
    # a user-typed literal backslash sequence stays literal
    assert ros_str('\\C4') == '"\\\\C4"'


def test_ros_str_escapes_ascii_control_characters():
    assert ros_str('a\nb\tc') == '"a\\0Ab\\09c"'
    assert ros_str('\r\x00\x7f') == '"\\0D\\00\\7F"'


def test_ros_str_encodes_czech_as_utf8_byte_escapes():
    assert ros_str(
        'Test \u010d\u0159\u016e',
    ) == '"Test \\C4\\8D\\C5\\99\\C5\\AE"'
    assert ros_str('\u0148$') == '"\\C5\\88\\$"'


def test_comment_accepts_czech():
    assert validators.comment(
        'Kuchy\u0148 \u010d\u0159',
    ) == 'Kuchy\u0148 \u010d\u0159'


def test_ros_str_neutralises_quote_breakout():
    assert ros_str('x" disabled=no "') == '"x\\" disabled=no \\""'


@pytest.mark.parametrize(
    'fn,value', [
        (validators.mac, 'xyz'),
        (validators.mac, MAC + ';'),
        (validators.mac, 5),
        (validators.mac, '02:00:00:00:00'),
        (validators.mac, '02:00:00:00:00:01:02'),
        (validators.mac, '02:00:00:00:00:0G'),
        (validators.mac, ''),
        (validators.mac, 'a:a:b:b:c:c:d:d:e:e:f:f'),
        (validators.mac, '::aabbccddeeff..'),
        (validators.mac, 'aabb-ccdd.ee:ff'),
        (validators.mac, 'a.abbccddeeff'),
        (validators.mac, '02:aa:00-00:00:0b'),
        (validators.mac, '02aa.0000.000b.'),
        (validators.rule_id, '*5\n'),
        (validators.interface, 'wifi\n'),
        (validators.rule_id, '*5;/system/reboot'),
        (validators.rule_id, '5'),
        (validators.interface, 'wifi 1; /x'),
        (validators.action, 'foo'),
        (validators.comment, ''),
        (validators.comment, 'a\nb'),
        (validators.comment, 'x' * 201),
        (validators.comment, 'a\x00b'),
        (validators.comment, 'a\ud800'),
    ],
)
def test_validators_reject(fn, value):
    with pytest.raises(ValueError):
        fn(value)


@pytest.mark.parametrize(
    'pasted', [
        '02:aa:00:00:00:0b', '02-AA-00-00-00-0B', '02aa.0000.000b',
        '02aa0000000b', '  02AA0000000B\n',
    ],
)
def test_mac_accepts_pasted_forms(pasted):
    assert validators.mac(pasted) == '02:AA:00:00:00:0B'


def test_validators_accept_and_normalise():
    assert validators.mac(' 02:aa:00:00:00:0b ') == '02:AA:00:00:00:0B'
    assert validators.rule_id('*1A') == '*1A'
    assert validators.interface('wifi-2g.1') == 'wifi-2g.1'
    assert validators.interface('') == ''
    assert validators.interface('any') == ''
    assert validators.interface('anyone') == 'anyone'
    assert validators.comment('', allow_empty=True) == ''


class FakeDevice(Device):
    def __init__(self, tmp_path, capsman, output=()):
        super().__init__(
            Config(), 'r', 'addr', capsman, 22, 'u',
            Logger(str(tmp_path)),
        )
        self.cmds = []
        self.output = list(output)

    def run(self, cmd):
        self.cmds.append(cmd)
        return markers(cmd) + self.output


def add_op(action, comment, before=None):
    rule = {
        'mac': MAC, 'interface': '', 'action': action, 'comment': comment,
        'disabled': False,
    }
    return {'op': 'add', 'rule': rule, 'before': before}


def test_commands_capsman(tmp_path):
    d = FakeDevice(tmp_path, True)
    d.set_disabled('*5', True)
    d.set_disabled('*5', False)
    d.execute(
        [add_op('accept', 'phone "x"', '*7'), add_op('reject', 'tablet')],
    )
    assert d.cmds == [
        '/caps-man/access-list/set *5 disabled=yes; :put "ok 1"',
        '/caps-man/access-list/set *5 disabled=no; :put "ok 1"',
        '/caps-man/access-list/add mac-address=02:00:00:00:00:01 '
        'action=accept comment="phone \\"x\\"" place-before=*7; :put "ok 1"; '
        '/caps-man/access-list/add mac-address=02:00:00:00:00:01 '
        'action=reject comment="tablet"; :put "ok 2"',
    ]


def test_move_command(tmp_path):
    d = FakeDevice(tmp_path, True)
    d.execute([{'op': 'move', 'id': '*2', 'before': '*1'}])
    assert d.cmds == [
        '/caps-man/access-list/move *2 destination=*1; :put "ok 1"',
    ]


def test_update_command_sends_only_given_fields(tmp_path):
    d = FakeDevice(tmp_path, False)
    d.update_rule('*5', {'action': 'reject', 'comment': ''})
    assert d.cmds == [
        '/interface/wifi/access-list/set *5 action=reject comment=""; '
        ':put "ok 1"',
    ]


def test_non_empty_output_is_an_error(tmp_path):
    d = FakeDevice(tmp_path, True)
    d.run = lambda cmd: ['no such item (4)']
    with pytest.raises(RouterError, match=r'op 1 of 1; .*: no such item'):
        d.set_disabled('*5', True)


def test_plan_reject_behind_an_interface_accept_moves_before_it():
    guests = rule('*G', '', 'accept', interface='guests')
    rules = [guests, rule('*1', MAC, 'reject')]
    assert plan(rules, 'reject') == ('move', ('*1', '*G'))


def test_plan_disabled_reject_behind_an_accept_moves_and_is_enabled():
    guests = rule('*G', '', 'accept', interface='guests')
    rules = [guests, rule('*1', MAC, 'reject', disabled=True)]
    assert plan(rules, 'reject') == ('move_enable', ('*1', '*G'))


def test_plan_new_reject_goes_before_the_first_matching_rule_of_any_action():
    guests = rule('*G', '', 'accept', interface='guests')
    assert plan([guests, catch_all()], 'reject') == ('add', '*G')
    assert plan([catch_all(), guests], 'reject') == ('add', '*C')
    assert plan([guests], 'accept') == ('add', None)


ID_A, ID_B = 'a' * 32, 'b' * 32


def test_order_accepts_distinct_ids():
    assert validators.order([ID_A, ID_B]) == [ID_A, ID_B]
    assert validators.order([]) == []


@pytest.mark.parametrize(
    'value', [
        ID_A, None, [5], [ID_A, 5], ['x'], ['*1'], [ID_A.upper()],
        [ID_A + '\n'], [ID_A, ID_A],
    ],
)
def test_order_rejects_anything_but_distinct_rule_ids(value):
    with pytest.raises(ValueError, match='distinct master rule ids'):
        validators.order(value)
