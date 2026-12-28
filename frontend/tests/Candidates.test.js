import { describe, it, expect } from 'vitest'
import { mount, flushPromises, RouterLinkStub } from '@vue/test-utils'
import axios from 'axios'
import io from 'socket.io-client'
import Candidates from '@/Candidates.vue'
import RuleDetails from '@/RuleDetails.vue'
import { names, routers } from '@/networks'

const CAND = (mac, extra = {}) => ({
  mac, interface: 'w1', detail: 'd', timestamp: 't', comment: '', ...extra,
})

async function mountPage(data = [CAND('A'), CAND('B')], master = { initialised: true }) {
  axios.get.mockResolvedValueOnce({ data })
  axios.get.mockResolvedValueOnce({ data: master })
  const w = mount(Candidates, { global: { stubs: { RouterLink: RouterLinkStub, RuleDetails: true } } })
  await flushPromises()
  return w
}

const NET = (vlan_id, label, ssid = null) => ({ vlan_id, label, ssid })
const RICH = CAND('3C:22:FB:12:34:56', {
  interface: '2.4GHz-hub-Sauna-1-2',
  network: NET(190, 'IOT', 'net-iot'),
  lease_state: 'found',
  lease: { ip: '203.0.113.225', hostname: 'ipad', server: 'iot-dhcp', status: 'bound', kind: 'static', class_id: null, comment: 'ipad.lan', seen: '2026-12-16 11:00:00', device: 'ccr', network: NET(190, 'IOT') },
  history: { seen_before: true, first_seen: '2025-12-01 08:00:00', last_seen: '2026-12-10 21:30:00', last_ap: 'ap', last_network: NET(190, 'IOT'), sessions: 14, past_lease: null, last_decision: { action: 'reject', time: '2026-11-03T10:00:00+01:00' } },
  device_info: { vendor: 'Apple, Inc.', randomized: false, hostname: 'ipad', others_with_hostname: [], guess: 'Apple iPad' },
})
const PRIVATE = CAND('DA:A1:19:00:00:01', {
  network: null,
  lease_state: 'none',
  lease: null,
  history: { seen_before: false },
  device_info: { vendor: null, randomized: true, hostname: null, others_with_hostname: [], guess: 'phone, tablet or laptop using a private MAC' },
})
const cell = (w, row, label) => w.findAll('tbody tr')[row].find(`td[data-label="${label}"]`)
const norm = (t) => t.text().replace(/\s+/g, ' ')

const socketOf = () => io.mock.results.at(-1).value
const httpError = (data) => ({ response: { data }, message: 'Request failed' })

