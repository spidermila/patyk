import contextlib
import hashlib
import json
import pathlib
import sqlite3
import threading
from collections.abc import Iterator
from typing import Any

BUSY_TIMEOUT_MS = 5000  # int: how long a writer waits for the DB lock
INTERNAL = '_'  # str: key prefix of Patyk state, not config
DEVICE_COLUMNS = ('port', 'username')  # optional device columns (NULL = unset)

# Append-only: index i brings user_version from i to i + 1.
MIGRATIONS: list[str] = [
    """
CREATE TABLE settings (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
) STRICT;

CREATE TABLE devices (
  name     TEXT PRIMARY KEY,
  position INTEGER NOT NULL UNIQUE,
  address  TEXT NOT NULL,
  port     INTEGER,
  username TEXT,
  capsman  INTEGER NOT NULL CHECK (capsman IN (0, 1)),
  wifi     INTEGER NOT NULL CHECK (wifi IN (0, 1))
) STRICT;

CREATE TABLE master_rules (
  id        TEXT PRIMARY KEY,
  position  INTEGER NOT NULL,
  mac       TEXT NOT NULL,
  interface TEXT NOT NULL,
  action    TEXT NOT NULL CHECK (action IN ('accept', 'reject')),
  comment   TEXT NOT NULL,
  disabled  INTEGER NOT NULL CHECK (disabled IN (0, 1)),
  UNIQUE (mac, interface, action)
) STRICT;

CREATE TABLE snapshots (
  id      TEXT PRIMARY KEY,
  time    TEXT NOT NULL,
  trigger TEXT NOT NULL,
  hash    TEXT NOT NULL,
  devices TEXT NOT NULL,
  master  TEXT,
  summary TEXT NOT NULL
) STRICT;
""",
    """
CREATE TABLE rule_origin (
  rule_id     TEXT PRIMARY KEY,
  created_at  TEXT NOT NULL,
  kind        TEXT NOT NULL CHECK (kind IN ('import', 'manual',
                'candidate_allow', 'candidate_reject', 'fix_adopt',
                'rollback')),
  device      TEXT,
  interface   TEXT,
  rejected_at TEXT,
  sources     TEXT,
  approx      INTEGER NOT NULL DEFAULT 0 CHECK (approx IN (0, 1))
) STRICT;

CREATE TABLE sightings (
  mac         TEXT PRIMARY KEY,
  first_seen  TEXT NOT NULL,
  last_seen   TEXT,
  device      TEXT,
  ap          TEXT,
  ssid        TEXT,
  signal      INTEGER,
  ip          TEXT,
  hostname    TEXT,
  lease_status TEXT,
  lease_seen  TEXT
) STRICT;

CREATE TABLE sessions (
  id        INTEGER PRIMARY KEY,
  mac       TEXT NOT NULL,
  device    TEXT NOT NULL,
  ap        TEXT NOT NULL,
  ssid      TEXT NOT NULL DEFAULT '',
  started   TEXT NOT NULL,
  ended     TEXT,
  last_seen TEXT NOT NULL,
  signal    INTEGER
) STRICT;
CREATE INDEX sessions_mac ON sessions (mac, started);

INSERT INTO rule_origin (rule_id, created_at, kind, approx)
SELECT id, replace(substr(COALESCE(
    (SELECT min(time) FROM snapshots
       WHERE json_extract(trigger, '$.action') = 'master_import'),
    (SELECT min(time) FROM snapshots WHERE master IS NOT NULL),
    datetime('now', 'localtime')), 1, 19), 'T', ' '),
  'import', 1
FROM master_rules;
""",
    """
ALTER TABLE sightings ADD COLUMN lease_server TEXT;
ALTER TABLE sightings ADD COLUMN class_id TEXT;
""",
    """
CREATE TABLE rule_use (
  device    TEXT NOT NULL,
  rule_id   TEXT NOT NULL,
  mac       TEXT NOT NULL,
  interface TEXT NOT NULL,
  action    TEXT NOT NULL,
  last_used TEXT NOT NULL,
  PRIMARY KEY (device, rule_id)
) STRICT;
""",
    """
CREATE TABLE networks (
  id   INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL
) STRICT;

CREATE TABLE network_members (
  device  TEXT NOT NULL,
  list    TEXT NOT NULL,
  network INTEGER REFERENCES networks (id) ON DELETE CASCADE,
  PRIMARY KEY (device, list),
  UNIQUE (device, network)
) STRICT;
""",
]


def config_hash(config: dict) -> str:
    """Hash of what import_config would store; the password is excluded so
    that rotating it never looks like a config change."""
    gl = {k: v for k, v in config['global'].items() if k != 'password'}
    return hashlib.sha256(
        json.dumps(
            {'global': gl, 'devices': config['devices']}, sort_keys=True,
        ).encode(),
    ).hexdigest()


