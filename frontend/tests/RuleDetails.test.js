import { readFileSync } from 'node:fs'
import { describe, it, expect, vi, afterEach } from 'vitest'
import { mount, flushPromises, RouterLinkStub, enableAutoUnmount } from '@vue/test-utils'
import axios from 'axios'
import RuleDetails from '@/RuleDetails.vue'

const RULE = { id: 'm1', mac: '02:00:00:00:00:0A', interface: 'private', action: 'accept', comment: 'phone', disabled: false }
const POLL = { enabled: true, interval: 900, running: false, served: 1, time: '2026-10-15 12:00:00', next: '2026-10-15 12:15:00', devices: { ccr: 'ok', ax3: 'ok' } }
const SESSION = (n) => ({ device: 'ccr', ap: `ap${n}`, ssid: 'net-iot', started: `2026-10-${String(n % 9 + 2).padStart(2, '0')} 10:00:00`, ended: n === 0 ? null : '2026-10-02 11:00:00', last_seen: 'x', signal: -60 })
const FULL = {
  mac: RULE.mac,
  focus: 'm1',
  rules: [
    { rule: RULE, number: 3, status: { ccr: { state: 'in_sync' }, ax3: { state: 'differs', fields: ['comment'] } }, origin: { created_at: '2026-10-02 10:00:00', kind: 'manual', device: null, interface: null, rejected_at: null, sources: null, approx: false } },
    { rule: { ...RULE, id: 'm2', interface: 'guests', action: 'reject', comment: 'other' }, number: 4, status: { ccr: { state: 'missing' } }, origin: null },
  ],
  device_rules: [
    { device: 'ccr', id: '*1', number: 2, mac: RULE.mac, interface: 'private', action: 'accept', comment: 'phone', disabled: false, in_master: true },
    { device: 'ax3', id: '*9', number: 5, mac: RULE.mac, interface: 'guests', action: 'accept', comment: '', disabled: true, in_master: false },
  ],
  sighting: { first_seen: '2026-09-02 08:00:00', last_seen: '2026-10-15 11:45:00', device: 'ccr', ap: 'ap-room-1-2g', ssid: 'net-iot', signal: -58, ip: '192.0.2.15', hostname: 'host-a', lease_status: 'bound', lease_seen: '2026-10-15 11:00:00' },
  connected: [{ device: 'ccr', ap: 'ap-room-1-2g', ssid: 'net-iot', signal: -58, since: '2026-10-15 09:00:00' }],
  sessions: [SESSION(0), SESSION(1)],
  findings: [{ id: 'f1', type: 'missing_on_device', device: 'ax3', description: 'ax3: phone is not on the router' }],
  snapshots: [{ id: 's1', time: '2026-10-14T10:00:00+01:00', summary: 'add master rule x' }],
  candidate: { device: 'ccr', interface: 'wifi-2g.1', detail: 'forbidden', timestamp: '2026-10-15 11:00:00' },
  poll: POLL,
}
const EMPTY = { mac: '', focus: 'm9', rules: [], device_rules: [], sighting: null, connected: [], sessions: [], findings: [], snapshots: [], candidate: null, poll: { ...POLL, time: null } }

function serve(details = FULL, status = POLL) {
  axios.get.mockImplementation(url => Promise.resolve({ data: url === '/api/poll/status' ? status : details }))
}

async function mountDrawer(props = { ruleId: 'm1' }, details = FULL, status = POLL) {
  serve(details, status)
  const w = mount(RuleDetails, { props, global: { stubs: { RouterLink: RouterLinkStub } } })
  await flushPromises()
  return w
}

const text = (w, sel) => w.find(sel).text().replace(/\s+/g, ' ')

enableAutoUnmount(afterEach) // the drawer listens on window: a leftover instance would answer the next test's keys
afterEach(() => { vi.useRealTimers() })

