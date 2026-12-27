"""The device validators and routers.py against an in-memory store."""
import pytest
from backend_libs import routers
from backend_libs import validators
from backend_libs.history import History
from backend_libs.routers import DeviceError


@pytest.mark.parametrize(
    'check, value, expected', [
        (validators.device_name, '  ap 1  ', 'ap 1'),
        (validators.device_name, 'x' * 40, 'x' * 40),
        (validators.device_name, 'masters', 'masters'),
        (validators.device_name, 'cafe\u0301', 'caf\u00e9'),
        (validators.device_address, '192.0.2.7', '192.0.2.7'),
        (validators.device_address, '2001:db8::1', '2001:db8::1'),
        (validators.device_address, 'router-1.example', 'router-1.example'),
        (validators.device_address, '1.a', '1.a'),
        (validators.device_address, 'a' * 63 + '.b', 'a' * 63 + '.b'),
        (validators.device_port, None, None),
        (validators.device_port, 1, 1),
        (validators.device_port, 65535, 65535),
        (validators.device_username, None, None),
        (validators.device_username, '', None),
        (validators.device_username, 'a.b_c-1', 'a.b_c-1'),
        (validators.device_type, 'wifi', 'wifi'),
    ],
)
def test_valid_device_values(check, value, expected):
    assert check(value) == expected


@pytest.mark.parametrize(
    'check, value, message', [
        (validators.device_name, 7, 'name must be a string'),
        (validators.device_name, '   ', '1 to 40 printable'),
        (validators.device_name, 'x' * 41, '1 to 40 printable'),
        (validators.device_name, 'a\tb', '1 to 40 printable'),
        (validators.device_name, '-a', 'start with a letter or digit'),
        (validators.device_name, 'a/b', 'must not contain'),
        (validators.device_name, 'a|b', 'must not contain'),
        (validators.device_name, '\u3164', '1 to 40 printable'),
        (validators.device_name, 'r1\u3164', '1 to 40 printable'),
        (validators.device_name, 'r1\ufe0f', '1 to 40 printable'),
        (validators.device_name, 'r1\u2800', '1 to 40 printable'),
        (validators.device_name, 'MaStEr', 'reserved'),
        (validators.device_address, 7, 'address must be a string'),
        (validators.device_address, '', 'IPv4'),
        (validators.device_address, '999.1.1.1', 'IPv4'),
        (validators.device_address, '192.0.2', 'IPv4'),
        (validators.device_address, 'fe80::1%eth0', 'IPv4'),
        (validators.device_address, 'ssh://router-1', 'IPv4'),
        (validators.device_address, 'u@router-1', 'IPv4'),
        (validators.device_address, 'router-1:22', 'IPv4'),
        (validators.device_address, ' router-1', 'IPv4'),
        (validators.device_address, 'router..1', 'IPv4'),
        (validators.device_address, 'a' * 64, 'IPv4'),
        (validators.device_address, 'b.' + 'a' * 64, 'IPv4'),
        (validators.device_address, '.'.join(['abcdefgh'] * 29), 'IPv4'),
        (validators.device_port, 0, 'whole number'),
        (validators.device_port, 65536, 'whole number'),
        (validators.device_port, '22', 'whole number'),
        (validators.device_port, '', 'whole number'),
        (validators.device_port, True, 'whole number'),
        (validators.device_port, 22.0, 'whole number'),
        (validators.device_username, 'admin+ct', 'username must be'),
        (validators.device_username, 'a b', 'username must be'),
        (validators.device_username, 'x' * 65, 'username must be'),
        (validators.device_username, 5, 'username must be a string'),
        (validators.device_type, 'both', 'type must be'),
        (validators.device_type, None, 'type must be a string'),
    ],
)
def test_invalid_device_values(check, value, message):
    with pytest.raises(ValueError, match=message):
        check(value)


def config(devices, **gl):
    return {'global': {'username': 'u', **gl}, 'devices': devices}


def dev(name, address, **kw):
    return {
        'name': name, 'address': address, 'capsman': True, 'wifi': False, **kw,
    }


NEW = {'name': 'r3', 'address': '192.0.2.3', 'type': 'wifi'}


@pytest.fixture
def db(store):
    store.import_config(
        config([dev('r1', '192.0.2.1'), dev('r2', '2001:db8::2', port=2222)]),
    )
    return store, History(store, 10)


