"""Shared fixtures: backend.py loaded against a stateful fake router."""
import base64
import importlib.util
import json
import pathlib
import re
import socket
import threading
from datetime import datetime

import paramiko
import pytest
from backend_libs import insights
from backend_libs.device import Device
from backend_libs.device import excerpt
from backend_libs.device import LEASE_PROPLIST
from backend_libs.device import NET_KEYS
from backend_libs.device import RouterError
from backend_libs.device import RouterUnreachable
from backend_libs.store import Store
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.hazmat.primitives.asymmetric import rsa

AUTH = {'Authorization': 'Basic ' + base64.b64encode(b'u:pw').decode()}
MAC = '02:00:00:00:00:01'


def row(**kw):
    return json.dumps(kw)


NET_PATHS = {
    True: {
        'vlan': '/interface/vlan', 'dhcp': '/ip/dhcp-server',
        'ap': '/caps-man/interface', 'apcfg': '/caps-man/configuration',
        'dp': '/caps-man/datapath',
    },
    False: {
        'vlan': '/interface/vlan', 'dhcp': '/ip/dhcp-server',
        'ap': '/interface/wifi', 'apcfg': '/interface/wifi/configuration',
        'dp': '/interface/wifi/datapath',
    },
}  # dict[bool, dict[str, str]]: network table paths by `capsman`
ARG_RE = re.compile(r'([\w-]+)=("(?:\\.|[^"\\])*"|\S+)')
TIME_BOUND_RE = re.compile(r'time>"([^"]+)"\] do=\{:put \("(\w+) "')
ROS_ESCAPE_RE = re.compile(r'\\(\\|[0-9A-F]{2}|.)')
FIRST_NEW_ID = 1000
STATEMENT_RE = re.compile(r'(?:"(?:\\.|[^"\\])*"|[^";])+')
MARKER_RE = re.compile(r':put "(ok \d+)"')
MAX_LINE = 65535  # int: a longer exec line is refused with status 0


def markers(cmd: str) -> list[str]:
    """What a router prints for a write script that succeeds."""
    return [f'ok {k}' for k in re.findall(r':put "ok (\d+)"', cmd)]


def unquote(value: str) -> str:
    """Inverse of device.ros_str: `\\XX` bytes are UTF-8, `\\c` is c."""
    if not value.startswith('"'):
        return value
    out = bytearray()
    pos = 1
    while pos < len(value) - 1:
        m = ROS_ESCAPE_RE.match(value, pos)
        if m is None:
            out += value[pos].encode()
            pos += 1
            continue
        code = m.group(1)
        out += bytes.fromhex(code) if len(code) == 2 else code.encode()
        pos = m.end()
    return out.decode()