describe('RuleDetails loading', () => {
  it('loads the rule endpoint for a rule id and the MAC endpoint for a MAC', async () => {
    await mountDrawer({ ruleId: 'm1' })
    expect(axios.get).toHaveBeenCalledWith('/api/master/rule/m1/details')
    await mountDrawer({ ruleId: 'a/b?c' })
    expect(axios.get).toHaveBeenCalledWith('/api/master/rule/a%2Fb%3Fc/details')
    axios.get.mockClear()
    await mountDrawer({ mac: '02:00:00:00:00:0A' })
    expect(axios.get).toHaveBeenCalledWith('/api/mac/02%3A00%3A00%3A00%3A00%3A0A/details')
  })

  it('shows loading, then the MAC as the title', async () => {
    serve()
    const w = mount(RuleDetails, { props: { ruleId: 'm1' }, global: { stubs: { RouterLink: RouterLinkStub } } })
    expect(w.find('.loading').exists()).toBe(true)
    expect(text(w, '.details-title')).toBe('Details')
    await flushPromises()
    expect(w.find('.loading').exists()).toBe(false)
    expect(text(w, '.details-title')).toBe(RULE.mac)
  })

  it('titles a rule without a MAC', async () => {
    const w = await mountDrawer({ ruleId: 'm9' }, EMPTY)
    expect(text(w, '.details-title')).toBe('Rule without a MAC')
  })

  it('shows a failed load and no sections', async () => {
    axios.get.mockImplementation(url => url === '/api/poll/status' ? Promise.resolve({ data: POLL }) : Promise.reject({ response: { data: { error: 'rule not found' } } }))
    const w = mount(RuleDetails, { props: { ruleId: 'x' }, global: { stubs: { RouterLink: RouterLinkStub } } })
    await flushPromises()
    expect(text(w, '.details-error')).toBe('rule not found')
    expect(w.find('.loading').exists()).toBe(false)
    expect(w.find('.sec-rules').exists()).toBe(false)
  })

  it('shows a failed status load as an error', async () => {
    axios.get.mockImplementation(url => url === '/api/poll/status' ? Promise.reject(new Error('down')) : Promise.resolve({ data: FULL }))
    const w = mount(RuleDetails, { props: { ruleId: 'm1' }, global: { stubs: { RouterLink: RouterLinkStub } } })
    await flushPromises()
    expect(text(w, '.details-error')).toBe('down')
    expect(text(w, '.poll-time')).toBe('')
    expect(w.find('.poll-now').exists()).toBe(false)
    expect(w.find('.poller-off').exists()).toBe(false)
  })

  it('reloads for another rule and ignores a slow answer for the old one', async () => {
    let resolveOld
    axios.get.mockImplementation(url => {
      if (url === '/api/poll/status') return Promise.resolve({ data: POLL })
      if (url.includes('/m1/')) return new Promise(resolve => { resolveOld = resolve })
      return Promise.resolve({ data: EMPTY })
    })
    const w = mount(RuleDetails, { props: { ruleId: 'm1' }, global: { stubs: { RouterLink: RouterLinkStub } } })
    await flushPromises()
    await w.setProps({ ruleId: 'm9' })
    await flushPromises()
    expect(text(w, '.details-title')).toBe('Rule without a MAC')
    resolveOld({ data: FULL })
    await flushPromises()
    expect(text(w, '.details-title')).toBe('Rule without a MAC')
  })

  it('clears the old content while another rule loads', async () => {
    const w = await mountDrawer({ ruleId: 'm1' })
    axios.get.mockImplementation(() => new Promise(() => {}))
    await w.setProps({ ruleId: 'm2' })
    expect(w.find('.sec-rules').exists()).toBe(false)
    expect(w.find('.loading').exists()).toBe(true)
  })

  it('ignores a slow failure for the old rule', async () => {
    let rejectOld
    axios.get.mockImplementation(url => {
      if (url === '/api/poll/status') return Promise.resolve({ data: POLL })
      if (url.includes('/m1/')) return new Promise((_, reject) => { rejectOld = reject })
      return Promise.resolve({ data: EMPTY })
    })
    const w = mount(RuleDetails, { props: { ruleId: 'm1' }, global: { stubs: { RouterLink: RouterLinkStub } } })
    await flushPromises()
    await w.setProps({ ruleId: 'm9' })
    await flushPromises()
    rejectOld(new Error('late'))
    await flushPromises()
    expect(w.find('.details-error').exists()).toBe(false)
  })
})

