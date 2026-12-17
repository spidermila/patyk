import re
import sqlite3

import pytest
from backend_libs.configmanager import ConfigManager
from backend_libs.store import config_hash
from backend_libs.store import MIGRATIONS
from backend_libs.store import Store

CONFIG = {
    'global': {
        'log_dir': 'logs', 'username': 'u', 'private_key_file': 'k',
        'password': 'sekret', 'port': 2222,
    },
    'devices': [
        {'name': 'b', 'address': '2', 'capsman': False, 'wifi': True},
        {
            'name': 'a', 'address': '1', 'capsman': True, 'wifi': False,
            'port': 2200, 'username': 'x',
        },
    ],
}


def version(store):
    return store.query('PRAGMA user_version')[0][0]


def test_migrates_from_zero_and_reopen_is_a_noop(tmp_path):
    path = tmp_path / 'p.db'
    store = Store.open(path)
    assert version(store) == len(MIGRATIONS)
    store.set_setting('k', 1)
    store.conn.close()
    again = Store.open(path)
    assert version(again) == len(MIGRATIONS)
    assert again.get_setting('k') == 1


def test_connection_pragmas(tmp_path):
    store = Store.open(tmp_path / 'p.db')
    assert store.query('PRAGMA journal_mode')[0][0] == 'wal'
    assert store.query('PRAGMA foreign_keys')[0][0] == 1
    assert store.query('PRAGMA busy_timeout')[0][0] == 5000
    assert store.conn.autocommit is True


def test_tables_are_strict(store):
    with pytest.raises(sqlite3.IntegrityError):
        store.execute("INSERT INTO settings VALUES ('k', x'00')")
    with pytest.raises(sqlite3.IntegrityError):
        store.execute(
            "INSERT INTO master_rules VALUES ('i', 0, '', '', 'maybe', '', 0)",
        )


def test_newer_database_refuses_to_start(tmp_path):
    path = tmp_path / 'p.db'
    Store.open(path).execute(f'PRAGMA user_version={len(MIGRATIONS) + 1}')
    newer = len(MIGRATIONS) + 1
    with pytest.raises(AssertionError, match=rf'p\.db is newer.*v{newer}'):
        Store.open(path)


def test_non_database_file_is_refused_and_untouched(tmp_path):
    path = tmp_path / 'p.db'
    path.write_bytes(b'this is not a database' * 100)
    with pytest.raises(AssertionError, match=r'p\.db'):
        Store.open(path)
    assert path.read_bytes() == b'this is not a database' * 100


def test_corrupt_database_fails_quick_check(tmp_path, monkeypatch):
    class Conn(sqlite3.Connection):
        def execute(self, sql, *a):
            if sql == 'PRAGMA quick_check':
                return super().execute("SELECT 'page 3 is bad'")
            return super().execute(sql, *a)
    real = sqlite3.connect
    monkeypatch.setattr(
        sqlite3, 'connect', lambda *a, **kw: real(*a, factory=Conn, **kw),
    )
    with pytest.raises(AssertionError, match='corrupt: page 3 is bad'):
        Store.open(tmp_path / 'p.db')


def test_failed_migration_leaves_the_old_version(tmp_path, monkeypatch):
    monkeypatch.setattr(
        'backend_libs.store.MIGRATIONS',
        ['CREATE TABLE t(x);', 'oops'],
    )
    path = tmp_path / 'p.db'
    with pytest.raises(AssertionError, match='p.db'):
        Store.open(path)
    monkeypatch.setattr(
        'backend_libs.store.MIGRATIONS',
        ['CREATE TABLE t(x);'],
    )
    store = Store.open(path)
    assert version(store) == 1


def test_transaction_commits_and_rolls_back(store):
    with store.transaction():
        store.set_setting('a', 1)
    assert store.get_setting('a') == 1
    with pytest.raises(KeyError):
        with store.transaction():
            store.set_setting('a', 2)
            raise KeyError
    assert store.get_setting('a') == 1
    assert not store.conn.in_transaction


def test_failed_commit_rolls_back_and_the_next_transaction_commits(store):
    store.conn.executescript(
        'CREATE TABLE p (id INTEGER PRIMARY KEY) STRICT;'
        'CREATE TABLE c (pid INTEGER REFERENCES p DEFERRABLE INITIALLY '
        'DEFERRED) STRICT;',
    )
    with pytest.raises(sqlite3.IntegrityError):
        with store.transaction():
            store.conn.execute('INSERT INTO c VALUES (1)')
    assert not store.conn.in_transaction
    assert store.query('SELECT * FROM c') == []
    store.set_setting('after', 1)
    assert store.get_setting('after') == 1


def test_body_that_already_ended_the_transaction_is_not_rolled_back_again(
    store,
):
    with pytest.raises(KeyError):
        with store.transaction():
            store.conn.execute('ROLLBACK')
            raise KeyError


