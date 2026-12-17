import os
import pathlib
from datetime import datetime

from backend_libs.configmanager import ConfigManager
from backend_libs.history import History
from backend_libs.store import config_hash
from backend_libs.store import Store

REIMPORT_ENV = 'PATYK_REIMPORT_CONFIG'
DEFAULT_HISTORY_LIMIT = 200  # int: snapshots kept
DEFAULT_POLL_INTERVAL = 900  # int: seconds between polls
MIN_POLL_INTERVAL = 60  # int: shortest allowed interval; 0 turns polling off


def check_history_limit(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise AssertionError('global.history_limit must be an integer >= 1')
    return value


def check_poll_interval(value: object) -> int:
    if (
        not isinstance(value, int) or isinstance(value, bool)
        or value < 0 or 0 < value < MIN_POLL_INTERVAL
    ):
        raise AssertionError(
            'global.poll_interval must be 0 (off) or an integer '
            f'>= {MIN_POLL_INTERVAL}',
        )
    return value


def sync_config(
    store: Store, cm: ConfigManager, history_dir: pathlib.Path,
) -> list[tuple[str, str]]:
    """Import config.yaml into the DB on first start; later it is only
    compared (and re-imported if PATYK_REIMPORT_CONFIG=1). Returns log
    messages, because the logger is built from the result."""
    config_file = pathlib.Path(cm.filename)
    first = store.get_setting('_imported_at') is None
    if not config_file.exists():
        if first:
            raise AssertionError(f'Config file {config_file} not accessible!')
        return []
    valid = cm.check_config_file()
    config = cm.read_config() if valid else {}
    if not first:
        if valid and config_hash(config) == store.get_setting('_config_hash'):
            return []
        if os.environ.get(REIMPORT_ENV) != '1':
            return [(
                'warning',
                f'{config_file} differs from patyk.db and is IGNORED for '
                f'devices/settings; set {REIMPORT_ENV}=1 to re-import',
            )]
    if not valid:
        raise AssertionError('Config file not loaded.')
    limit = check_history_limit(
        config['global'].get('history_limit', DEFAULT_HISTORY_LIMIT),
    )
    check_poll_interval(
        config['global'].get('poll_interval', DEFAULT_POLL_INTERVAL),
    )
    count = 0
    with store.transaction():
        store.import_config(config)
        if first:
            count = History(store, limit).import_dir(history_dir)
            store.set_setting('_imported_at', datetime.now().isoformat())
    if not first:
        return [('info', f're-imported {config_file} into patyk.db')]
    return [(
        'info',
        f'imported {config_file} and {count} snapshots into patyk.db; '
        f'{history_dir}/*.json are no longer used (kept as backup)',
    )]
