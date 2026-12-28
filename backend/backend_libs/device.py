import json
import pathlib
from collections.abc import Callable
from collections.abc import Sequence
from datetime import datetime
from datetime import timedelta

import paramiko
from backend_libs import validators
from backend_libs.config import Config
from backend_libs.logger import Logger

SSH_TIMEOUT = 10
CMD_TIMEOUT = 20
MAX_SCRIPT = 60_000  # int: bytes of one exec line; routers refuse over 65535
KNOWN_HOSTS = pathlib.Path('config/known_hosts')
LOG_TIME_FORMAT = '%Y-%m-%d %H:%M:%S'


NET_KEYS: dict[str, tuple[str, ...]] = {
    'vlan': ('name', 'vlan-id', 'comment'),
    'dhcp': ('name', 'interface'),
    'ap': ('name', 'configuration', 'datapath', 'datapath.vlan-id'),
    'apcfg': ('name', 'ssid', 'datapath', 'datapath.vlan-id'),
    'dp': ('name', 'vlan-id', 'interface-list'),
}  # the only keys read from the network tables: wifi configurations carry
# a passphrase, so the router is asked for these and nothing else
LEASE_PROPLIST: tuple[str, ...] = (
    'address', 'mac-address', 'host-name', 'server', 'dynamic', 'status',
    'class-id', 'comment', 'last-seen',
)  # without a proplist RouterOS leaves class-id out of the lease rows
WIFI_ACL_PROPLIST: tuple[str, ...] = (
    'disabled', 'comment', 'mac-address', 'interface', 'action',
    'last-logged-in',
)  # wifi-qcom leaves last-logged-in out of the rows unless it is asked for
CORE = ('acl', 'rej')  # tuple[str, ...]: what a refresh cannot do without
INSIGHT = (
    'reg', 'lease', 'log', 'vlan', 'dhcp', 'ap', 'apcfg', 'dp',
)  # tuple[str, ...]: what a refresh reads besides the ACL and the rejections;
# a refresh is a complete poll, so the log cursor advances with it


MAX_ERROR_CHARS = 500  # int: how much router output goes into an error


def excerpt(text: str) -> str:
    """The start of a router's output, so a script that echoes whole
    tables before failing does not flood the log."""
    if len(text) <= MAX_ERROR_CHARS:
        return text
    return f'{text[:MAX_ERROR_CHARS]}... ({len(text)} chars)'


class RouterError(Exception):
    def __init__(self, message: str, output: Sequence[str] = ()) -> None:
        super().__init__(message)
        self.output = output  # uncut: the router's lines of a failed exec


class RouterUnreachable(RouterError):
    """The SSH exec itself failed, as opposed to the router rejecting or
    garbling the script. `reason` says why, without any exception text."""

    def __init__(self, message: str, reason: str = 'unreachable') -> None:
        super().__init__(message)
        self.reason = reason


class HostKeyRejected(paramiko.SSHException):
    pass


class RejectUnknown(paramiko.MissingHostKeyPolicy):
    """paramiko.RejectPolicy with an exception that can be told apart."""

    def missing_host_key(self, client, hostname, key):
        raise HostKeyRejected(f'Server {hostname!r} not found in known_hosts')


def loadable_key(path: str) -> bool:
    """Whether the key file holds a private key paramiko can read."""
    for kind in (paramiko.RSAKey, paramiko.ECDSAKey, paramiko.Ed25519Key):
        try:
            kind.from_private_key_file(path)
            return True
        except Exception:  # the exception may hold the file's content
            pass
    return False


