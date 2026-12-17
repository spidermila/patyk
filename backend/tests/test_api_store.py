"""Startup against patyk.db: first-start import, drift warning, re-import."""
import json
import os
import pathlib

import pytest
from conftest import AUTH
from conftest import CONFIG
from conftest import Fake
from conftest import load_backend
from conftest import post

EDITED = CONFIG.replace('192.0.2.2', '192.0.2.99')
LOG = pathlib.Path('logs') / 'patyk.log'


def addresses(mod):
    body = mod.app.test_client().get(
        '/api/configuration', headers=AUTH,
    ).get_json()
    return [d['address'] for d in body['devices']]


def snapshot_file(directory, sid='20260101T000000000000-abcdef12'):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f'{sid}.json'
    path.write_text(
        json.dumps(
            {
                'version': 1, 'id': sid, 'time': 't', 'trigger': {},
                'hash': 'h', 'devices': {'r1': []}, 'master': None,
            },
        ),
    )
    return path


def test_first_start_imports_devices_settings_and_history(
    tmp_path, monkeypatch,
):
    old = snapshot_file(tmp_path / 'config' / 'history')
    before = (old.read_bytes(), old.stat().st_mtime_ns)
    yaml_path = tmp_path / 'config' / 'config.yaml'
    mod = load_backend(
        tmp_path, monkeypatch,
        config_text=CONFIG.replace('private_key_file: x', 'password: s3cret'),
    )
    assert addresses(mod) == ['192.0.2.1', '192.0.2.2']
    assert mod.store.get_setting('username') == 'u'
    assert mod.store.get_setting('_imported_at') is not None
    assert [s['id'] for s in mod.history.list()] == [
        '20260101T000000000000-abcdef12',
    ]
    assert 's3cret' not in repr(
        [tuple(r) for r in mod.store.query('SELECT * FROM settings')],
    )
    assert (old.read_bytes(), old.stat().st_mtime_ns) == before
    assert 'imported' in LOG.read_text() and '1 snapshots' in LOG.read_text()
    assert yaml_path.exists()


def test_second_start_does_not_import_again(tmp_path, monkeypatch):
    first = load_backend(tmp_path, monkeypatch)
    stamp = first.store.get_setting('_imported_at')
    first.store.conn.close()
    snapshot_file(tmp_path / 'config' / 'history')
    second = load_backend(tmp_path, monkeypatch, config_text=None)
    assert second.store.get_setting('_imported_at') == stamp
    assert second.history.list() == []
    assert 'IGNORED' not in LOG.read_text()
    assert LOG.read_text().count('imported config') == 1


def test_edited_config_is_ignored_with_a_loud_warning(tmp_path, monkeypatch):
    load_backend(tmp_path, monkeypatch)
    mod = load_backend(tmp_path, monkeypatch, config_text=EDITED)
    assert addresses(mod) == ['192.0.2.1', '192.0.2.2']
    assert 'warning - backend - config/config.yaml differs from patyk.db' in (
        LOG.read_text()
    )
    assert 'PATYK_REIMPORT_CONFIG=1' in LOG.read_text()


def test_password_change_alone_is_not_drift(tmp_path, monkeypatch):
    load_backend(tmp_path, monkeypatch)
    load_backend(
        tmp_path, monkeypatch,
        config_text=CONFIG.replace(
            'private_key_file: x', 'private_key_file: x, password: new',
        ),
    )
    assert 'IGNORED' not in LOG.read_text()


def test_invalid_config_after_import_is_a_warning_not_a_failure(
    tmp_path, monkeypatch,
):
    load_backend(tmp_path, monkeypatch)
    mod = load_backend(
        tmp_path, monkeypatch, config_text='global: {}\ndevices: []\n',
    )
    assert addresses(mod) == ['192.0.2.1', '192.0.2.2']
    assert 'IGNORED' in LOG.read_text()


def test_reimport_flag_replaces_devices_and_keeps_history(
    tmp_path, monkeypatch,
):
    fake = Fake()
    first = load_backend(tmp_path, monkeypatch, fake)
    post(
        first.app.test_client(), '/api/acl/disable',
        {'device': 'r1', 'id': '*1'},
    )
    assert len(first.history.list()) == 1
    stamp = first.store.get_setting('_imported_at')
    monkeypatch.setenv('PATYK_REIMPORT_CONFIG', '1')
    mod = load_backend(tmp_path, monkeypatch, fake, config_text=EDITED)
    assert addresses(mod) == ['192.0.2.1', '192.0.2.99']
    assert len(mod.history.list()) == 1
    assert mod.store.get_setting('_imported_at') == stamp
    assert 're-imported config/config.yaml' in LOG.read_text()
    again = load_backend(tmp_path, monkeypatch, fake, config_text=EDITED)
    assert addresses(again) == ['192.0.2.1', '192.0.2.99']
    assert LOG.read_text().count('re-imported') == 1


def test_reimport_of_an_invalid_config_refuses_to_start(
    tmp_path, monkeypatch,
):
    load_backend(tmp_path, monkeypatch)
    monkeypatch.setenv('PATYK_REIMPORT_CONFIG', '1')
    with pytest.raises(AssertionError, match='not loaded'):
        load_backend(tmp_path, monkeypatch, config_text='global: {}\n')