class Fake:
    def __init__(self):
        self.writes: list[tuple[str, str]] = []
        self.fail_writes = False
        self.fail_write_on: set[str] = set()
        self.fail_write_after: dict[str, int] = {}
        self.down_on_write: set[str] = set()
        # device -> m: the session drops after m ops of a write script
        self.drop_write_after: dict[str, int] = {}
        self.fail_cmd = ''
        self.fail_log: set[str] = set()
        self.down_on_read: set[str] = set()
        self.down_on_read_after_write = False
        self.events: list[tuple[str, str]] = []
        self.read_attempts: list[str] = []
        # the combined read-only poll: rows per device and section
        self.regs: dict[str, list[str]] = {}
        self.leases: dict[str, list[str]] = {}
        self.wifilog: dict[str, list[str]] = {}
        self.poll_fail: set[str] = set()  # the whole exec raises
        # network tables of a refresh: tag -> device -> rows
        self.net: dict[str, dict[str, list[str]]] = {}
        # devices whose router rejects a refresh script that has the extra
        # sections (unknown path, syntax error): the exec fails
        self.refresh_fail_insight: set[str] = set()
        self.poll_err: set[tuple[str, str]] = set()  # (device, tag): `err`
        self.polls: list[tuple[str, str]] = []  # (device, script)
        self.refreshes: list[tuple[str, str]] = []  # ACL + rejection log
        self.log_device = 'r1'  # the router that logs the rejection
        self.added = 0
        self.acl = {
            'r1': [
                row(
                    **{
                        '.id': '*1', 'action': 'reject',
                        'interface': 'private',
                    },
                ),
            ],
            'r2': [
                row(
                    **{
                        '.id': '*9', 'action': 'reject',
                        'interface': 'private',
                    },
                ),
            ],
        }
        self.log = [
            row(
                **{
                    '.id': '*5',
                    'time': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                    'message': f'{MAC}@wifi-2g.1 rejected, forbidden',
                },
            ),
        ]

    def poll_on(self, dev, cmd):
        """Answer a combined script like RouterOS: per section `<tag>
        {row}` lines or `err <tag>`. The registration path must match the
        device type, so a wrong one fails the test."""
        tags = re.findall(r'\(\"(\w+) \"', cmd)
        if 'reg' in tags:
            path = (
                '/caps-man/registration-table' if dev.capsman
                else '/interface/wifi/registration-table'
            )
            assert f'[{path}/print as-value]' in cmd, cmd
        if 'lease' in tags:
            assert (
                '[/ip/dhcp-server/lease/print as-value '
                f'proplist={",".join(LEASE_PROPLIST)}]'
            ) in cmd, cmd
        for tag in NET_KEYS.keys() & set(tags):
            expected = (
                f'[{NET_PATHS[dev.capsman][tag]}/print as-value '
                f'proplist={",".join(NET_KEYS[tag])}]'
            )
            assert expected in cmd, cmd
        if 'acl' not in tags:
            self.polls.append((dev.name, cmd))
            if dev.name in self.poll_fail:
                raise RouterUnreachable('router unreachable')
        else:
            self.refreshes.append((dev.name, cmd))
            if 'vlan' in tags and dev.name in self.refresh_fail_insight:
                raise RouterError('syntax error')
            self.read_attempts.append(dev.name)
            if dev.name in self.down_on_read or (
                self.down_on_read_after_write and self.writes
            ):
                raise RouterUnreachable('router unreachable')
            self.events.append(('read', dev.name))
        state = {
            'reg': self.regs, 'lease': self.leases, 'log': self.wifilog,
            'acl': self.acl,
            'rej': {self.log_device: self.log},
            **{tag: self.net.get(tag, {}) for tag in NET_KEYS},
        }
        bounds = {t: b for b, t in TIME_BOUND_RE.findall(cmd)}
        out = []
        for tag in tags:
            if (dev.name, tag) in self.poll_err or (
                tag == 'rej' and dev.name in self.fail_log
            ):
                out.append(f'err {tag}')
                continue
            rows = state[tag].get(dev.name, [])
            if tag in bounds:
                rows = [r for r in rows if json.loads(r)['time'] > bounds[tag]]
            out += [f'{tag} {r}' for r in rows]
        return out

    def run_on(self, dev, cmd):
        if cmd.startswith('/'):
            return self.write_on(dev, cmd)
        if ':put ("' in cmd:
            return self.poll_on(dev, cmd)
        if 'access-list/print' in cmd:
            self.read_attempts.append(dev.name)
            if dev.name in self.down_on_read or (
                self.down_on_read_after_write and self.writes
            ):
                raise RouterUnreachable('router unreachable')
            self.events.append(('read', dev.name))
            return self.acl[dev.name]
        raise AssertionError(f'unexpected command: {cmd}')

    def write_on(self, dev, script):
        """One exec of `;`-joined statements, as the routers run it: the
        first error stops the script; legacy CAPsMAN prints it and exits 0,
        wifi exits 1 (what Device.run raises). `writes` gets one entry per
        command attempted, `events` one per exec."""
        if dev.name in self.down_on_write:
            raise RouterUnreachable(
                "router unreachable: FileNotFoundError('/secret/key')",
            )
        self.events.append(('write', dev.name))
        if len(script.encode()) > MAX_LINE:
            return [f'max line length {MAX_LINE} exceeded!']
        statements = [s.strip() for s in STATEMENT_RE.findall(script)]
        assert '; '.join(statements) == script, 'broken quoting'
        drop = self.drop_write_after.get(dev.name)
        out: list[str] = []
        ran = 0
        for statement in statements:
            marker = MARKER_RE.fullmatch(statement)
            if marker:
                out.append(marker[1])
                continue
            if ran == drop:
                break
            ran += 1
            self.writes.append((dev.name, statement))
            try:
                if (
                    self.fail_writes or dev.name in self.fail_write_on or
                    (self.fail_cmd and self.fail_cmd in statement) or
                    sum(n == dev.name for n, _ in self.writes) >
                    self.fail_write_after.get(dev.name, len(self.writes))
                ):
                    raise RouterError('failure: boom')
                self.apply(dev.name, statement)
            except RouterError as e:
                out.append(str(e))
                if dev.capsman:
                    return out
                raise RouterError(excerpt(' '.join(out)), out) from None
        if drop is not None:
            raise RouterUnreachable(
                'router unreachable: TimeoutError()', 'read_failed',
            )
        return out

    def apply(self, dev_name, cmd):
        """Apply an add/set/remove/move command to self.acl. Like RouterOS,
        an unknown id changes nothing and fails with
        `no such item (4) (<path>; line 1)`, except a `move` to a missing
        destination, which does nothing and reports nothing."""
        path, _, rest = cmd.partition(' ')
        verb = path.rsplit('/', 1)[1]
        rows = [json.loads(r) for r in self.acl[dev_name]]
        args = {k: unquote(v) for k, v in ARG_RE.findall(cmd)}
        target = rest.split(' ')[0]
        index = next(
            (i for i, r in enumerate(rows) if r['.id'] == target), None,
        )
        ids = {r['.id'] for r in rows}
        missing = (
            (verb != 'add' and target not in ids) or
            (verb == 'move' and args['destination'] == target) or
            (
                verb == 'add' and 'place-before' in args and
                args['place-before'] not in ids
            )
        )
        if missing:
            raise RouterError(f'no such item (4) ({path}; line 1)')
        if verb == 'move' and args['destination'] not in ids:
            return []
        if verb == 'remove':
            del rows[index]
        elif verb == 'move':
            moved = rows.pop(index)
            rows.insert(
                next(
                    i for i, r in enumerate(rows)
                    if r['.id'] == args['destination']
                ), moved,
            )
        elif verb == 'set':
            if 'disabled' in args:
                args['disabled'] = {'yes': 'true', 'no': 'false'}[
                    args['disabled']
                ]
            rows[index].update(args)
        else:
            new = {k: v for k, v in args.items() if k != 'place-before'}
            if 'disabled' in new:
                new['disabled'] = {'yes': 'true', 'no': 'false'}[
                    new['disabled']
                ]
            new = {'.id': f'*{FIRST_NEW_ID + self.added:X}'} | new
            self.added += 1
            before = args.get('place-before')
            rows.insert(
                next(
                    (i for i, r in enumerate(rows) if r['.id'] == before),
                    len(rows),
                ), new,
            )
        self.acl[dev_name] = [json.dumps(r) for r in rows]
        return []


