import ipaddress
import re
import unicodedata

MAC_RE = re.compile(
    r'(?:[0-9A-F]{2}([:-])(?:[0-9A-F]{2}\1){4}[0-9A-F]{2}'
    r'|[0-9A-F]{4}\.[0-9A-F]{4}\.[0-9A-F]{4}|[0-9A-F]{12})',
    re.IGNORECASE,
)
ID_RE = re.compile(r'\*[0-9A-F]+')
MASTER_ID_RE = re.compile(r'[0-9a-f]{32}')
SNAPSHOT_RE = re.compile(r'\d{8}T\d{12}-[0-9a-f]{8}')
IFACE_RE = re.compile(r'[\w.\-]+')
# a master rule's interface that names a network: `@<network id>`; '@' is
# outside IFACE_RE, so a token can never be sent to a router
NET_TOKEN_RE = re.compile(r'@[1-9][0-9]*')
ACTIONS = ('accept', 'reject')
MAX_COMMENT = 200
MAX_DEVICE_NAME = 40  # int: characters
MAX_HOSTNAME = 253  # int: characters
MAX_PORT = 65535  # int
DEVICE_TYPES = ('capsman', 'wifi')  # tuple[str, ...]
HOSTNAME_RE = re.compile(r'[A-Za-z0-9-]{1,63}(\.[A-Za-z0-9-]{1,63})*')
# printable to str.isprintable, yet drawn as nothing: fillers, the blank
# braille cell, variation selectors and the grapheme joiner
INVISIBLE_RE = re.compile(
    '[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164'
    '\ufe00-\ufe0f\uffa0\U000e0100-\U000e01ef]',
)
# no `+`: RouterOS reads it as the start of console flags
USERNAME_RE = re.compile(r'[A-Za-z0-9._-]{1,64}')


def _text(value: object, what: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f'{what} must be a string')
    return value


def mac(value: object) -> str:
    """Accepts aa:bb:.., AA-BB-.., aabb.ccdd.eeff and aabbccddeeff."""
    v = _text(value, 'mac').strip()
    if not MAC_RE.fullmatch(v):
        raise ValueError('invalid MAC address')
    v = re.sub(r'[:.\-]', '', v).upper()
    return ':'.join(v[i:i + 2] for i in range(0, 12, 2))


def rule_id(value: object) -> str:
    v = _text(value, 'id')
    if not ID_RE.fullmatch(v):
        raise ValueError('invalid rule id')
    return v


def order(value: object) -> list[str]:
    if not isinstance(value, list):
        raise ValueError('order must be a list of distinct master rule ids')
    if not all(
        isinstance(v, str) and MASTER_ID_RE.fullmatch(v) for v in value
    ) or len(set(value)) != len(value):
        raise ValueError('order must be a list of distinct master rule ids')
    return list(value)


def snapshot_id(value: object) -> str:
    v = _text(value, 'id')
    if not SNAPSHOT_RE.fullmatch(v):
        raise ValueError('invalid snapshot id')
    return v


def interface(value: object) -> str:
    """Empty means no interface; 'any' is RouterOS's spelling of that and
    device rules are read back as empty."""
    v = _text(value, 'interface')
    if v == 'any':
        return ''
    if v and not IFACE_RE.fullmatch(v):
        raise ValueError('invalid interface name')
    return v


def master_interface(value: object) -> str:
    """An interface of a master rule: a network token or a plain one."""
    if isinstance(value, str) and NET_TOKEN_RE.fullmatch(value):
        return value
    return interface(value)


def action(value: object) -> str:
    v = _text(value, 'action')
    if v not in ACTIONS:
        raise ValueError('action must be accept or reject')
    return v


def comment(value: object, allow_empty: bool = False) -> str:
    v = _text(value, 'comment')
    if not v and not allow_empty:
        raise ValueError('comment is required')
    if len(v) > MAX_COMMENT:
        raise ValueError(f'comment longer than {MAX_COMMENT} characters')
    if not v.isprintable():
        raise ValueError('comment must not contain control characters')
    return v


def flag(value: object, what: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f'{what} must be a boolean')
    return value


def nfc(name: str) -> str:
    """One spelling for names that look the same."""
    return unicodedata.normalize('NFC', name)


def device_name(value: object) -> str:
    v = nfc(_text(value, 'name').strip())
    if (
        not 0 < len(v) <= MAX_DEVICE_NAME or not v.isprintable()
        or INVISIBLE_RE.search(v)
    ):
        raise ValueError(
            f'name must be 1 to {MAX_DEVICE_NAME} printable characters',
        )
    if not v[0].isalnum():
        raise ValueError('name must start with a letter or digit')
    if '/' in v or '|' in v:
        raise ValueError('name must not contain / or |')
    if v.casefold() == 'master':  # the master's row in the MAC check
        raise ValueError('name master is reserved')
    return v


def device_address(value: object) -> str:
    v = _text(value, 'address')
    try:
        ip = ipaddress.ip_address(v)
    except ValueError:
        if (
            len(v) <= MAX_HOSTNAME and HOSTNAME_RE.fullmatch(v)
            # digits and dots are a mistyped IPv4, not a host name
            and v.strip('0123456789.')
        ):
            return v
    else:
        if not getattr(ip, 'scope_id', None):
            return v
    raise ValueError('address must be an IPv4 or IPv6 address or a host name')


def device_port(value: object) -> int | None:
    if value is None:
        return None
    if (
        not isinstance(value, int) or isinstance(value, bool)
        or not 0 < value <= MAX_PORT
    ):
        raise ValueError(f'port must be a whole number from 1 to {MAX_PORT}')
    return value


def device_username(value: object) -> str | None:
    """None (or empty) means the global username."""
    if value is None or value == '':
        return None
    v = _text(value, 'username')
    if not USERNAME_RE.fullmatch(v):
        raise ValueError(
            'username must be 1 to 64 characters of A-Z a-z 0-9 . _ -',
        )
    return v


def device_type(value: object) -> str:
    v = _text(value, 'type')
    if v not in DEVICE_TYPES:
        raise ValueError('type must be capsman or wifi')
    return v
