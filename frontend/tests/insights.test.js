import { describe, it, expect } from 'vitest'
import { netName, networkChip, deviceLine, historyLine, leaseLine, deviceFacts, STALE_DAYS } from '@/insights'

const NOW = new Date('2026-12-16T12:00:00')
const HIST = (extra = {}) => ({
  seen_before: true, first_seen: '2025-12-01 08:00:00', last_seen: '2026-12-10 21:30:00', last_ap: 'ap-1', last_network: null,
  sessions: 14, past_lease: null, last_decision: null, ...extra,
})
const LEASE = (extra = {}) => ({
  ip: '203.0.113.225', hostname: 'h', server: 'iot-dhcp', status: 'bound', kind: 'static', class_id: null, comment: 'ipad.lan',
  seen: '2026-12-16 11:00:00', device: 'ccr', network: { vlan_id: 190, label: 'IOT', ssid: null }, ...extra,
})

describe('netName', () => {
  it('prefers the label, then the VLAN id (0 counts), then the fallback', () => {
    expect(netName({ vlan_id: 190, label: 'IOT' })).toBe('IOT')
    expect(netName({ vlan_id: 131, label: null })).toBe('VLAN 131')
    expect(netName({ vlan_id: 0, label: null })).toBe('VLAN 0')
    expect(netName({ vlan_id: null, label: null }, 'srv')).toBe('srv')
    expect(netName(null)).toBe('')
  })
})

describe('networkChip', () => {
  it('shows nothing for an old payload', () => {
    expect(networkChip({})).toBeNull()
  })
  it('a label is an info chip, a bare VLAN a secondary chip', () => {
    expect(networkChip({ network: { vlan_id: 190, label: 'IOT' } })).toEqual({ text: 'IOT', cls: 'badge bg-info' })
    expect(networkChip({ network: { vlan_id: 7, label: null } })).toEqual({ text: 'VLAN 7', cls: 'badge bg-secondary' })
  })
  it('an unresolved network says so in words', () => {
    const unknown = { text: 'network unknown', cls: 'small text-muted' }
    expect(networkChip({ network: null })).toEqual(unknown)
    expect(networkChip({ network: { vlan_id: null, label: null } })).toEqual(unknown)
  })
})

describe('deviceLine', () => {
  it('is empty without device_info', () => {
    expect(deviceLine({})).toBeNull()
  })
  it('names the vendor, hostname, same-name peers and the guess', () => {
    const info = { vendor: 'Apple, Inc.', randomized: false, hostname: 'iPad', others_with_hostname: ['A', 'B'], guess: 'Apple iPad' }
    expect(deviceLine({ device_info: info })).toEqual({
      chip: null, vendor: 'Apple, Inc.', note: '', rest: 'iPad · 2 other MACs with this name · likely: Apple iPad (guess)',
    })
  })
  it('counts one peer in the singular and tolerates a missing peer list', () => {
    expect(deviceLine({ device_info: { vendor: 'V', others_with_hostname: ['A'] } }).rest).toBe('1 other MAC with this name')
    expect(deviceLine({ device_info: { vendor: 'V' } }).rest).toBe('')
  })
  it('a private MAC gets a chip and no vendor', () => {
    expect(deviceLine({ device_info: { vendor: null, randomized: true } })).toEqual({
      chip: { text: 'Private MAC', cls: 'badge bg-warning text-dark' }, vendor: '', note: 'vendor hidden', rest: '',
    })
  })
  it('an unknown vendor says so', () => {
    expect(deviceLine({ device_info: { vendor: null, randomized: false } }).note).toBe('vendor unknown')
  })
})