def failure_reason(
    e: Exception, client: paramiko.SSHClient, connected: bool,
    key_file: str | None,
) -> str:
    """Why a session failed, first match wins."""
    if connected:
        return 'read_failed'
    if isinstance(e, (HostKeyRejected, paramiko.BadHostKeyException)):
        return 'host_key_rejected'
    # a socket error leaves filename None; a key file error does not
    if isinstance(e, OSError) and e.filename is not None:
        return 'error'
    # an AuthenticationException too, but the router never saw a key
    if isinstance(e, paramiko.PasswordRequiredException):
        return 'error'
    if isinstance(e, paramiko.AuthenticationException):
        return 'auth_failed'
    # paramiko re-raises only the last key type's error, so a refused RSA or
    # ECDSA key ends as SSHException('Invalid key'), as a corrupt file does
    transport = client.get_transport()
    if (
        isinstance(e, paramiko.SSHException) and transport is not None
        and transport.initial_kex_done
    ):
        return 'error' if key_file and not loadable_key(key_file) else (
            'auth_failed'
        )
    return 'unreachable'


def ros_str(s: str) -> str:
    """Quote a string for RouterOS; `$` and `?` are escaped to stop
    variable substitution and the console's inline help. The console
    strips raw non-ASCII bytes and a raw control character would break the
    exec line, so everything but printable ASCII goes out as \\XX UTF-8
    byte escapes."""
    q = s.replace('\\', '\\\\').replace('"', '\\"').replace(
        '$', '\\$',
    ).replace('?', '\\?')
    return '"' + ''.join(
        c if c.isascii() and c.isprintable() else ''.join(
            f'\\{b:02X}' for b in c.encode()
        )
        for c in q
    ) + '"'


def decode_line(raw: bytes) -> str:
    """UTF-8, else cp1250 (comments typed in Winbox); never raises."""
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError:
        return raw.decode('cp1250', 'replace')


def parse_rows(lines: list[str]) -> list[dict]:
    """Parse lines of `:put [:serialize to=json $r]` output into dicts."""
    rows = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if not line.startswith('{'):
            raise RouterError(line)
        rows.append(json.loads(line))
    return rows


def parse_tagged(
    lines: list[str], tags: tuple[str, ...],
) -> tuple[dict[str, list[dict]], set[str]]:
    """Parse the output of a combined read: `<tag> {json}` is a row of that
    section, `err <tag>` a section that failed on the router. Anything else
    is an error message of the router."""
    rows: dict[str, list[dict]] = {tag: [] for tag in tags}
    failed: set[str] = set()
    for line in lines:
        line = line.strip()
        if not line:
            continue
        head, _, body = line.partition(' ')
        if head == 'err' and body in tags:
            failed.add(body)
        elif head in tags and body.startswith('{'):
            try:
                rows[head].append(json.loads(body))
            except ValueError as e:
                raise RouterError(line) from e
        else:
            raise RouterError(line)
    return rows, failed


def parsed_time(value: object) -> str | None:
    """The value if it is a log time, else None."""
    if not isinstance(value, str):
        return None
    try:
        datetime.strptime(value, LOG_TIME_FORMAT)
    except ValueError:
        return None
    return value


def time_bound(cursor: str | None) -> str:
    """` and time>"<cursor - 1 s>"` for a router-side filter, or '' when
    there is no cursor or it is not a log time. The second back re-reads the
    cursor's own second, as only `>` is verified on the routers."""
    cursor = parsed_time(cursor)
    if cursor is None:
        return ''
    back = datetime.strptime(cursor, LOG_TIME_FORMAT) - timedelta(seconds=1)
    return f' and time>"{back.strftime(LOG_TIME_FORMAT)}"'


def to_rule(row: dict, device: str, number: int) -> dict:
    # RouterOS omits unset keys; a missing action means accept.
    try:
        rule_id = validators.rule_id(row.get('.id'))
    except ValueError as e:
        raise RouterError(f'router sent an invalid rule id: {e}') from e
    for key in ('comment', 'mac-address', 'interface', 'action'):
        if not isinstance(row.get(key, ''), str):
            raise RouterError(
                f'router sent a non-text {key} in rule {rule_id}',
            )
    return {
        'device': device,
        'id': rule_id,
        'number': number,
        'disabled': str(row.get('disabled', 'false')).lower() == 'true',
        'comment': row.get('comment', ''),
        'mac': row.get('mac-address', '').upper(),
        'interface': '' if row.get('interface') == 'any'
        else row.get('interface', ''),
        'action': row.get('action', 'accept'),
        'last_logged_in': parsed_time(row.get('last-logged-in')),
    }