def test_base_exception_rolls_back_and_the_next_transaction_commits(store):
    with pytest.raises(KeyboardInterrupt):
        with store.transaction():
            store.set_setting('a', '1')
            raise KeyboardInterrupt
    assert not store.conn.in_transaction
    assert store.get_setting('a') is None
    with store.transaction():
        store.set_setting('b', '2')
    assert store.get_setting('b') == '2'


def test_nested_transaction_joins_the_outer_one(store):
    with store.transaction():
        with store.transaction():
            store.set_setting('a', 1)
        assert store.conn.in_transaction
    assert store.get_setting('a') == 1
    with pytest.raises(KeyError):
        with store.transaction():
            with store.transaction():
                store.set_setting('b', 1)
            store.set_setting('c', 1)
            raise KeyError
    assert (store.get_setting('b'), store.get_setting('c')) == (None, None)
    with pytest.raises(KeyError):
        with store.transaction():
            with store.transaction():
                store.set_setting('d', 1)
                raise KeyError
    assert store.get_setting('d') is None


def test_second_writer_waits_then_reports_busy(tmp_path):
    path = tmp_path / 'p.db'
    first, second = Store.open(path), Store.open(path)
    second.conn.execute('PRAGMA busy_timeout=0')
    with first.transaction():
        with pytest.raises(sqlite3.OperationalError, match='locked'):
            second.set_setting('k', 1)


def test_import_config_drops_password_and_keeps_order_and_nulls(store):
    store.import_config(CONFIG)
    assert 'sekret' not in repr(
        [tuple(r) for r in store.query('SELECT * FROM settings')],
    )
    assert store.get_setting('password') is None
    assert store.get_setting('private_key_file') == 'k'
    assert [
        (r['name'], r['position'], r['port'], r['username'])
        for r in store.query('SELECT * FROM devices ORDER BY position')
    ] == [('b', 0, None, None), ('a', 1, 2200, 'x')]
    assert store.get_setting('_config_hash') == config_hash(CONFIG)


def test_config_hash_ignores_password_only(store):
    other = {**CONFIG, 'global': {**CONFIG['global'], 'password': 'new'}}
    assert config_hash(other) == config_hash(CONFIG)
    moved = {**CONFIG, 'global': {**CONFIG['global'], 'port': 1}}
    assert config_hash(moved) != config_hash(CONFIG)


def test_config_dict_round_trips_into_the_config_manager(store, tmp_path):
    cfg = {
        'global': {**CONFIG['global'], 'log_dir': str(tmp_path)},
        'devices': CONFIG['devices'],
    }
    store.import_config(cfg)
    store.set_setting('_imported_at', 'x')
    from_db = store.config_dict()
    assert from_db == {
        'global': {k: v for k, v in cfg['global'].items() if k != 'password'},
        'devices': cfg['devices'],
    }
    devices, _ = ConfigManager('unused').load_dict(from_db)
    assert [(d.name, d.port, d.address) for d in devices] == [
        ('b', 2222, '2'), ('a', 2200, '1'),
    ]


def test_reimport_replaces_config_but_keeps_internal_settings(store):
    store.import_config(CONFIG)
    store.set_setting('_imported_at', 'x')
    store.import_config(
        {'global': {'log_dir': 'l2'}, 'devices': CONFIG['devices'][:1]},
    )
    assert store.config_dict()['global'] == {'log_dir': 'l2'}
    assert len(store.config_dict()['devices']) == 1
    assert store.get_setting('_imported_at') == 'x'


def test_duplicate_device_name_is_refused_and_nothing_is_written(store):
    dup = {'global': {}, 'devices': [CONFIG['devices'][0]] * 2}
    with pytest.raises(AssertionError, match="Duplicate device name 'b'"):
        store.import_config(dup)
    assert store.config_dict()['devices'] == []


def v1_db(tmp_path, snapshots):
    """A database as C3 left it: migration 1 only, two master rules."""
    path = tmp_path / 'v1.db'
    conn = sqlite3.connect(path)
    conn.executescript(MIGRATIONS[0])
    conn.execute('PRAGMA user_version=1')
    for position, rule_id in enumerate(('m1', 'm2')):
        conn.execute(
            "INSERT INTO master_rules VALUES (?, ?, ?, '', 'accept', '', 0)",
            (rule_id, position, rule_id),
        )
    for sid, time, action, master in snapshots:
        conn.execute(
            "INSERT INTO snapshots VALUES (?, ?, ?, 'h', '{}', ?, '{}')",
            (sid, time, f'{{"action": "{action}"}}', master),
        )
    conn.commit()
    conn.close()
    return path


def origins(store):
    return [
        (r['rule_id'], r['created_at'], r['kind'], r['approx'])
        for r in store.query('SELECT * FROM rule_origin ORDER BY rule_id')
    ]