describe('RuleDetails sections', () => {
  it.each([
    [false, 'bg-warning', 'same router rule as #3 phone (02:00:00:00:00:0A, private, accept); link them on the Networks page'],
    [true, 'bg-danger', 'disagrees with #3 phone (02:00:00:00:00:0A, private, accept), the same router rule: the router has it enabled; enable or disable one of them so that they agree, then link them on the Networks page'],
  ])('names the rule a twin shares its router rule with (disagrees: %s)', async (disagrees, colour, words) => {
    const twin = { state: 'twin', of: 'm1', disagrees, router_disabled: false, other: { number: 3, rule: RULE } }
    const rules = [{ ...FULL.rules[1], status: { ccr: twin, ax3: { state: 'no_network' } } }]
    const w = await mountDrawer({ ruleId: 'm2' }, { ...FULL, rules })
    const badges = w.findAll('.master-rule .badge')
    expect(badges.map(b => b.text())).toEqual([`ccr: ${words}`, 'ax3: network not on this router'])
    expect(badges[0].classes()).toContain(colour)
  })

  it('shows each master rule with its number, per-device status and origin', async () => {
    const w = await mountDrawer()
    const rules = w.findAll('.master-rule')
    expect(rules).toHaveLength(2)
    expect(rules[0].text().replace(/\s+/g, ' ')).toContain('#3 phone (02:00:00:00:00:0A, private, accept)')
    expect(rules[0].findAll('.badge').map(b => [b.text().replace(/\s+/g, ' '), b.classes().filter(c => c.startsWith('bg-'))[0]])).toEqual([
      ['ccr: in_sync', 'bg-success'], ['ax3: differs (comment)', 'bg-warning'],
    ])
    expect(rules[0].find('.rule-origin').text()).toBe('Added 2026-10-02 10:00:00, added by hand.')
    expect(rules[1].find('.rule-origin').exists()).toBe(false)
    expect(rules[0].classes()).toContain('focused-rule')
    expect(rules[1].classes()).not.toContain('focused-rule')
  })

  it('lists the last use per router with the first observation, only where the state has the fields', async () => {
    const used = (last_used) => ({ state: 'in_sync', last_used, last_used_kind: last_used && 'rejected', last_used_since: '2026-10-18 09:00:00' })
    const d = { ...FULL, rules: [{ ...FULL.rules[0], status: { ccr: used('2026-10-18 10:31:45'), ax3: used(null) } }, FULL.rules[1]] }
    const w = await mountDrawer({ ruleId: 'm1' }, d)
    const rules = w.findAll('.master-rule')
    expect(rules[0].findAll('.last-used li').map(l => l.text())).toEqual([
      'ccr: Last used 2026-10-18 10:31:45', 'ax3: Not seen in the router log since 2026-10-18 09:00:00',
    ])
    expect(rules[1].find('.last-used').exists()).toBe(false)
    expect(w.find('.sec-rules .last-used-note').text()).toContain('so older use may not show')
  })

  it('shows the connections open now with the poll time', async () => {
    const w = await mountDrawer()
    expect(text(w, '.connected')).toBe('ccr / ap-room-1-2g (net-iot), signal -58 dBm, since 2026-10-15 09:00:00')
    expect(text(w, '.sec-now')).toContain('as of the poll at 2026-10-15 12:00:00')
  })

  it('leaves out an unknown ssid and signal, and the poll time when there is none', async () => {
    const d = { ...FULL, connected: [{ device: 'ax3', ap: 'w1', ssid: '', signal: null, since: 'S' }], poll: { ...POLL, time: null } }
    const w = await mountDrawer({ ruleId: 'm1' }, d)
    expect(text(w, '.connected')).toBe('ax3 / w1, since S')
    expect(text(w, '.sec-now')).not.toContain('as of')
  })

  it('shows the last sighting, the lease and the first seen as approximate', async () => {
    const w = await mountDrawer()
    expect(text(w, '.last-seen')).toBe('2026-10-15 11:45:00 on ccr / ap-room-1-2g (net-iot), signal -58 dBm')
    expect(text(w, '.lease')).toBe('192.0.2.15 host-a (bound), lease seen 2026-10-15 11:00:00')
    expect(text(w, '.first-seen')).toBe('First seen by Patyk 2026-09-02 08:00:00 (approximate).')
  })

  it('shows a lease-only MAC as not seen on wifi, and an ip without the optional lease parts', async () => {
    const sighting = { first_seen: 'F', last_seen: null, device: null, ap: null, ssid: null, signal: null, ip: '192.0.2.9', hostname: null, lease_status: null, lease_seen: null }
    const w = await mountDrawer({ ruleId: 'm1' }, { ...FULL, sighting })
    expect(text(w, '.last-seen')).toBe('Not seen on wifi.')
    expect(text(w, '.lease')).toBe('192.0.2.9')
  })

  it('shows a hostname that has no ip', async () => {
    const sighting = { ...FULL.sighting, ip: null, lease_status: null, lease_seen: null }
    const w = await mountDrawer({ ruleId: 'm1' }, { ...FULL, sighting })
    expect(text(w, '.lease')).toBe('host-a')
  })

  it('leaves out the lease line without ip and hostname and the ssid and signal of a sighting without them', async () => {
    const sighting = { first_seen: 'F', last_seen: 'L', device: 'ax3', ap: 'w1', ssid: '', signal: null, ip: null, hostname: null, lease_status: null, lease_seen: null }
    const w = await mountDrawer({ ruleId: 'm1' }, { ...FULL, sighting })
    expect(text(w, '.last-seen')).toBe('L on ax3 / w1')
    expect(w.find('.lease').exists()).toBe(false)
  })

  it('lists the first ten sessions and expands to all of them', async () => {
    const sessions = Array.from({ length: 12 }, (_, i) => ({ ...SESSION(i), started: `2026-10-${String(21 - i).padStart(2, '0')} 10:00:00`, ap: `ap${i}` }))
    const w = await mountDrawer({ ruleId: 'm1' }, { ...FULL, sessions })
    expect(w.findAll('.session')).toHaveLength(10)
    expect(w.find('.session').text()).toBe('2026-10-21 10:00:00 – now ccr / ap0 (net-iot)')
    expect(w.findAll('.session')[1].text()).toContain('– 2026-10-02 11:00:00')
    expect(text(w, '.toggle-sessions')).toBe('Show all 12')
    await w.find('.toggle-sessions').trigger('click')
    expect(w.findAll('.session')).toHaveLength(12)
    expect(text(w, '.toggle-sessions')).toBe('Show fewer')
    await w.find('.toggle-sessions').trigger('click')
    expect(w.findAll('.session')).toHaveLength(10)
  })

  it('has no show-all button for ten sessions or fewer, and leaves out an empty ssid', async () => {
    const sessions = Array.from({ length: 10 }, (_, i) => ({ ...SESSION(i + 1), ssid: '', ap: `ap${i}` }))
    const w = await mountDrawer({ ruleId: 'm1' }, { ...FULL, sessions })
    expect(w.findAll('.session')).toHaveLength(10)
    expect(w.find('.toggle-sessions').exists()).toBe(false)
    expect(w.find('.session').text()).toBe('2026-10-03 10:00:00 – 2026-10-02 11:00:00 ccr / ap0')
  })

  it('collapses the history again when another rule is shown', async () => {
    const sessions = Array.from({ length: 12 }, (_, i) => ({ ...SESSION(i + 1), ap: `ap${i}` }))
    const w = await mountDrawer({ ruleId: 'm1' }, { ...FULL, sessions })
    await w.find('.toggle-sessions').trigger('click')
    expect(w.findAll('.session')).toHaveLength(12)
    await w.setProps({ ruleId: 'm2' })
    await flushPromises()
    expect(w.findAll('.session')).toHaveLength(10)
  })

  it('lists the router rules with whether they are in the master list', async () => {
    const w = await mountDrawer()
    expect(w.findAll('.device-rule').map(li => li.text().replace(/\s+/g, ' '))).toEqual([
      'ccr #2: phone (02:00:00:00:00:0A, private, accept) in master',
      'ax3 #5: 02:00:00:00:00:0A, guests, accept, disabled not in master',
    ])
    expect(w.findAll('.device-rule .badge').map(b => b.classes().filter(c => c.startsWith('bg-'))[0])).toEqual(['bg-success', 'bg-warning'])
  })

  it('shows the problems, the changes that named the MAC and the candidate', async () => {
    const w = await mountDrawer()
    expect(w.find('.finding').text()).toBe('ax3: phone is not on the router')
    const snap = w.find('.snapshot')
    expect(snap.text()).toBe(`${new Date('2026-10-14T10:00:00+01:00').toLocaleString()} add master rule x`)
    expect(snap.findComponent(RouterLinkStub).props('to')).toBe('/history')
    expect(text(w, '.candidate')).toBe('ccr on wifi-2g.1 at 2026-10-15 11:00:00: forbidden')
  })

  it('hides every section that has nothing to show', async () => {
    const w = await mountDrawer({ ruleId: 'm9' }, EMPTY)
    for (const sec of ['rules', 'now', 'last', 'sessions', 'device-rules', 'findings', 'snapshots', 'candidate']) {
      expect(w.find(`.sec-${sec}`).exists(), sec).toBe(false)
    }
    expect(w.find('.poll-footer').exists()).toBe(true)
  })
})