def refused(db, data, name=None):
    store, history = db
    with pytest.raises(DeviceError) as e:
        routers.check(
            store, history, data, name and routers.get(store, name),
        )
    return e.value.status, e.value.error, e.value.field


@pytest.mark.parametrize('field', ['name', 'address', 'type'])
def test_add_requires_the_field(db, field):
    data = {k: v for k, v in NEW.items() if k != field}
    assert refused(db, data) == (400, f'{field} is required', field)


@pytest.mark.parametrize(
    'data, expected', [
        ({'name': 'R1'}, (409, 'name_taken', 'name')),
        ({'address': '192.0.2.1'}, (409, 'address_taken', 'address')),
        (
            {'address': '192.0.2.1', 'port': 22},
            (409, 'address_taken', 'address'),
        ),
        (
            {'address': '2001:0db8:0::2', 'port': 2222},
            (409, 'address_taken', 'address'),
        ),
        (
            {'port': 'x'}, (
                400, 'port must be a whole number from 1 to 65535',
                'port',
            ),
        ),
    ],
)
def test_add_refusals(db, data, expected):
    assert refused(db, {**NEW, **data}) == expected


def test_a_username_is_required_without_a_global_one(store):
    store.import_config(config([], username=None))
    message = 'username is required: no global username is set'
    assert refused((store, History(store, 1)), NEW) == (
        400, message, 'username',
    )


def test_the_new_row_of_an_add(db):
    store, history = db
    assert routers.check(store, history, NEW, None) == {
        'name': 'r3', 'address': '192.0.2.3', 'capsman': False, 'wifi': True,
    }
    assert routers.check(
        store, history, {**NEW, 'port': 2, 'username': 'x'}, None,
    )['username'] == 'x'
    # the same address on another port is another device
    routers.check(
        store, history, {**NEW, 'address': '192.0.2.1', 'port': 23}, None,
    )


def test_unchanged_legacy_values_are_not_validated(store):
    row = {
        'name': 'a/b', 'address': 'old address', 'capsman': True, 'wifi': True,
    }
    store.import_config(config([row, {**row, 'name': 'c'}]))
    history = History(store, 1)
    same = routers.view(row)
    assert routers.check(store, history, same, row) == row
    # a duplicate address is only checked when the address or port changes
    assert routers.check(
        store, history, {**same, 'name': 'd'}, row,
    ) == {**row, 'name': 'd'}
    assert routers.check(
        store, history, {**same, 'type': 'wifi'}, row,
    ) == {**row, 'capsman': False}


def test_an_edit_can_clear_port_and_username(db):
    store, history = db
    row = {**routers.get(store, 'r2'), 'username': 'x'}
    new = routers.check(
        store, history, {'port': None, 'username': ''}, row,
    )
    assert 'port' not in new and 'username' not in new


def test_a_rename_to_a_name_in_history_is_refused(db):
    store, history = db
    history.save({'old': []}, None, {})
    assert refused(db, {'name': 'old'}, 'r1') == (
        409, 'name_in_history', 'name',
    )
    # an add may reuse it, and so may a rename that only changes the case
    routers.check(store, history, {**NEW, 'name': 'old'}, None)
    assert routers.check(
        store, history, {'name': 'R1'}, routers.get(store, 'r1'),
    )['name'] == 'R1'


def seed(store, name):
    store.execute(
        'INSERT INTO network_members (device, list) VALUES (?, ?)',
        (name, 'private'),
    )
    store.execute(
        'INSERT INTO rule_use VALUES (?, ?, ?, ?, ?, ?)',
        (name, '*1', '', '', 'reject', '2026-01-01 00:00:00'),
    )
    for key, value in (('_rule_use', {}), ('_poll_cursor', 'c')):
        store.set_setting(
            key, {**(store.get_setting(key) or {}), name: value},
        )
    status = store.get_setting('_poll_status') or {'time': 't', 'devices': {}}
    status['devices'][name] = 'ok'
    store.set_setting('_poll_status', status)
    store.execute(
        'INSERT INTO sightings (mac, first_seen, device) VALUES (?, ?, ?)',
        (f'02:00:00:00:00:{len(name):02X}{name}', 't', name),
    )
    store.execute(
        'INSERT INTO sessions (mac, device, ap, started, last_seen) '
        'VALUES (?, ?, ?, ?, ?)', ('02:00:00:00:00:01', name, 'ap', 's', 'l'),
    )