def test_migration_2_backfills_origins_from_the_import_snapshot(tmp_path):
    path = v1_db(
        tmp_path, [
            ('s1', '2026-03-04T05:06:07.123+01:00', 'x', '{}'),
            ('s2', '2026-04-04T05:06:07.123+01:00', 'master_import', '{}'),
            ('s3', '2026-05-04T05:06:07.123+01:00', 'master_import', '{}'),
        ],
    )
    store = Store.open(path)
    assert version(store) == len(MIGRATIONS)
    assert origins(store) == [
        ('m1', '2026-04-04 05:06:07', 'import', 1),
        ('m2', '2026-04-04 05:06:07', 'import', 1),
    ]


def test_migration_2_falls_back_to_the_first_master_snapshot(tmp_path):
    path = v1_db(
        tmp_path, [
            ('s1', '2026-03-04T05:06:07+01:00', 'x', None),
            ('s2', '2026-04-04T05:06:07+01:00', 'x', '{}'),
            ('s3', '2026-05-04T05:06:07+01:00', 'x', '{}'),
        ],
    )
    assert origins(Store.open(path))[0][1] == '2026-04-04 05:06:07'


def test_migration_2_without_snapshots_uses_now(tmp_path):
    store = Store.open(v1_db(tmp_path, []))
    stamp = store.query("SELECT datetime('now', 'localtime')")[0][0]
    (m1, created, kind, approx), _ = origins(store)
    assert (m1, kind, approx) == ('m1', 'import', 1)
    assert created[:13] == stamp[:13]


def test_migration_2_on_an_empty_database_adds_no_origins(store):
    assert origins(store) == []
    for table in ('rule_origin', 'sightings', 'sessions'):
        assert store.query(f'SELECT count(*) FROM {table}')[0][0] == 0


def test_origin_kind_and_approx_are_checked(store):
    with pytest.raises(sqlite3.IntegrityError):
        store.execute(
            "INSERT INTO rule_origin (rule_id, created_at, kind) "
            "VALUES ('x', 't', 'magic')",
        )
    with pytest.raises(sqlite3.IntegrityError):
        store.execute(
            "INSERT INTO rule_origin (rule_id, created_at, kind, approx) "
            "VALUES ('x', 't', 'manual', 2)",
        )


def test_origin_kinds_are_exactly_the_documented_ones(store):
    (sql,) = store.query(
        "SELECT sql FROM sqlite_master WHERE name='rule_origin'",
    )
    kinds = re.search(r'CHECK \(kind IN \(([^)]*)\)', sql[0]).group(1)
    assert set(re.findall(r"'(\w+)'", kinds)) == {
        'import', 'manual', 'candidate_allow', 'candidate_reject',
        'fix_adopt', 'rollback',
    }
    for kind in ('import', 'manual', 'candidate_allow', 'rollback'):
        store.execute(
            'INSERT INTO rule_origin (rule_id, created_at, kind) '
            'VALUES (?, ?, ?)', (kind, 't', kind),
        )


def v2_db(tmp_path):
    """A database as the previous Patyk left it: migrations 1 and 2, with a
    sighting and a session."""
    path = tmp_path / 'v2.db'
    conn = sqlite3.connect(path)
    conn.executescript(MIGRATIONS[0])
    conn.executescript(MIGRATIONS[1])
    conn.execute('PRAGMA user_version=2')
    conn.execute(
        "INSERT INTO sightings VALUES ('02:00:00:00:00:01', "
        "'2026-01-01 00:00:00', '2026-12-01 00:00:00', 'r1', 'ap', 'ssid', "
        "-50, '192.0.2.1', 'h', 'bound', '2026-12-01 00:00:00')",
    )
    conn.execute(
        "INSERT INTO sessions (mac, device, ap, started, last_seen) "
        "VALUES ('02:00:00:00:00:01', 'r1', 'ap', 'a', 'b')",
    )
    conn.commit()
    conn.close()
    return path


def test_migration_3_adds_the_lease_columns_and_keeps_every_row(tmp_path):
    store = Store.open(v2_db(tmp_path))
    assert version(store) == 5
    (s,) = store.query('SELECT * FROM sightings')
    assert dict(s) == {
        'mac': '02:00:00:00:00:01', 'first_seen': '2026-01-01 00:00:00',
        'last_seen': '2026-12-01 00:00:00', 'device': 'r1', 'ap': 'ap',
        'ssid': 'ssid', 'signal': -50, 'ip': '192.0.2.1', 'hostname': 'h',
        'lease_status': 'bound', 'lease_seen': '2026-12-01 00:00:00',
        'lease_server': None, 'class_id': None,
    }
    assert store.query('SELECT count(*) FROM sessions')[0][0] == 1
    store.execute(
        "UPDATE sightings SET lease_server='iot-dhcp', class_id='x'",
    )
    assert Store.open(tmp_path / 'v2.db').query(
        'SELECT lease_server, class_id FROM sightings',
    )[0][:] == ('iot-dhcp', 'x')