describe('RuleDetails this device', () => {
  const INSIGHTS = {
    network: { vlan_id: 190, label: 'IOT', ssid: 'net-iot' },
    lease_state: 'found',
    lease: { ip: '203.0.113.225', kind: 'static', status: 'bound', comment: 'ipad.lan', server: 'iot-dhcp', network: { vlan_id: 190, label: 'IOT' }, seen: '2026-10-17 11:00:00', device: 'ccr' },
    history: null,
    device_info: { vendor: 'Apple, Inc.', randomized: false, hostname: 'ipad', class_id: null, others_with_hostname: ['AA:BB:CC:00:00:01'], guess: 'Apple iPad' },
  }

  it('is the first section, with the vendor and the OUI of the MAC, the lease and the network', async () => {
    const w = await mountDrawer({ mac: '02:00:00:00:00:0A' }, { ...FULL, insights: INSIGHTS })
    const sections = w.findAll('section')
    expect(sections[0].classes()).toContain('sec-device')
    expect(sections[0].find('h5').text()).toBe('This device')
    const facts = w.findAll('.device-fact').map((f) => f.text().replace(/\s+/g, ' '))
    expect(facts).toContain('Vendor: Apple, Inc. (OUI 020000)')
    expect(facts).toContain('Same name: AA:BB:CC:00:00:01')
    expect(facts).toContain('Network of the rejecting interface: IOT · VLAN 190 · SSID net-iot')
    expect(facts.find((f) => f.startsWith('Lease:'))).toContain('203.0.113.225 · static · bound')
  })

  it('explains a private MAC', async () => {
    const insights = { ...INSIGHTS, device_info: { ...INSIGHTS.device_info, vendor: null, randomized: true } }
    const w = await mountDrawer({ mac: '02:00:00:00:00:0A' }, { ...FULL, insights })
    expect(text(w, '.sec-device')).toContain('Private (random) MAC')
  })

  it('is hidden without insights and when the insights say nothing', async () => {
    expect((await mountDrawer({ ruleId: 'm1' }, FULL)).find('.sec-device').exists()).toBe(false)
    const w = await mountDrawer({ mac: 'x' }, { ...FULL, insights: { network: null, lease: null, lease_state: 'found', history: null, device_info: null } })
    expect(w.find('.sec-device').exists()).toBe(false)
  })
})