describe('historyLine', () => {
  it('is empty for an old payload and says so when the source failed', () => {
    expect(historyLine({})).toBeNull()
    expect(historyLine({ history: null })).toEqual({ chip: null, text: 'history unavailable', muted: true, decision: null })
  })
  it('a MAC with no record is new', () => {
    expect(historyLine({ history: HIST({ seen_before: false }) })).toEqual({
      chip: { text: 'New', cls: 'badge bg-info' }, text: 'no record in the last year', muted: false, decision: null,
    })
  })
  it('shows the range, the last place and the session count', () => {
    const line = historyLine({ history: HIST({ last_network: { vlan_id: 190, label: 'IOT' } }) })
    expect(line.chip).toEqual({ text: 'Seen before', cls: 'badge bg-secondary' })
    expect(line.text).toBe('2025-12-01 – 2026-12-10 · on IOT · 14 sessions')
    expect(line.muted).toBe(false)
  })
  it('falls back to the access point, and shows one session in the singular', () => {
    expect(historyLine({ history: HIST({ sessions: 1 }) }).text).toBe('2025-12-01 – 2026-12-10 · on ap-1 · 1 session')
  })
  it('omits the place and the sessions when there is none', () => {
    expect(historyLine({ history: HIST({ last_ap: null, sessions: 0 }) }).text).toBe('2025-12-01 – 2026-12-10')
  })
  it('a lease-only sighting uses the lease time, then first seen, for the end of the range', () => {
    const lease = HIST({ last_seen: null, first_seen: '2026-12-01 12:00:00', last_ap: null, sessions: 0, past_lease: { seen: '2026-12-05 12:00:00' } })
    expect(historyLine({ history: lease }).text).toBe('2026-12-01 – 2026-12-05')
    expect(historyLine({ history: { ...lease, past_lease: null } }).text).toBe('2026-12-01')
  })
  it('a MAC only named in an old change shows no dates', () => {
    const named = HIST({ first_seen: null, last_seen: null, last_ap: null, sessions: 0 })
    expect(historyLine({ history: named }).text).toBe('')
    expect(historyLine({ history: { ...named, last_seen: '2026-12-10 21:30:00' } }).text).toBe('2026-12-10')
  })
  it('a MAC only named in a stored change shows that change, muted, instead of a bare badge', () => {
    const named = HIST({ first_seen: null, last_seen: null, last_ap: null, sessions: 0, decisions: [{ time: '2026-11-02T09:00:00+01:00', summary: 'delete master rule AA:BB:CC:00:00:01 private' }] })
    expect(historyLine({ history: named })).toMatchObject({ text: 'delete master rule AA:BB:CC:00:00:01 private 2026-11-02', muted: true, decision: null })
    expect(historyLine({ history: { ...named, last_seen: '2026-12-10 21:30:00' } })).toMatchObject({ text: '2026-12-10', muted: false })
    expect(historyLine({ history: { ...named, last_decision: { action: 'accept', time: '2026-11-03T10:00:00+01:00' } } })).toMatchObject({ text: '', muted: false })
  })
  it('the last decision is a word with a colour', () => {
    const accept = historyLine({ history: HIST({ last_decision: { action: 'accept', time: '2026-11-03T10:00:00+01:00' } }) })
    expect(accept.decision).toEqual({ text: 'allowed 2026-11-03', cls: 'text-success' })
    const reject = historyLine({ history: HIST({ last_decision: { action: 'reject', time: '2026-11-04T10:00:00+01:00' } }) })
    expect(reject.decision).toEqual({ text: 'rejected 2026-11-04', cls: 'text-danger' })
  })
})

describe('leaseLine', () => {
  it('is empty for an old payload, unknown when a read failed', () => {
    expect(leaseLine({})).toBeNull()
    expect(leaseLine({ lease_state: 'unknown' })).toEqual({ text: "Lease unknown (a router's lease read failed)", muted: true })
  })
  it('no lease and no past lease', () => {
    expect(leaseLine({ lease_state: 'none' })).toEqual({ text: 'No DHCP lease', muted: false })
    expect(leaseLine({ lease_state: 'none', history: null }).text).toBe('No DHCP lease')
    expect(leaseLine({ lease_state: 'none', history: { past_lease: null } }).text).toBe('No DHCP lease')
  })
  it('no lease now but a past one', () => {
    const past = { seen: '2026-12-01 12:00:00', ip: '198.51.100.140', server: 'private-dhcp', network: { vlan_id: 131, label: 'private' } }
    expect(leaseLine({ lease_state: 'none', history: { past_lease: past } }).text).toBe('No DHCP lease now; past lease 2026-12-01 198.51.100.140 · private')
    const bare = { seen: '2026-12-01 12:00:00', ip: null, server: null, network: null }
    expect(leaseLine({ lease_state: 'none', history: { past_lease: bare } }).text).toBe('No DHCP lease now; past lease 2026-12-01')
    expect(leaseLine({ lease_state: 'none', history: { past_lease: { ...bare, server: 'srv' } } }).text).toBe('No DHCP lease now; past lease 2026-12-01 · srv')
  })
  it('a live static lease with its network', () => {
    expect(leaseLine({ lease_state: 'found', lease: LEASE() }, NOW)).toEqual({ text: 'Lease (static): 203.0.113.225 "ipad.lan" · IOT', muted: false })
  })
  it('a lease without an address, kind, name or network says what it has', () => {
    const bare = LEASE({ ip: null, kind: 'unknown', comment: '', status: 'waiting', network: null, server: null })
    expect(leaseLine({ lease_state: 'found', lease: bare }, NOW).text).toBe('Lease (waiting): no IP yet')
    expect(leaseLine({ lease_state: 'found', lease: { ...bare, status: 'bound', ip: '10.0.0.9' } }, NOW).text).toBe('Lease: 10.0.0.9')
    expect(leaseLine({ lease_state: 'found', lease: { ...bare, status: null, server: 'srv', kind: 'dynamic' } }, NOW).text).toBe('Lease (dynamic): no IP yet · srv')
  })
  it('a lease unused for more than the stale limit, or never, says so', () => {
    const edge = new Date(NOW - STALE_DAYS * 86400000)
    const at = (d) => d.toISOString().slice(0, 10)
    const stamp = (d) => `${at(d)} ${d.toISOString().slice(11, 19)}`
    const justInside = new Date(NOW - STALE_DAYS * 86400000 + 1000)
    const local = (d) => new Date(d.getTime() - d.getTimezoneOffset() * 60000)
    expect(leaseLine({ lease_state: 'found', lease: LEASE({ seen: stamp(local(justInside)) }) }, NOW).text).not.toContain('used')
    const old = leaseLine({ lease_state: 'found', lease: LEASE({ seen: stamp(local(new Date(edge - 1000))) }) }, NOW).text
    expect(old).toMatch(/ · last used \d{4}-\d\d-\d\d$/)
    expect(leaseLine({ lease_state: 'found', lease: LEASE({ seen: null }) }, NOW).text).toMatch(/ · never used$/)
  })
  it('uses the current time by default', () => {
    expect(leaseLine({ lease_state: 'found', lease: LEASE({ seen: '2001-01-01 00:00:00' }) }).text).toContain('last used 2001-01-01')
  })
})