describe('Candidates', () => {
  it('lists candidates from the api', async () => {
    const w = await mountPage()
    expect(w.findAll('tbody tr')).toHaveLength(2)
    expect(w.findAll('td button.clickable').map((c) => c.text())).toEqual(['A', 'B'])
  })

  it('survives a failed initial load', async () => {
    axios.get.mockRejectedValueOnce(new Error('down'))
    axios.get.mockRejectedValueOnce(new Error('down'))
    const w = mount(Candidates, { global: { stubs: { RouterLink: RouterLinkStub, RuleDetails: true } } })
    await flushPromises()
    expect(w.findAll('tbody tr')).toHaveLength(0)
    expect(w.find('.import-hint').exists()).toBe(false)
    expect(console.error).toHaveBeenCalledTimes(2)
  })

  it('hints at the import only while the master list is not initialised', async () => {
    const w = await mountPage([CAND('A')], { initialised: false })
    expect(w.find('.import-hint').text()).toContain('change the routers directly')
    expect(w.find('.import-hint').findComponent(RouterLinkStub).props('to')).toBe('/acl/import')
    socketOf().handlers.master_update({ initialised: true })
    await flushPromises()
    expect(w.find('.import-hint').exists()).toBe(false)
  })

  it('shows no hint when the master list is initialised', async () => {
    const w = await mountPage()
    expect(w.find('.import-hint').exists()).toBe(false)
  })

  it('keeps typed comments across socket updates and blanks new MACs', async () => {
    const MA = 'aa:aa:aa:aa:aa:01'
    const MB = 'bb:bb:bb:bb:bb:02'
    const MC = 'cc:cc:cc:cc:cc:03'
    const w = await mountPage([CAND(MA), CAND(MB)])
    await w.findAll('input')[1].setValue('kitchen')
    const socket = socketOf()
    socket.handlers.connect()
    socket.handlers.candidates_update([CAND(MB), CAND(MC)])
    await flushPromises()
    const rows = w.findAll('tbody tr')
    expect(rows).toHaveLength(2)
    expect(rows[0].text()).toContain(MB)
    expect(rows[1].text()).toContain(MC)
    expect(rows[0].text()).not.toContain(MA)
    const inputs = w.findAll('input')
    expect(inputs[0].element.value).toBe('kitchen')
    expect(inputs[1].element.value).toBe('')
  })

  it('refresh disables the button while running and shows results', async () => {
    const w = await mountPage()
    let resolve
    axios.get.mockReturnValueOnce(new Promise(r => { resolve = r }))
    await w.find('h1 + button').trigger('click')
    expect(w.find('h1 + button').attributes('disabled')).toBeDefined()
    resolve({ data: [CAND('Z')] })
    await flushPromises()
    expect(w.find('h1 + button').attributes('disabled')).toBeUndefined()
    expect(w.findAll('tbody tr')).toHaveLength(1)
  })

  it('refresh failure shows the error text', async () => {
    const w = await mountPage()
    axios.get.mockRejectedValueOnce(new Error('boom'))
    await w.find('h1 + button').trigger('click')
    await flushPromises()
    expect(w.find('.alert-danger').text()).toBe('boom')
  })

  it('opens the details drawer for the clicked MAC, another MAC, and closes it', async () => {
    const w = await mountPage()
    const cells = () => w.findAll('td button.clickable')
    expect(w.findComponent(RuleDetails).exists()).toBe(false)
    await cells()[0].trigger('click')
    expect(w.findComponent(RuleDetails).props('mac')).toBe('A')
    expect(w.findComponent(RuleDetails).props('ruleId')).toBeNull()
    await cells()[1].trigger('click')
    expect(w.findComponent(RuleDetails).props('mac')).toBe('B')
    w.findComponent(RuleDetails).vm.$emit('close')
    await flushPromises()
    expect(w.findComponent(RuleDetails).exists()).toBe(false)
    expect(w.findAll('.detail-row')).toHaveLength(0)
  })

  it('disables Allow and Reject until a comment is typed', async () => {
    const w = await mountPage([CAND('A')])
    const [reject, allow] = w.findAll('td button:not(.clickable)')
    expect(reject.attributes('disabled')).toBeDefined()
    expect(allow.attributes('disabled')).toBeDefined()
    await w.find('input').setValue('x')
    expect(reject.attributes('disabled')).toBeUndefined()
    expect(allow.attributes('disabled')).toBeUndefined()
  })

  it.each([['reject', 0], ['allow', 1]])('%s posts mac and comment', async (action, idx) => {
    const w = await mountPage([CAND('A')])
    await w.find('input').setValue('x')
    axios.post.mockResolvedValueOnce({ data: { success: true } })
    await w.findAll('td button:not(.clickable)')[idx].trigger('click')
    await flushPromises()
    expect(axios.post).toHaveBeenCalledWith(`/api/candidate/${action}`, { mac: 'A', comment: 'x' })
    expect(w.find('.alert-danger').exists()).toBe(false)
    expect(w.findAll('td button:not(.clickable)')[idx].attributes('disabled')).toBeUndefined()
  })

  it.each([['reject', 0], ['allow', 1]])('%s failure shows the labelled error', async (action, idx) => {
    const w = await mountPage([CAND('A')])
    await w.find('input').setValue('x')
    axios.post.mockRejectedValueOnce(httpError({
      error: 'conflict',
      results: [
        { device: 'r1', result: 'conflict' },
        { device: 'r2', result: 'skipped' },
      ],
    }))
    await w.findAll('td button:not(.clickable)')[idx].trigger('click')
    await flushPromises()
    expect(w.find('.alert-danger').text()).toBe(
      'conflict (r1: conflicting rule exists; r2: not changed)',
    )
  })

  describe('errorText', () => {
    let vm
    const text = async (e) => {
      const w = await mountPage([])
      vm = w.vm
      return vm.errorText(e)
    }

    it('uses the message without a response', async () => {
      expect(await text({ message: 'offline' })).toBe('offline')
    })

    it('uses only data.error without results', async () => {
      expect(await text(httpError({ error: 'bad' }))).toBe('bad')
    })

    it('names the network where data.error has its token', async () => {
      names['@1'] = 'Guests'
      expect(await text(httpError({ error: '|@1|reject' }))).toBe('|Guests|reject')
      delete names['@1']
    })

    it.each([['401', 'Unauthorized Access'], ['500', '<!doctype html><title>500 Internal Server Error</title>']])('uses the message for a %s body without an error key', async (_status, body) => {
      expect(await text(httpError(body))).toBe('Request failed')
    })

    it('uses only data.error for empty results', async () => {
      expect(await text(httpError({ error: 'bad', results: [] }))).toBe('bad')
    })

    it('prefers a device error over the result label', async () => {
      expect(await text(httpError({
        error: 'router error',
        results: [{ device: 'r1', error: 'router error', result: 'add' }],
      }))).toBe('router error (r1: router error)')
    })

    it('marks a result that did not verify', async () => {
      expect(await text(httpError({
        error: 'router error',
        results: [
          { device: 'r1', result: 'add', verified: true },
          { device: 'r2', result: 'add', verified: false },
        ],
      }))).toBe('router error (r1: rule added; r2: rule added (not verified))')
    })

    it('labels known results and falls back to the raw string', async () => {
      expect(await text(httpError({
        error: 'e',
        results: [
          { device: 'a', result: 'move_enable' },
          { device: 'b', result: 'weird' },
        ],
      }))).toBe('e (a: existing rule moved and enabled; b: weird)')
    })
  })

  describe('insights', () => {
    it('shows the network chip next to the interface and the About cell with vendor, history and lease', async () => {
      const w = await mountPage([RICH])
      expect(norm(cell(w, 0, 'Interface'))).toBe('2.4GHz-hub-Sauna-1-2 IOT')
      expect(cell(w, 0, 'Interface').find('.badge.bg-info').text()).toBe('IOT')
      const about = norm(cell(w, 0, 'About'))
      expect(about).toContain('Apple, Inc. · ipad · likely: Apple iPad (guess)')
      expect(about).toContain('Seen before 2025-12-01 \u2013 2026-12-10 · on IOT · 14 sessions · rejected 2026-11-03')
      expect(about).toContain('Lease (static): 203.0.113.225 "ipad.lan" · IOT')
      expect(cell(w, 0, 'About').find('.text-danger').text()).toBe('rejected 2026-11-03')
      expect(w.find('thead').text()).toContain('About')
    })

    it('says a private MAC with no record and no lease is new, with the network unknown', async () => {
      const w = await mountPage([PRIVATE])
      expect(norm(cell(w, 0, 'Interface'))).toBe('w1 network unknown')
      const lines = cell(w, 0, 'About').findAll('.cand-device, .cand-history, .cand-lease').map(norm)
      expect(lines).toEqual(['Private MAC vendor hidden · likely: phone, tablet or laptop using a private MAC (guess)', 'New no record in the last year', 'No DHCP lease'])
      expect(cell(w, 0, 'About').find('.badge.bg-warning').text()).toBe('Private MAC')
    })

    it('shows a muted note for an unknown vendor, a failed history and a failed lease read', async () => {
      const failed = CAND('C', { network: null, lease_state: 'unknown', lease: null, history: null, device_info: { vendor: null, randomized: false, others_with_hostname: [] } })
      const w = await mountPage([failed])
      const about = cell(w, 0, 'About')
      expect(about.findAll('.cand-device, .cand-history, .cand-lease').map(norm)).toEqual(['vendor unknown', 'history unavailable', "Lease unknown (a router's lease read failed)"])
      expect(about.findAll('.text-muted')).toHaveLength(3)
    })

    it('renders an old payload with an empty About cell and no chip', async () => {
      const w = await mountPage([CAND('A')])
      expect(cell(w, 0, 'About').text()).toBe('')
      expect(cell(w, 0, 'Interface').find('.badge').exists()).toBe(false)
      expect(norm(cell(w, 0, 'Interface'))).toBe('w1')
    })

    it('keeps the typed comment when an enriched update arrives', async () => {
      const w = await mountPage([CAND(RICH.mac)])
      await w.find('input').setValue('ipad')
      socketOf().handlers.candidates_update([RICH])
      await flushPromises()
      expect(w.find('input').element.value).toBe('ipad')
      expect(norm(cell(w, 0, 'About'))).toContain('Apple, Inc.')
    })

    it('sends only the MAC and the comment when deciding', async () => {
      axios.post.mockResolvedValue({})
      const w = await mountPage([RICH])
      await w.find('input').setValue('ipad')
      await w.find('.btn-success').trigger('click')
      expect(axios.post).toHaveBeenCalledWith('/api/candidate/allow', { mac: RICH.mac, comment: 'ipad' })
    })
  })

  it('disconnects the socket on unmount', async () => {
    const w = await mountPage()
    const socket = socketOf()
    w.unmount()
    expect(socket.disconnect).toHaveBeenCalledOnce()
  })
})