describe('RuleDetails closing', () => {
  it('closes from the button, the backdrop and Escape, but not from a click inside or another key', async () => {
    const w = await mountDrawer()
    await w.find('.close-details').trigger('click')
    const closes = w.emitted('close')
    expect(closes).toHaveLength(1)
    await w.find('.details-overlay').trigger('click')
    expect(closes).toHaveLength(2)
    await w.find('.details-drawer').trigger('click')
    expect(closes).toHaveLength(2)
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab' }))
    expect(closes).toHaveLength(2)
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(closes).toHaveLength(3)
    const removed = vi.spyOn(window, 'removeEventListener')
    w.unmount()
    expect(removed).toHaveBeenCalledWith('keydown', expect.any(Function))
    removed.mockRestore()
  })

  it('is full screen on a phone and a right-hand panel on a PC, scrolling inside', () => {
    const css = readFileSync('src/RuleDetails.vue', 'utf8').split('<style>')[1]
    const rule = (selector) => css.split('}').find(block => block.trim().startsWith(selector))
    expect(rule('.details-overlay')).toMatch(/position: fixed;\s*inset: 0;/)
    expect(rule('.details-drawer {')).toMatch(/position: fixed;[^}]*right: 0;[^}]*bottom: 0;[^}]*width: min\(100vw, 28rem\);[^}]*overflow-y: auto;/s)
    expect(rule('.details-drawer .close-details')).toMatch(/min-width: 3rem;\s*min-height: 3rem;/)
  })

  it('stops scrolling from passing to the page behind', () => {
    const css = readFileSync('src/RuleDetails.vue', 'utf8').split('<style>')[1]
    expect(css.split('}').find(block => block.trim().startsWith('.details-drawer {'))).toMatch(/overscroll-behavior: contain;/)
  })

  it('moves focus into the drawer and back to the opener when it closes', async () => {
    const opener = document.createElement('button')
    document.body.appendChild(opener)
    opener.focus()
    serve()
    const w = mount(RuleDetails, { props: { ruleId: 'm1' }, attachTo: document.body, global: { stubs: { RouterLink: RouterLinkStub } } })
    await flushPromises()
    expect(document.activeElement).toBe(w.find('.details-drawer').element)
    w.unmount()
    expect(document.activeElement).toBe(opener)
    opener.remove()
  })

  it('keeps Tab inside the drawer, and takes the focus back when a re-render dropped it to the body', async () => {
    serve()
    const w = mount(RuleDetails, { props: { ruleId: 'm1' }, attachTo: document.body, global: { stubs: { RouterLink: RouterLinkStub } } })
    await flushPromises()
    const close = w.find('.close-details').element
    document.activeElement.blur()
    const tab = () => {
      const event = new KeyboardEvent('keydown', { key: 'Tab', cancelable: true })
      window.dispatchEvent(event)
      return event
    }
    expect(tab().defaultPrevented).toBe(true)
    expect(w.find('.details-drawer').element.contains(document.activeElement)).toBe(true)
    w.find('.details-drawer').element.appendChild(document.createElement('button'))
    close.focus()
    expect(tab().defaultPrevented).toBe(false)
    w.unmount()
  })

  it('focuses the drawer after the data arrived if the focus was lost meanwhile, but not if it is inside, and not after unmount', async () => {
    serve()
    const w = mount(RuleDetails, { props: { ruleId: 'm1' }, attachTo: document.body, global: { stubs: { RouterLink: RouterLinkStub } } })
    document.activeElement.blur()
    await flushPromises()
    expect(document.activeElement).toBe(w.find('.details-drawer').element)
    w.find('.close-details').element.focus()
    await w.vm.load()
    await flushPromises()
    expect(document.activeElement).toBe(w.find('.close-details').element)
    const pending = w.vm.load()
    w.unmount()
    await pending
    await flushPromises()
  })

  it('is a labelled dialog that fits a phone', async () => {
    const w = await mountDrawer()
    const drawer = w.find('.details-drawer')
    expect(drawer.attributes('role')).toBe('dialog')
    expect(drawer.attributes('aria-labelledby')).toBe('details-title')
    expect(w.find('.close-details').attributes('aria-label')).toBe('Close')
    expect(w.find('.close-details').classes()).toContain('btn-lg')
  })
})