describe('deviceFacts', () => {
  const facts = (ins, mac = '3c:22:fb:12:34:56') => Object.fromEntries(deviceFacts(ins, mac).map((f) => [f.label, f.text]))
  it('a bare payload gives nothing', () => {
    expect(deviceFacts({}, null)).toEqual([])
    expect(deviceFacts({ lease_state: 'found', lease: null, network: null }, null)).toEqual([])
  })
  it('names the vendor with the OUI prefix of the MAC, and the rest of device_info', () => {
    const f = facts({ device_info: { vendor: 'Apple, Inc.', randomized: false, hostname: 'iPad', class_id: 'MSFT 5.0', others_with_hostname: ['A', 'B'], guess: 'Apple iPad' } })
    expect(f).toEqual({
      Vendor: 'Apple, Inc. (OUI 3C22FB)', Guess: 'likely: Apple iPad (guess)', Hostname: 'iPad', 'Class id': 'MSFT 5.0', 'Same name': 'A, B',
    })
  })
  it('an unknown vendor and a MAC-less call', () => {
    expect(facts({ device_info: { vendor: null, randomized: false } }).Vendor).toBe('unknown (OUI 3C22FB is not in the registry)')
    expect(facts({ device_info: { vendor: null, randomized: false } }, null).Vendor).toBe('unknown (OUI  is not in the registry)')
  })
  it('a private MAC gets the explanation, not a vendor', () => {
    const f = facts({ device_info: { vendor: null, randomized: true, others_with_hostname: [] } })
    expect(f.Vendor).toContain('Private (random) MAC')
    expect(f.Vendor).toContain('hides its real vendor')
  })
  it('the network of the rejecting interface in words', () => {
    const key = 'Network of the rejecting interface'
    expect(facts({ network: { vlan_id: 190, label: 'IOT', ssid: 'net-iot' } })[key]).toBe('IOT · VLAN 190 · SSID net-iot')
    expect(facts({ network: { vlan_id: 131, label: null, ssid: null } })[key]).toBe('VLAN 131')
    expect(facts({ network: { vlan_id: null, label: null, ssid: 'x' } })[key]).toBe('unknown · SSID x')
    expect(facts({ network: { vlan_id: null, label: 'IOT', ssid: null } })[key]).toBe('IOT')
  })
  it('the live lease in full', () => {
    expect(facts({ lease_state: 'found', lease: LEASE() }).Lease).toBe('203.0.113.225 · static · bound · "ipad.lan" · server iot-dhcp · IOT · seen 2026-12-16 11:00:00 · on ccr')
    const bare = LEASE({ ip: null, status: null, comment: '', server: null, network: null, seen: null, device: null })
    expect(facts({ lease_state: 'found', lease: bare }).Lease).toBe('no IP yet · static · never used')
    expect(facts({ lease_state: 'found', lease: { ...bare, kind: 'unknown' } }).Lease).toBe('no IP yet · never used')
  })
  it('no lease, or a failed lease read', () => {
    expect(facts({ lease_state: 'none', lease: null }).Lease).toBe('none now')
    expect(facts({ lease_state: 'unknown', lease: null }).Lease).toBe("unknown (a router's lease read failed)")
  })
  it('the past lease', () => {
    const past = { seen: '2026-12-01 12:00:00', ip: '198.51.100.140', hostname: 'saffron', server: 'private-dhcp', class_id: 'udhcp 1.24.1', network: { vlan_id: 131, label: 'private' } }
    expect(facts({ history: { past_lease: past } })['Past lease']).toBe('2026-12-01 12:00:00 · 198.51.100.140 · saffron · server private-dhcp · class udhcp 1.24.1 · private')
    expect(facts({ history: { past_lease: { seen: '2026-12-01 12:00:00', ip: null, hostname: null, server: null, class_id: null, network: null } } })['Past lease']).toBe('2026-12-01 12:00:00')
    expect(facts({ history: null })['Past lease']).toBeUndefined()
  })
})