class Store:
    """One SQLite connection guarded by one lock."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        # Two OS threads use it: the hub and the poller. Safe because every
        # access holds the RLock, and nothing inside transaction() yields or
        # does SSH. The RLock also lets nested transaction() calls on one
        # thread re-enter.
        self.lock = threading.RLock()
        # {device: time.monotonic() of the newest registration read ingested};
        # the race it guards is between threads of this process, so it is
        # not persisted
        self.reg_read: dict[str, float] = {}

    @classmethod
    def open(cls, path: str | pathlib.Path) -> Store:
        pathlib.Path(path).parent.mkdir(parents=True, exist_ok=True)
        try:
            return cls._open(path)
        except sqlite3.DatabaseError as e:
            raise AssertionError(f'Database {path} is unusable: {e}') from e

    @classmethod
    def _open(cls, path: str | pathlib.Path) -> Store:
        store = cls(
            sqlite3.connect(
                path, autocommit=True, check_same_thread=False,
            ),
        )
        store.conn.row_factory = sqlite3.Row
        store.conn.execute('PRAGMA journal_mode=WAL')
        store.conn.execute('PRAGMA foreign_keys=ON')
        store.conn.execute(f'PRAGMA busy_timeout={BUSY_TIMEOUT_MS}')
        check = store.conn.execute('PRAGMA quick_check').fetchone()[0]
        if check != 'ok':
            raise AssertionError(f'Database {path} is corrupt: {check}')
        version = store.conn.execute('PRAGMA user_version').fetchone()[0]
        if version > len(MIGRATIONS):
            raise AssertionError(
                f'Database {path} is newer than this Patyk (v{version})',
            )
        for i in range(version, len(MIGRATIONS)):
            with store.transaction():
                store.conn.executescript(MIGRATIONS[i])
                store.conn.execute(f'PRAGMA user_version={i + 1}')
        return store

    @contextlib.contextmanager
    def transaction(self) -> Iterator[None]:
        """BEGIN IMMEDIATE ... COMMIT; an exception rolls back. Nested
        blocks join the outer transaction."""
        with self.lock:
            if self.conn.in_transaction:
                yield
                return
            self.conn.execute('BEGIN IMMEDIATE')
            try:
                yield
                self.conn.execute('COMMIT')
            except BaseException:
                if self.conn.in_transaction:
                    self.conn.execute('ROLLBACK')
                raise

    def query(self, sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
        with self.lock:
            return self.conn.execute(sql, params).fetchall()

    def execute(self, sql: str, params: tuple | dict = ()) -> int:
        """Run a write inside a transaction; returns the changed row count."""
        with self.transaction():
            return self.conn.execute(sql, params).rowcount

    def get_setting(self, key: str) -> Any:
        rows = self.query('SELECT value FROM settings WHERE key=?', (key,))
        return json.loads(rows[0]['value']) if rows else None

    def set_setting(self, key: str, value: Any) -> None:
        self.execute(
            'INSERT INTO settings (key, value) VALUES (?, ?) '
            'ON CONFLICT (key) DO UPDATE SET value=excluded.value',
            (key, json.dumps(value)),
        )

    def import_config(self, config: dict) -> None:
        """Replace devices and settings with config.yaml's; the password is
        dropped. Internal settings, master and history are kept."""
        names = [d['name'] for d in config['devices']]
        for name in names:
            if names.count(name) > 1:
                raise AssertionError(f'Duplicate device name {name!r}')
        with self.transaction():
            self.execute(
                'DELETE FROM settings WHERE substr(key, 1, 1) != ?',
                (INTERNAL,),
            )
            self.execute('DELETE FROM devices')
            for key, value in config['global'].items():
                if key != 'password':
                    self.set_setting(key, value)
            for position, d in enumerate(config['devices']):
                self.execute(
                    'INSERT INTO devices (name, position, address, port, '
                    'username, capsman, wifi) VALUES (?, ?, ?, ?, ?, ?, ?)',
                    (
                        d['name'], position, d['address'], d.get('port'),
                        d.get('username'), int(bool(d['capsman'])),
                        int(bool(d['wifi'])),
                    ),
                )
            self.set_setting('_config_hash', config_hash(config))

    def config_dict(self) -> dict:
        """The shape of config.yaml, built from the DB."""
        settings = {
            r['key']: json.loads(r['value'])
            for r in self.query('SELECT key, value FROM settings')
            if not r['key'].startswith(INTERNAL)
        }
        devices = []
        for r in self.query('SELECT * FROM devices ORDER BY position'):
            d = {
                'name': r['name'], 'address': r['address'],
                'capsman': bool(r['capsman']), 'wifi': bool(r['wifi']),
            }
            d.update({c: r[c] for c in DEVICE_COLUMNS if r[c] is not None})
            devices.append(d)
        return {'global': settings, 'devices': devices}