describe('RuleDetails poll footer', () => {
  it('shows the last and next poll and the devices that did not answer', async () => {
    const w = await mountDrawer({ ruleId: 'm1' }, FULL, { ...POLL, devices: { ccr: 'ok', ax3: 'router error' } })
    expect(text(w, '.poll-time')).toBe('Last poll 2026-10-15 12:00:00. Next poll 2026-10-15 12:15:00.')
    expect(w.findAll('.poll-error').map(p => p.text())).toEqual(['ax3: router error'])
  })

  it('says when no poll has finished and no next poll is planned', async () => {
    const w = await mountDrawer({ ruleId: 'm1' }, FULL, { ...POLL, time: null, next: null, devices: {} })
    expect(text(w, '.poll-time')).toBe('No poll has finished yet.')
    expect(w.find('.poll-error').exists()).toBe(false)
  })

  it('says polling is off instead of offering the button', async () => {
    const w = await mountDrawer({ ruleId: 'm1' }, FULL, { ...POLL, enabled: false })
    expect(w.find('.poll-now').exists()).toBe(false)
    expect(text(w, '.poller-off')).toBe('Polling is off.')
  })

  describe('Poll now', () => {
    async function start(statuses, initial = POLL) {
      vi.useFakeTimers()
      const w = await mountDrawer({ ruleId: 'm1' }, FULL, initial)
      axios.post.mockResolvedValueOnce({ data: { success: true, queued: true, ticket: 2 } })
      let n = 0
      axios.get.mockImplementation(url => {
        if (url === '/api/poll/status') return Promise.resolve({ data: statuses[Math.min(n++, statuses.length - 1)] })
        return Promise.resolve({ data: FULL })
      })
      await w.find('.poll-now').trigger('click')
      await flushPromises()
      return w
    }

    const SERVED = { ...POLL, served: 2, time: '2026-10-15 12:20:00' }

    it('queues the poll, waits until the ticket is served, then reloads the details once', async () => {
      const w = await start([POLL, SERVED])
      expect(axios.post).toHaveBeenCalledWith('/api/poll')
      expect(w.find('.poll-now').attributes('disabled')).toBeDefined()
      expect(w.find('.poll-now').text()).toBe('Polling…')
      axios.get.mockClear()
      await vi.advanceTimersByTimeAsync(1000)
      expect(axios.get.mock.calls.map(c => c[0])).toEqual(['/api/poll/status'])
      expect(w.find('.poll-now').attributes('disabled')).toBeDefined()
      await vi.advanceTimersByTimeAsync(1000)
      expect(axios.get.mock.calls.map(c => c[0])).toEqual(['/api/poll/status', '/api/poll/status', '/api/master/rule/m1/details'])
      expect(w.find('.poll-now').attributes('disabled')).toBeUndefined()
      expect(text(w, '.poll-time')).toContain('Last poll 2026-10-15 12:20:00.')
      axios.get.mockClear()
      await vi.advanceTimersByTimeAsync(5000)
      expect(axios.get).not.toHaveBeenCalled()
    })

    it('does not take a poll that finished for an earlier request as the answer, even if the time changed', async () => {
      const other = { ...POLL, served: 1, time: '2026-10-15 12:10:00' }
      const w = await start([other, other, SERVED])
      axios.get.mockClear()
      await vi.advanceTimersByTimeAsync(2000)
      expect(w.find('.poll-now').attributes('disabled')).toBeDefined()
      expect(axios.get.mock.calls.map(c => c[0])).not.toContain('/api/master/rule/m1/details')
      await vi.advanceTimersByTimeAsync(1000)
      expect(w.find('.poll-now').attributes('disabled')).toBeUndefined()
    })

    it('never has two status checks in flight', async () => {
      const w = await start([POLL])
      let open = 0
      let most = 0
      axios.get.mockImplementation(() => {
        open += 1
        most = Math.max(most, open)
        return new Promise(resolve => setTimeout(() => { open -= 1; resolve({ data: POLL }) }, 3500))
      })
      await vi.advanceTimersByTimeAsync(20000)
      expect(most).toBe(1)
      w.unmount()
    })

    it('keeps the old details on screen while the new ones load', async () => {
      const w = await start([SERVED])
      await vi.advanceTimersByTimeAsync(1000)
      expect(w.find('.sec-rules').exists()).toBe(true)
    })

    it('gives up after a minute with a message', async () => {
      const w = await start([POLL])
      axios.get.mockClear()
      await vi.advanceTimersByTimeAsync(59 * 1000)
      expect(axios.get).toHaveBeenCalledTimes(59)
      expect(w.find('.poll-message').exists()).toBe(false)
      expect(w.find('.poll-now').attributes('disabled')).toBeDefined()
      await vi.advanceTimersByTimeAsync(1000)
      expect(axios.get).toHaveBeenCalledTimes(60)
      expect(text(w, '.poll-message')).toBe('The poll is taking long; reload the details later.')
      expect(w.find('.poll-now').attributes('disabled')).toBeUndefined()
      await vi.advanceTimersByTimeAsync(5000)
      expect(axios.get).toHaveBeenCalledTimes(60)
    })

    it('shows the error when the request fails and allows another try', async () => {
      vi.useFakeTimers()
      const w = await mountDrawer()
      axios.post.mockRejectedValueOnce({ response: { data: { error: 'poller is off' } } })
      await w.find('.poll-now').trigger('click')
      await flushPromises()
      expect(text(w, '.poll-message')).toBe('poller is off')
      expect(w.find('.poll-now').attributes('disabled')).toBeUndefined()
    })

    it('stops watching the poll when closed, also while a check is in flight', async () => {
      const w = await start([POLL])
      axios.get.mockClear()
      w.unmount()
      await vi.advanceTimersByTimeAsync(5000)
      expect(axios.get).not.toHaveBeenCalled()
      const w2 = await start([POLL])
      let answer
      axios.get.mockClear()
      axios.get.mockImplementation(() => new Promise(resolve => { answer = resolve }))
      await vi.advanceTimersByTimeAsync(1000)
      w2.unmount()
      answer({ data: POLL })
      await vi.advanceTimersByTimeAsync(5000)
      expect(axios.get).toHaveBeenCalledTimes(1)
    })

    it('does not ask for the status when closed while the poll request is in flight', async () => {
      vi.useFakeTimers()
      const w = await mountDrawer()
      let answer
      axios.post.mockReturnValueOnce(new Promise(resolve => { answer = resolve }))
      await w.find('.poll-now').trigger('click')
      axios.get.mockClear()
      w.unmount()
      answer({ data: { ticket: 2 } })
      await vi.advanceTimersByTimeAsync(5000)
      expect(axios.get).not.toHaveBeenCalled()
    })

    it('ends the wait with the message when the status was never loaded', async () => {
      vi.useFakeTimers()
      const w = await mountDrawer()
      axios.get.mockRejectedValue(new Error('down'))
      w.vm.status = null
      w.vm.waiting = true
      w.vm.waitForPoll(2)
      await vi.advanceTimersByTimeAsync(60 * 1000)
      expect(w.vm.waiting).toBe(false)
      expect(w.vm.pollMessage).toBe('The poll is taking long; reload the details later.')
    })

    it('clears an old message when asking again', async () => {
      vi.useFakeTimers()
      const w = await mountDrawer()
      axios.post.mockRejectedValueOnce(new Error('first'))
      await w.find('.poll-now').trigger('click')
      await flushPromises()
      expect(text(w, '.poll-message')).toBe('first')
      axios.post.mockReturnValueOnce(new Promise(() => {}))
      await w.find('.poll-now').trigger('click')
      expect(w.find('.poll-message').exists()).toBe(false)
    })
  })
})