def to_log_entry(row: dict) -> tuple[datetime, str] | None:
    message, when = row.get('message'), row.get('time')
    if not isinstance(message, str) or not isinstance(when, str):
        return None
    try:
        t = datetime.strptime(when, LOG_TIME_FORMAT)
    except ValueError:
        return None
    return (t, message)


class Device:
    """A single MikroTik device, queried by running commands over SSH."""

    def __init__(
            self,
            conf: Config,
            name: str,
            address: str,
            capsman: bool,
            port: int,
            username: str,
            logger: Logger,
    ) -> None:
        self.conf = conf
        self.name = name
        self.address = address
        self.capsman = capsman
        self.port = port
        self.username = username
        self.logger = logger
        # Called once per execute, before the first exec; raising aborts it.
        self.before_write: Callable[[], None] | None = None

    @property
    def acl_path(self) -> str:
        if self.capsman:
            return '/caps-man/access-list'
        return '/interface/wifi/access-list'

    @property
    def reg_path(self) -> str:
        if self.capsman:
            return '/caps-man/registration-table'
        return '/interface/wifi/registration-table'

    @property
    def net_paths(self) -> dict[str, str]:
        """The table of each NET_KEYS tag."""
        if self.capsman:
            ap, apcfg, dp = (
                '/caps-man/interface', '/caps-man/configuration',
                '/caps-man/datapath',
            )
        else:
            ap, apcfg, dp = (
                '/interface/wifi', '/interface/wifi/configuration',
                '/interface/wifi/datapath',
            )
        return {
            'vlan': '/interface/vlan', 'dhcp': '/ip/dhcp-server',
            'ap': ap, 'apcfg': apcfg, 'dp': dp,
        }

    def run(self, cmd: str) -> list[str]:
        """Run one RouterOS command, return its output lines."""
        key_file = self.conf.private_key_file or None
        client = paramiko.SSHClient()
        connected = False
        try:
            if KNOWN_HOSTS.exists():
                client.load_host_keys(str(KNOWN_HOSTS))
                client.set_missing_host_key_policy(RejectUnknown())
            else:
                client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            client.connect(
                hostname=self.address,
                port=self.port,
                username=self.username,
                key_filename=key_file,
                look_for_keys=key_file is None,
                timeout=SSH_TIMEOUT,
                auth_timeout=SSH_TIMEOUT,
                banner_timeout=SSH_TIMEOUT,
            )
            connected = True
            _, stdout, stderr = client.exec_command(cmd, timeout=CMD_TIMEOUT)
            out = [decode_line(x) for x in stdout.read().splitlines()]
            err = [decode_line(x) for x in stderr.read().splitlines()]
            status = stdout.channel.recv_exit_status()
        except (paramiko.SSHException, OSError, EOFError) as e:
            raise RouterUnreachable(
                f'router unreachable: {e!r}',
                failure_reason(e, client, connected, key_file),
            ) from e
        except ValueError as e:
            # a binary key or known_hosts file raises UnicodeDecodeError, whose
            # repr is the whole file: keep the type name only, and no chain
            raise RouterUnreachable(
                f'SSH setup failed: {type(e).__name__}', 'error',
            ) from None
        finally:
            client.close()
        if status != 0:
            raise RouterError(excerpt(' '.join(out + err)), out + err)
        return out + err

    def get_acl(self) -> list[dict]:
        rows = parse_rows(
            self.run(
                f':foreach r in=[{self.acl_path}/print as-value] '
                'do={:put [:serialize to=json $r]}',
            ),
        )
        return [to_rule(r, self.name, n) for n, r in enumerate(rows)]

    def read(
        self, tags: tuple[str, ...],
        since: dict[str, str | None] | None = None,
    ) -> tuple[dict[str, list[dict]], set[str]]:
        """Read-only: the named sections in one SSH exec. Each runs on its
        own, so one that fails on the router (`err <tag>`) does not hide the
        others. `since` maps `rej` and `log` to a cursor (router time); that
        section then asks only for lines after it. Returns (rows by tag,
        failed tags); raises RouterError if the exec itself failed."""
        since = since or {}
        # wifi-qcom has no info-level rejection line; the debug text is
        # unverified, so match loosely here and in log.py.
        rejected = (
            'message~"rejected"' if self.capsman
            else 'topics~"wireless" and message~"reject|access.\\?list"'
        )
        sections = {
            'acl': f'{self.acl_path}/print as-value' + (
                '' if self.capsman
                else f' proplist={",".join(WIFI_ACL_PROPLIST)}'
            ),
            'rej': (
                f'/log/print as-value where {rejected}'
                f'{time_bound(since.get("rej"))}'
            ),
            'reg': f'{self.reg_path}/print as-value',
            'lease': (
                '/ip/dhcp-server/lease/print as-value '
                f'proplist={",".join(LEASE_PROPLIST)}'
            ),
            'log': (
                '/log/print as-value where topics~"wireless|caps" '
                f'and message~"connected|roamed"{time_bound(since.get("log"))}'
            ),
            **{
                tag: f'{path}/print as-value '
                f'proplist={",".join(NET_KEYS[tag])}'
                for tag, path in self.net_paths.items()
            },
        }
        script = '; '.join(
            f':do {{:foreach r in=[{sections[tag]}] do={{:put ("{tag} " . '
            f'[:serialize to=json $r])}}}} on-error={{:put "err {tag}"}}'
            for tag in tags
        )
        rows, failed = parse_tagged(self.run(script), tags)
        for tag in NET_KEYS.keys() & set(tags):
            rows[tag] = [
                {k: r[k] for k in NET_KEYS[tag] if k in r}
                for r in rows[tag]
            ]
        return rows, failed

    def poll(
        self, since: str | None = None,
    ) -> tuple[dict[str, list[dict]], set[str]]:
        """The registration table, the DHCP leases and the wireless
        connect/disconnect/roam log lines after the `since` cursor."""
        return self.read(('reg', 'lease', 'log'), {'log': since})

    def refresh(
        self, since: dict[str, str | None] | None = None,
    ) -> tuple[
        list[dict] | None, list[tuple[datetime, str]] | None,
        dict[str, list[dict] | None],
    ]:
        """The ACL and the rejection log lines, plus the registration table,
        the DHCP leases, the wifi connect log and the network
        configuration, in one SSH exec.
        None for a section that failed on the router. If the router
        rejects the script (an unknown path fails the whole parse), the
        ACL and log are read again alone, in a second exec, and every extra
        section is None. Raises RouterError if the exec failed or the ACL
        is unusable."""
        try:
            rows, failed = self.read(CORE + INSIGHT, since)
        except RouterUnreachable:
            raise
        except RouterError as e:
            self.logger.log(
                'error', self.name,
                f'insight read failed, retrying without it: {e}',
            )
            rows, failed = self.read(CORE, since)
            failed |= set(INSIGHT)
        rules = None if 'acl' in failed else [
            to_rule(r, self.name, n) for n, r in enumerate(rows['acl'])
        ]
        entries = None if 'rej' in failed else [
            e for e in map(to_log_entry, rows['rej']) if e
        ]
        extra = {
            tag: None if tag in failed else rows[tag] for tag in INSIGHT
        }
        return rules, entries, extra

    def _write(self, part: list[str], done: int, total: int) -> None:
        """Send one part; `done` ops of `total` were confirmed before it."""
        want = [f'ok {done + i}' for i in range(1, len(part) + 1)]
        try:
            out, clean = self.run('; '.join(part)), True
        except RouterUnreachable as e:
            span = f'ops {done + 1}-{done + len(part)} of {total}'
            what = (
                f'exec not completed, {span} may have been applied'
                if e.reason == 'read_failed' else f'{span} not sent'
            )
            raise RouterUnreachable(f'{what}: {e}', e.reason) from e
        except RouterError as e:
            out, clean = list(e.output), False
        out = [line.strip() for line in out if line.strip()]
        # legacy CAPsMAN exits 0 on a failed command: only the markers prove
        # success. A move to a missing destination is silent and passes here.
        if clean and out == want:
            return
        # the highest marker proves the earlier ops ran, even if text printed
        # without a newline swallowed one of their markers
        sent = done + len(part)
        last = max((i for i, m in enumerate(want, 1) if m in out), default=0)
        k = done + last + 1
        what = (
            f'no confirmation of op {k} of {total}; '
            f'ops {k}-{sent} may have been applied'
            if k <= sent else
            f'ops 1-{sent} of {total} confirmed, but the exec failed'
        )
        other = ' '.join(line for line in out if line not in want)
        if other:
            what += f'; router output: {excerpt(other)}'
        raise RouterError(what)

    def command(self, op: dict) -> str:
        """The RouterOS command for one op. Ids, mac, interface and action
        are validated here as well as by the callers, so no value from a
        router or a snapshot can add arguments to a command; raises
        ValueError."""
        path = self.acl_path
        kind = op['op']
        if kind == 'remove':
            return f"{path}/remove {validators.rule_id(op['id'])}"
        if kind == 'move':
            return (
                f"{path}/move {validators.rule_id(op['id'])} "
                f"destination={validators.rule_id(op['before'])}"
            )
        if kind == 'set':
            return (
                f"{path}/set {validators.rule_id(op['id'])} "
                f"{_args(op['fields'])}"
            )
        rule = op['rule']
        if not rule['disabled']:
            rule = {k: v for k, v in rule.items() if k != 'disabled'}
        cmd = f"{path}/add {_args(rule)}"
        if op['before']:
            cmd += f" place-before={validators.rule_id(op['before'])}"
        return cmd

    def execute(self, ops: list[dict]) -> None:
        """Run the ops in one exec, split only above MAX_SCRIPT. All are
        validated before anything is sent; the router stops at the first
        failing command."""
        steps = [
            f'{self.command(op)}; :put "ok {k}"' for k, op in enumerate(ops, 1)
        ]
        if not steps:
            return
        parts: list[list[str]] = []
        size = 0
        for step in steps:
            length = len(step.encode())
            if parts and size + len('; ') + length <= MAX_SCRIPT:
                parts[-1].append(step)
                size += len('; ') + length
            else:
                parts.append([step])
                size = length
        if self.before_write:
            self.before_write()
        done = 0
        for part in parts:
            self._write(part, done, len(steps))
            done += len(part)

    def set_disabled(self, rule_id: str, disabled: bool) -> None:
        self.execute(
            [{'op': 'set', 'id': rule_id, 'fields': {'disabled': disabled}}],
        )

    def update_rule(self, rule_id: str, fields: dict) -> None:
        """fields may hold mac, interface, action, comment, disabled
        (pre-validated)."""
        self.execute([{'op': 'set', 'id': rule_id, 'fields': fields}])


def _args(fields: dict) -> str:
    """key=value arguments in a fixed order. An empty mac or interface is
    omitted from an add, where empty means unset; on a set it would be a
    clear, which callers refuse."""
    args = []
    for name, flag in (('mac', 'mac-address'), ('interface', 'interface')):
        if fields.get(name):
            check = validators.mac if name == 'mac' else validators.interface
            args.append(f'{flag}={check(fields[name])}')
    if 'action' in fields:
        args.append(f"action={validators.action(fields['action'])}")
    if 'comment' in fields:
        args.append(f"comment={ros_str(fields['comment'])}")
    if 'disabled' in fields:
        args.append(f"disabled={'yes' if fields['disabled'] else 'no'}")
    return ' '.join(args)