CONFIG = (
    'global: {log_dir: logs, username: u, private_key_file: x}\n'
    'devices:\n'
    '  - {name: r1, address: 192.0.2.1, capsman: true, wifi: false}\n'
    '  - {name: r2, address: 192.0.2.2, capsman: false, wifi: true}\n'
)


def load_backend(
    tmp_path, monkeypatch, fake=None, config_text=CONFIG, password='pw',
):
    """Exec backend.py (module-level startup included) in tmp_path."""
    if config_text is not None:
        (tmp_path / 'config').mkdir(exist_ok=True)
        target = tmp_path / 'config' / 'config.yaml'
        if isinstance(config_text, bytes):
            target.write_bytes(config_text)
        else:
            target.write_text(config_text)
    fake = fake or Fake()
    monkeypatch.setattr(Device, 'run', lambda s, c: fake.run_on(s, c))
    monkeypatch.chdir(tmp_path)
    if password is None:
        monkeypatch.delenv('PATYK_PASSWORD', raising=False)
    else:
        monkeypatch.setenv('PATYK_PASSWORD', password)
    spec = importlib.util.spec_from_file_location(
        'backend_app', pathlib.Path(__file__).parent.parent / 'backend.py',
    )
    backend = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(backend)
    return backend


@pytest.fixture
def mod(tmp_path, monkeypatch):
    fake = Fake()
    backend = load_backend(tmp_path, monkeypatch, fake)
    backend.fake = fake
    return backend


