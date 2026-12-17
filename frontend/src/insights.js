// What the Candidates list and the details drawer say about a candidate's insights. Every helper tolerates a
// missing key (an old payload) and a null source (that source failed on the server); text only, never HTML.
export const STALE_DAYS = 7 // number: a lease unused for longer shows its last use
const DAY_MS = 86400000 // number: milliseconds in a day
const SPACE_RE = /[^0-9a-f]/gi

const day = (time) => String(time).slice(0, 10)
const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`
const join = (parts) => parts.filter(Boolean).join(' · ')

// The network's label, else its VLAN id, else the fallback.
export function netName(net, fallback = '') {
  if (net && net.label) return net.label
  if (net && net.vlan_id != null) return `VLAN ${net.vlan_id}`
  return fallback
}

// The chip next to the interface name; null for an old payload (nothing to add).
export function networkChip(c) {
  if (c.network === undefined) return null
  const name = netName(c.network)
  if (!name) return { text: 'network unknown', cls: 'small text-muted' }
  return { text: name, cls: `badge ${c.network.label ? 'bg-info' : 'bg-secondary'}` }
}

// Vendor line: a chip for a private MAC, the vendor, the hostname, same-name peers and the guess.
export function deviceLine(c) {
  const info = c.device_info
  if (!info) return null
  const peers = info.others_with_hostname || []
  const rest = join([
    info.hostname,
    peers.length && `${plural(peers.length, 'other MAC')} with this name`,
    info.guess && `likely: ${info.guess} (guess)`,
  ])
  return {
    chip: info.randomized ? { text: 'Private MAC', cls: 'badge bg-warning text-dark' } : null,
    vendor: info.vendor || '',
    note: info.randomized ? 'vendor hidden' : info.vendor ? '' : 'vendor unknown',
    rest,
  }
}

// History line: the range of sightings, where it was last, and the last decision of the user.
export function historyLine(c) {
  const h = c.history
  if (h === undefined) return null
  if (h === null) return { chip: null, text: 'history unavailable', muted: true, decision: null }
  if (!h.seen_before) {
    return { chip: { text: 'New', cls: 'badge bg-info' }, text: 'no record in the last year', muted: false, decision: null }
  }
  const last = h.last_seen || (h.past_lease && h.past_lease.seen) || h.first_seen
  const range = h.first_seen && last && day(h.first_seen) !== day(last) ? `${day(h.first_seen)} – ${day(last)}` : last && day(last)
  const where = netName(h.last_network, h.last_ap || '')
  const decision = h.last_decision && {
    text: `${h.last_decision.action === 'accept' ? 'allowed' : 'rejected'} ${day(h.last_decision.time)}`,
    cls: h.last_decision.action === 'accept' ? 'text-success' : 'text-danger',
  }
  const text = join([range, where && `on ${where}`, h.sessions > 0 && plural(h.sessions, 'session')])
  // Only a stored change names the MAC (e.g. a deleted rule): say which one, so the badge is not bare
  const change = (h.decisions || [])[0]
  const reason = !text && !decision && change
  return {
    chip: { text: 'Seen before', cls: 'badge bg-secondary' },
    text: reason ? `${change.summary} ${day(change.time)}` : text,
    muted: !!reason,
    decision: decision || null,
  }
}

function leaseHead(l) {
  const traits = [l.kind === 'unknown' ? '' : l.kind, l.status && l.status !== 'bound' ? l.status : ''].filter(Boolean)
  const name = l.comment ? ` "${l.comment}"` : ''
  return `Lease${traits.length ? ` (${traits.join(', ')})` : ''}: ${l.ip || 'no IP yet'}${name}`
}

// Lease line from the live lease, else the stored past one. `now` is a Date (a parameter, so tests need no clock).
export function leaseLine(c, now = new Date()) {
  const state = c.lease_state
  if (state === undefined) return null
  if (state === 'unknown') return { text: "Lease unknown (a router's lease read failed)", muted: true }
  if (state === 'none') {
    const p = c.history && c.history.past_lease
    if (!p) return { text: 'No DHCP lease', muted: false }
    return { text: join([`No DHCP lease now; past lease ${day(p.seen)} ${p.ip || ''}`.trim(), netName(p.network, p.server || '')]), muted: false }
  }
  const l = c.lease
  let used = ''
  if (!l.seen) used = 'never used'
  else if (now - new Date(l.seen.replace(' ', 'T')) > STALE_DAYS * DAY_MS) used = `last used ${day(l.seen)}`
  return { text: join([leaseHead(l), netName(l.network, l.server || ''), used]), muted: false }
}

// Rows of the drawer's "This device" section: [{label, text}].
export function deviceFacts(ins, mac) {
  const facts = []
  const add = (label, text) => text && facts.push({ label, text })
  const prefix = (mac || '').replace(SPACE_RE, '').slice(0, 6).toUpperCase()
  const info = ins.device_info
  if (info) {
    if (info.randomized) {
      add('Vendor', 'Private (random) MAC: the phone or laptop hides its real vendor; the same device may appear with another MAC later')
    } else {
      add('Vendor', info.vendor ? `${info.vendor} (OUI ${prefix})` : `unknown (OUI ${prefix} is not in the registry)`)
    }
    add('Guess', info.guess && `likely: ${info.guess} (guess)`)
    add('Hostname', info.hostname)
    add('Class id', info.class_id)
    const peers = info.others_with_hostname || []
    add('Same name', peers.join(', '))
  }
  const net = ins.network
  if (net) add('Network of the rejecting interface', join([netName(net, 'unknown'), net.vlan_id != null && net.label && `VLAN ${net.vlan_id}`, net.ssid && `SSID ${net.ssid}`]))
  const l = ins.lease
  if (l) {
    add('Lease', join([l.ip || 'no IP yet', l.kind !== 'unknown' && l.kind, l.status, l.comment && `"${l.comment}"`, l.server && `server ${l.server}`, l.network && netName(l.network), l.seen ? `seen ${l.seen}` : 'never used', l.device && `on ${l.device}`]))
  } else if (ins.lease_state === 'unknown') {
    add('Lease', "unknown (a router's lease read failed)")
  } else if (ins.lease_state === 'none') {
    add('Lease', 'none now')
  }
  const p = ins.history && ins.history.past_lease
  if (p) add('Past lease', join([p.seen, p.ip, p.hostname, p.server && `server ${p.server}`, p.class_id && `class ${p.class_id}`, p.network && netName(p.network)]))
  return facts
}
