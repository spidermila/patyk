"""The stateful Fake router used by the API tests."""
import json
from types import SimpleNamespace

import pytest
from backend_libs.device import ros_str
from backend_libs.device import RouterError
from conftest import Fake
from conftest import row

DEV = SimpleNamespace(name='r1', capsman=True)
PATH = '/caps-man/access-list'


def rules(fake):
    return [json.loads(r) for r in fake.acl['r1']]


def test_add_set_move_remove_change_the_rows():
    f = Fake()
    comment = 'Teléfon "$x" ?\\'
    f.run_on(
        DEV,
        f'{PATH}/add mac-address=02:00:00:00:00:01 action=accept '
        f'comment={ros_str(comment)} place-before=*1',
    )
    f.run_on(DEV, f'{PATH}/add mac-address=02:00:00:00:00:02 action=reject')
    new = rules(f)
    assert [r['.id'] for r in new] == ['*3E8', '*1', '*3E9']
    assert new[0]['comment'] == comment
    f.run_on(DEV, f'{PATH}/move *3E9 destination=*3E8')
    assert [r['.id'] for r in rules(f)] == ['*3E9', '*3E8', '*1']
    f.run_on(DEV, f'{PATH}/set *1 disabled=yes action=accept')
    assert rules(f)[2]['disabled'] == 'true'
    assert rules(f)[2]['action'] == 'accept'
    f.run_on(DEV, f'{PATH}/set *1 disabled=no')
    assert rules(f)[2]['disabled'] == 'false'
    f.run_on(DEV, f'{PATH}/remove *3E8')
    assert [r['.id'] for r in rules(f)] == ['*3E9', '*1']
    assert f.writes[0][0] == 'r1'


def test_failed_write_leaves_rows_unchanged():
    f = Fake()
    f.fail_writes = True
    f.run_on(DEV, f'{PATH}/remove *1')
    assert f.acl['r1'] == [
        row(**{'.id': '*1', 'action': 'reject', 'interface': 'private'}),
    ]


@pytest.mark.parametrize(
    'cmd', [
        f'{PATH}/add mac-address=02:00:00:00:00:02 place-before=*FFFF',
        f'{PATH}/set *FFFF disabled=yes',
        f'{PATH}/remove *FFFF',
        f'{PATH}/move *FFFF destination=*1',
        f'{PATH}/move *1 destination=*1',
    ],
)
def test_unknown_id_prints_the_router_error_and_changes_nothing(cmd):
    f = Fake()
    before = list(f.acl['r1'])
    path = cmd.split(' ')[0]
    error = f'no such item (4) ({path}; line 1)'
    assert f.run_on(DEV, cmd) == [error]
    with pytest.raises(RouterError) as e:
        f.run_on(SimpleNamespace(name='r1', capsman=False), cmd)
    assert (str(e.value), e.value.output) == (error, [error])
    assert f.acl['r1'] == before
    assert f.added == 0


def test_a_script_stops_at_the_first_error_but_not_at_a_silent_move():
    f = Fake()
    out = f.run_on(
        DEV, f'{PATH}/move *1 destination=*FFFF; :put "ok 1"; '
        f'{PATH}/set *FFFF disabled=yes; :put "ok 2"; '
        f'{PATH}/remove *1; :put "ok 3"',
    )
    assert out == ['ok 1', f'no such item (4) ({PATH}/set; line 1)']
    assert rules(f)[0]['.id'] == '*1'
    assert [c.split(' ')[0] for _, c in f.writes] == [
        f'{PATH}/move', f'{PATH}/set',
    ]
    assert f.events == [('write', 'r1')]


def test_a_line_over_the_limit_is_refused_and_nothing_runs():
    f = Fake()
    line = f'{PATH}/add action=reject comment="{"x" * 65535}"'
    assert f.run_on(DEV, line) == ['max line length 65535 exceeded!']
    assert f.writes == [] and len(rules(f)) == 1


def test_a_dropped_session_keeps_the_ops_already_run():
    f = Fake()
    f.drop_write_after = {'r1': 1}
    with pytest.raises(RouterError) as e:
        f.run_on(DEV, f'{PATH}/remove *1; {PATH}/add action=reject')
    assert e.value.reason == 'read_failed'
    assert rules(f) == [] and len(f.writes) == 1


def poll_script(path):
    return (
        f':do {{:foreach r in=[{path}/print as-value] do={{:put '
        '("reg " . [:serialize to=json $r])}} on-error={:put "err reg"}; '
        ':do {:foreach r in=[/log/print as-value] do={:put '
        '("log " . [:serialize to=json $r])}} on-error={:put "err log"}'
    )


def test_poll_answers_the_sections_of_the_script_and_records_it():
    f = Fake()
    f.regs['r1'] = ['{"a":1}']
    f.wifilog['r1'] = ['{"b":2}', '{"b":3}']
    script = poll_script('/caps-man/registration-table')
    dev = SimpleNamespace(name='r1', capsman=True)
    assert f.run_on(dev, script) == [
        'reg {"a":1}', 'log {"b":2}', 'log {"b":3}',
    ]
    assert f.polls == [('r1', script)]
    assert f.writes == [] and f.read_attempts == []


def test_poll_errors_failures_and_a_wrong_registration_path():
    f = Fake()
    dev = SimpleNamespace(name='r1', capsman=True)
    script = poll_script('/caps-man/registration-table')
    f.poll_err = {('r1', 'log')}
    assert f.run_on(dev, script) == ['err log']
    f.poll_fail = {'r1'}
    with pytest.raises(RouterError):
        f.run_on(dev, script)
    f.poll_fail = set()
    with pytest.raises(AssertionError):
        f.run_on(dev, poll_script('/interface/wifi/registration-table'))
    wifi = SimpleNamespace(name='r2', capsman=False)
    script = poll_script('/interface/wifi/registration-table')
    assert f.run_on(wifi, script) == []
    with pytest.raises(AssertionError):
        f.run_on(wifi, poll_script('/caps-man/registration-table'))