@pytest.fixture
def env(mod):
    return mod.app.test_client(), mod.fake


def post(client, url, body):
    return client.post(url, json=body, headers=AUTH)


@pytest.fixture
def store():
    return Store.open(':memory:')


@pytest.fixture(autouse=True)
def close_stores(monkeypatch):
    """Close every Store a test opened (also those made by load_backend)."""
    opened = []
    init = Store.__init__

    def tracking(self, conn):
        opened.append(conn)
        init(self, conn)
    monkeypatch.setattr(Store, '__init__', tracking)
    yield
    for conn in opened:
        conn.close()


SHIPPED_OUI = pathlib.Path(__file__).parent.parent / 'data' / 'oui.tsv'
REAL_LOAD_OUI = insights.load_oui
OUI_CACHE: dict[str, dict[str, str]] = {}


@pytest.fixture(autouse=True)
def load_the_shipped_vendor_list_once(monkeypatch):
    """Every test that loads backend.py would parse 59k lines again."""
    def load(path, logger):
        if path.resolve() != SHIPPED_OUI.resolve():
            return REAL_LOAD_OUI(path, logger)
        if not OUI_CACHE:
            OUI_CACHE.update(REAL_LOAD_OUI(path, logger))
        return OUI_CACHE
    monkeypatch.setattr(insights, 'load_oui', load)


class Server(paramiko.ServerInterface):
    def check_auth_publickey(self, username, key):
        return paramiko.AUTH_FAILED


def binary_key() -> bytes:
    """A throwaway private key in DER, which paramiko cannot read."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        serialization.Encoding.DER,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )


@pytest.fixture(scope='session')
def keys(tmp_path_factory):
    """Throwaway client key files."""
    folder = tmp_path_factory.mktemp('keys')
    paramiko.RSAKey.generate(2048).write_private_key_file(str(folder / 'rsa'))
    paramiko.ECDSAKey.generate().write_private_key_file(str(folder / 'ecdsa'))
    (folder / 'broken').write_text('not a key')
    (folder / 'empty').write_text('')
    (folder / 'binary').write_bytes(binary_key())
    for name, key in (
        ('locked_ed25519', ed25519.Ed25519PrivateKey.generate()),
        ('locked_rsa', rsa.generate_private_key(65537, 2048)),
    ):
        (folder / name).write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.OpenSSH,
                serialization.BestAvailableEncryption(b'secret'),
            ),
        )
    return folder


@pytest.fixture
def ssh_server():
    """A real paramiko server on loopback that refuses every login; `close`
    drops the connection before the handshake."""
    host_key = paramiko.ECDSAKey.generate()
    transports: list[paramiko.Transport] = []
    servers: list[socket.socket] = []

    def start(close=False):
        sock = socket.create_server(('127.0.0.1', 0))
        servers.append(sock)

        def serve():
            while True:
                try:
                    conn, _ = sock.accept()
                except OSError:
                    return
                if close:
                    conn.recv(1)
                    conn.close()
                    continue
                transport = paramiko.Transport(conn)
                transports.append(transport)
                transport.add_server_key(host_key)
                transport.start_server(threading.Event(), Server())
        threading.Thread(target=serve, daemon=True).start()
        return sock.getsockname()[1]
    yield start
    for sock in servers:
        sock.shutdown(socket.SHUT_RDWR)
        sock.close()
    for transport in transports:
        transport.close()
