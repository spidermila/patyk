"""The managed routers in the DB: checks on an add or edit, and all SQL that
touches a device name. Rows are in the Store.config_dict() shape, where an
unset port or username is absent. The writers expect the caller's
transaction."""
import ipaddress
from collections.abc import Callable
from typing import Any

from backend_libs import validators
from backend_libs.configmanager import effective_port
from backend_libs.history import History
from backend_libs.lastused import STATE
from backend_libs.sightings import CURSOR
from backend_libs.sightings import POLL_STATUS
from backend_libs.store import DEVICE_COLUMNS
from backend_libs.store import Store

CHECKS: dict[str, Callable[[object], Any]] = {
    'name': validators.device_name,
    'address': validators.device_address,
    'port': validators.device_port,
    'username': validators.device_username,
    'type': validators.device_type,
}
NAMED_TABLES = ('network_members', 'rule_use')  # rows that are only live state
HISTORY_TABLES = ('sightings', 'sessions')  # rows kept after a removal


class DeviceError(Exception):
    def __init__(
        self, status: int, error: str, field: str | None = None,
    ) -> None:
        super().__init__(error)
        self.status = status
        self.error = error
        self.field = field


def username_required() -> DeviceError:
    return DeviceError(
        400, 'username is required: no global username is set', 'username',
    )


def get(store: Store, name: object) -> dict | None:
    return next(
        (d for d in store.config_dict()['devices'] if d['name'] == name), None,
    )


def view(row: dict) -> dict:
    """A row as the API shows it."""
    return {
        'name': row['name'], 'address': row['address'],
        'port': row.get('port'), 'username': row.get('username'),
        'type': 'capsman' if row['capsman'] else 'wifi',
    }


def address_key(row: dict, gl: dict) -> tuple[object, int]:
    """What no two devices may share: the address and the effective port."""
    try:
        address: object = ipaddress.ip_address(row['address'])
    except ValueError:
        address = row['address'].casefold()
    return address, effective_port(row.get('port'), gl.get('port'))


def check(
    store: Store, history: History, data: dict, row: dict | None,
    required: tuple[str, ...] = ('name', 'address', 'type'),
) -> dict:
    """The row that adding `data`, or editing `row` by it, would store; raises
    DeviceError 400 or 409. A field equal to the stored value is not
    validated, so legacy values pass."""
    config = store.config_dict()
    gl = config['global']
    old = view(row) if row else {}
    if row is None:
        for field in required:
            if field not in data:
                raise DeviceError(400, f'{field} is required', field)
        data = {'port': None, 'username': None, **data}
    changed: dict[str, Any] = {}
    for field, validate in CHECKS.items():
        if field not in data or (
            row and type(data[field]) is type(old[field])
            and data[field] == old[field]
        ):
            continue
        try:
            value = validate(data[field])
        except ValueError as e:
            raise DeviceError(400, str(e), field) from e
        if field == 'username' and value is None and not gl.get('username'):
            raise username_required()
        if row is None or value != old[field]:
            changed[field] = value
    new = dict(row or {})
    for field, value in changed.items():
        if field == 'type':
            new['capsman'] = value == 'capsman'
            new['wifi'] = value == 'wifi'
        elif value is None:
            new.pop(field, None)
        else:
            new[field] = value
    others = [
        d for d in config['devices'] if not row or d['name'] != row['name']
    ]
    if 'name' in changed:
        name = changed['name']
        if any(
            validators.nfc(d['name']).casefold() == name.casefold()
            for d in others
        ):
            raise DeviceError(409, 'name_taken', 'name')
        if row and name in history.device_names():
            raise DeviceError(409, 'name_in_history', 'name')
    if {'address', 'port'} & changed.keys() and address_key(new, gl) in {
        address_key(d, gl) for d in others
    }:
        raise DeviceError(409, 'address_taken', 'address')
    return new


def values(row: dict) -> tuple:
    return (
        row['name'], row['address'],
        *(row.get(c) for c in DEVICE_COLUMNS),
        int(row['capsman']), int(row['wifi']),
    )


def move_settings(store: Store, old: str, new: str | None) -> None:
    """Move the per-device settings keys of `old` to `new`, or drop them."""
    for key in (STATE, CURSOR, POLL_STATUS):
        setting = store.get_setting(key)
        if setting is None:
            continue
        table = setting['devices'] if key == POLL_STATUS else setting
        if old not in table:
            continue
        value = table.pop(old)
        if new is not None:
            table[new] = value
        store.set_setting(key, setting)


def forget(store: Store, name: str) -> None:
    """Drop the live state stored under `name` and close its open sessions."""
    for table in NAMED_TABLES:
        store.execute(f'DELETE FROM {table} WHERE device=?', (name,))
    move_settings(store, name, None)
    store.execute(
        'UPDATE sessions SET ended=last_seen '
        'WHERE device=? AND ended IS NULL', (name,),
    )


def add(store: Store, row: dict) -> None:
    # a YAML re-import can leave rows of a dropped device with this name
    forget(store, row['name'])
    store.execute(
        'INSERT INTO devices (name, address, port, username, capsman, wifi, '
        'position) VALUES (?, ?, ?, ?, ?, ?, '
        '(SELECT COALESCE(MAX(position), -1) + 1 FROM devices))', values(row),
    )


def update(store: Store, history: History, old: str, row: dict) -> None:
    new = row['name']
    if new != old:
        forget(store, new)
        for table in NAMED_TABLES + HISTORY_TABLES:
            store.execute(
                f'UPDATE {table} SET device=? WHERE device=?', (new, old),
            )
        move_settings(store, old, new)
        history.rename_device(old, new)
    store.execute(
        'UPDATE devices SET name=?, address=?, port=?, username=?, '
        'capsman=?, wifi=? WHERE name=?', (*values(row), old),
    )


def remove(store: Store, name: str) -> None:
    forget(store, name)
    store.execute('DELETE FROM devices WHERE name=?', (name,))
