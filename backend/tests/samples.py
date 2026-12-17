"""Rows shaped like the routers' `:serialize to=json` output, with made-up
MACs, names and addresses."""
import json

CCR_MAC = '02:00:00:00:00:0A'
AX3_MAC = '02:00:00:00:00:0B'
LEASE_MAC = '02:00:00:00:00:0C'
OLD_MAC = '02:00:00:00:00:0D'

# legacy CAPsMAN: rx-signal is a number, uptime a duration, no band
CCR_REG = {
    '.id': '*3', 'interface': 'ap-room-1-2g', 'mac-address': CCR_MAC,
    'rx-signal': -58, 'ssid': 'net-iot', 'uptime': '1970-01-03 07:15:42',
}
# wifi-qcom: signal is a number, band a list, last-activity a duration
AX3_REG = {
    '.id': '*1A2B', 'auth-type': 'wpa2-psk', 'authorized': True,
    'band': ['2ghz-n'], 'comment': 'c', 'interface': 'wifi131-2g',
    'last-activity': '00:00:00', 'mac-address': AX3_MAC, 'signal': -41,
    'ssid': 'net-2g', 'uptime': '1970-01-19 13:20:36',
}
LEASE = {
    '.id': '*1F', 'address': '192.0.2.15', 'host-name': 'host-a',
    'last-seen': '19h7m11s', 'mac-address': LEASE_MAC,
    'server': 'private-dhcp', 'status': 'waiting',
    'class-id': 'udhcp 1.24.1',
}
LEASE_NEVER = {
    '.id': '*20', 'address': '192.0.2.16', 'last-seen': 'never',
    'mac-address': CCR_MAC, 'server': 'private-dhcp', 'status': 'bound',
}
LEASE_OLD = {
    '.id': '*21', 'address': '192.0.2.17', 'host-name': 'host-old',
    'last-seen': '57w7h12m50s', 'mac-address': OLD_MAC,
    'server': 'private-dhcp', 'status': 'waiting',
}


def log_row(message, time, topics=('wireless', 'info')):
    return {
        '.id': '*9', 'message': message, 'time': time, 'topics': list(topics),
    }


WIFI_CONNECTED = f'{AX3_MAC}@wifi131-2g(net-2g) connected'
WIFI_DISCONNECTED = f'{AX3_MAC}@wifi131-2g(net-2g) disconnected'
WIFI_ROAMED = (
    f'{AX3_MAC}@wifi131-2g(net-2g) roamed to {AX3_MAC}@wifi190-5g(net-5g)'
)
CAPS_CONNECTED = f'{CCR_MAC}@ap-room-1-2g connected, signal strength -75'
CAPS_DISCONNECTED = (
    f'{CCR_MAC}@ap-room-1-2g disconnected, group key timeout, '
    'signal strength -91'
)


def lines(tag, *rows):
    return [f'{tag} {json.dumps(r)}' for r in rows]