describe('Candidates without routers', () => {
  const TEXT = 'Patyk is not managing any router; check the Configuration page.'

  it('reads the no_devices refusal out and drops it when a router is back', async () => {
    const w = await mountPage([CAND('A', { comment: 'x' })])
    await w.find('input').setValue('phone')
    axios.post.mockRejectedValueOnce(httpError({ error: 'no_devices' }))
    await w.find('.btn-success').trigger('click')
    await flushPromises()
    expect(w.find('[role=alert]').text()).toBe(TEXT)
    socketOf().handlers.master_update({ initialised: true, devices: [] })
    await flushPromises()
    expect(routers.none).toBe(true)
    expect(w.find('[role=alert]').exists()).toBe(true)
    socketOf().handlers.master_update({ initialised: true, devices: ['router-1'] })
    await flushPromises()
    expect(routers.none).toBe(false)
    expect(w.find('[role=alert]').exists()).toBe(false)
  })

  it('keeps another error when a router appears', async () => {
    const w = await mountPage([CAND('A')])
    await w.find('input').setValue('phone')
    axios.post.mockRejectedValueOnce(httpError({ error: 'router error' }))
    await w.find('.btn-success').trigger('click')
    await flushPromises()
    socketOf().handlers.master_update({ initialised: true, devices: ['router-1'] })
    await flushPromises()
    expect(w.find('[role=alert]').text()).toBe('router error')
  })
})

describe('Candidates banner state', () => {
  it('takes the router list from the loaded master', async () => {
    routers.none = true
    await mountPage([], { initialised: true, devices: ['router-1'] })
    expect(routers.none).toBe(false)
  })
})