def named(store):
    """{table or setting: the device names it holds}, and the open sessions."""
    out = {
        table: sorted(
            r['device'] for r in store.query(f'SELECT device FROM {table}')
        )
        for table in (
            'network_members', 'rule_use', 'sightings', 'sessions',
        )
    }
    for key in ('_rule_use', '_poll_cursor'):
        out[key] = sorted(store.get_setting(key) or {})
    out['_poll_status'] = sorted(
        (store.get_setting('_poll_status') or {'devices': {}})['devices'],
    )
    out['open'] = sorted(
        r['device'] for r in store.query(
            'SELECT device FROM sessions WHERE ended IS NULL',
        )
    )
    return out


KEPT = ('sightings', 'sessions')


def test_remove_drops_live_state_and_keeps_history(db):
    store, _ = db
    seed(store, 'r1')
    seed(store, 'r2')
    routers.remove(store, 'r1')
    assert named(store) == {
        k: ['r1', 'r2'] if k in KEPT else ['r2'] for k in named(store)
    }
    assert store.query(
        "SELECT ended FROM sessions WHERE device='r1'",
    )[0]['ended'] == 'l'
    assert [d['name'] for d in store.config_dict()['devices']] == ['r2']


def test_rename_moves_everything_and_clears_leftovers_of_the_target(db):
    store, history = db
    seed(store, 'r1')
    seed(store, 'gone')  # left by a YAML re-import
    routers.update(
        store, history, 'r1', {**routers.get(store, 'r1'), 'name': 'gone'},
    )
    found = named(store)
    assert found.pop('sessions') == ['gone', 'gone']
    assert found.pop('sightings') == ['gone', 'gone']
    assert found.pop('open') == ['gone']
    assert found == {k: ['gone'] for k in found}
    assert [d['name'] for d in store.config_dict()['devices']] == [
        'gone', 'r2',
    ]


def test_add_goes_last_and_starts_without_old_state(db):
    store, _ = db
    seed(store, 'r3')
    routers.remove(store, 'r1')
    routers.add(store, dev('r3', '192.0.2.3', username='x', port=2))
    assert store.config_dict()['devices'][-1] == dev(
        'r3', '192.0.2.3', username='x', port=2,
    )
    found = named(store)
    assert found.pop('sessions') == found.pop('sightings') == ['r3']
    assert found == {k: [] for k in found}


def test_the_old_name_still_gets_a_snapshot_after_a_rename(db):
    store, history = db
    history.save({'r1': []}, None, {})
    routers.update(
        store, history, 'r1', {**routers.get(store, 'r1'), 'name': 'r9'},
    )
    assert history.save({'r1': []}, None, {}) is not None


def test_host_names_are_compared_ignoring_case(db):
    store, _ = db
    routers.add(store, dev('r3', 'Router-3'))
    assert refused(
        db, {**NEW, 'name': 'r4', 'address': 'router-3'},
    ) == (409, 'address_taken', 'address')


def test_a_value_that_only_differs_before_trimming_is_unchanged(db):
    store, history = db
    history.save({'r1': []}, None, {})
    row = routers.get(store, 'r1')
    assert routers.check(store, history, {'name': ' r1 '}, row) == row


def test_an_edit_without_a_rename_keeps_the_state(db):
    store, history = db
    seed(store, 'r1')
    before = named(store)
    routers.update(
        store, history, 'r1', {**routers.get(store, 'r1'), 'port': 2},
    )
    assert named(store) == before
    assert routers.get(store, 'r1')['port'] == 2


def test_a_name_that_only_looks_new_is_taken(store):
    decomposed, composed = 'cafe\u0301', 'caf\u00e9'
    store.import_config(config([dev(decomposed, '192.0.2.1')]))
    history = History(store, 1)
    assert refused((store, history), {**NEW, 'name': composed}) == (
        409, 'name_taken', 'name',
    )
    row = routers.get(store, decomposed)
    # the stored spelling passes unchanged, the other one rewrites it
    assert routers.check(store, history, {'name': decomposed}, row) == row
    assert routers.check(
        store, history, {'name': composed}, row,
    )['name'] == composed