def test_missing_config_after_import_needs_only_the_password(
    tmp_path, monkeypatch,
):
    load_backend(tmp_path, monkeypatch)
    mod = load_backend(tmp_path, monkeypatch, config_text=None)
    (tmp_path / 'config' / 'config.yaml').unlink()
    mod = load_backend(tmp_path, monkeypatch, config_text=None)
    assert addresses(mod) == ['192.0.2.1', '192.0.2.2']
    with pytest.raises(AssertionError, match='No password'):
        load_backend(tmp_path, monkeypatch, config_text=None, password=None)


def test_configuration_never_returns_secrets(tmp_path, monkeypatch):
    cfg = CONFIG.replace(
        'private_key_file: x', 'private_key_file: /k/id, password: s3cret',
    )
    mod = load_backend(tmp_path, monkeypatch, config_text=cfg)
    raw = mod.app.test_client().get('/api/configuration', headers=AUTH).data
    assert b'private_key_file' not in raw
    assert b'/k/id' not in raw
    assert b'password' not in raw
    assert b's3cret' not in raw


def test_newer_database_stops_startup(tmp_path, monkeypatch):
    first = load_backend(tmp_path, monkeypatch)
    first.store.execute('PRAGMA user_version=99')
    first.store.conn.close()
    with pytest.raises(AssertionError, match='newer than this Patyk'):
        load_backend(tmp_path, monkeypatch, config_text=None)


def test_history_row_and_master_change_commit_together_or_not_at_all(mod):
    # a failure after the snapshot insert, inside one outer transaction,
    # rolls the snapshot back too
    with pytest.raises(RuntimeError):
        with mod.store.transaction():
            mod.history.save({'r1': []}, None, {'action': 'a', 'summary': 's'})
            raise RuntimeError
    assert mod.history.list() == []


def test_failed_refetch_is_not_retried_by_the_snapshot_in_one_request(mod):
    fake = mod.fake
    fake.down_on_read = {'r2'}
    fake.read_attempts.clear()
    with mod.app.test_request_context('/x'):
        with pytest.raises(Exception, match='unreachable'):
            mod.refetch_acl(mod.devices[1])
        assert fake.read_attempts == ['r2']
        mod.ensure_snapshot()
        assert sorted(fake.read_attempts) == ['r1', 'r2']
    (s,) = mod.history.list()
    assert s['counts'] == {'r1': 1, 'r2': None}


def test_snapshot_prefers_fresh_data_over_an_earlier_fetch_failure(mod):
    fake = mod.fake
    fake.down_on_read = {'r2'}
    with mod.app.test_request_context('/x'):
        with pytest.raises(Exception, match='unreachable'):
            mod.refetch_acl(mod.devices[1])
        fake.down_on_read = set()
        mod.refetch_acl(mod.devices[1])
        mod.ensure_snapshot()
    (s,) = mod.history.list()
    assert s['counts']['r2'] is not None


BROKEN_CONFIGS = {
    'no_global': 'devices: []\n',
    'empty': '',
    'yaml_error': 'global: [\n',
    'global_null': 'global:\ndevices: []\n',
    'not_utf8': b'# caf\xe9\ndevices: []\n',
}


@pytest.mark.parametrize('text', BROKEN_CONFIGS.values(), ids=BROKEN_CONFIGS)
def test_broken_config_after_import_starts_with_env_password(
    tmp_path, monkeypatch, text,
):
    load_backend(tmp_path, monkeypatch)
    mod = load_backend(tmp_path, monkeypatch, config_text=text)
    assert addresses(mod) == ['192.0.2.1', '192.0.2.2']
    assert 'IGNORED' in LOG.read_text()


@pytest.mark.parametrize('text', BROKEN_CONFIGS.values(), ids=BROKEN_CONFIGS)
def test_broken_config_after_import_without_password_says_so(
    tmp_path, monkeypatch, text,
):
    load_backend(tmp_path, monkeypatch)
    with pytest.raises(AssertionError, match='No password'):
        load_backend(
            tmp_path, monkeypatch, config_text=text, password=None,
        )


def test_file_password_is_used_when_env_is_unset(tmp_path, monkeypatch):
    cfg = CONFIG.replace('x}', 'x, password: fromfile}', 1)
    mod = load_backend(tmp_path, monkeypatch, config_text=cfg, password=None)
    assert mod.PASSWORD == 'fromfile'


@pytest.fixture
def unreadable_config(tmp_path, monkeypatch):
    if os.geteuid() == 0:
        pytest.skip('root ignores file modes')
    load_backend(tmp_path, monkeypatch)
    f = tmp_path / 'config' / 'config.yaml'
    f.chmod(0)
    yield
    f.chmod(0o600)


def test_unreadable_config_starts_with_env_password(
    tmp_path, monkeypatch, unreadable_config,
):
    mod = load_backend(tmp_path, monkeypatch, config_text=None)
    assert addresses(mod) == ['192.0.2.1', '192.0.2.2']


def test_unreadable_config_without_password_says_so(
    tmp_path, monkeypatch, unreadable_config,
):
    with pytest.raises(AssertionError, match='No password'):
        load_backend(
            tmp_path, monkeypatch, config_text=None, password=None,
        )
