import re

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
