import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises, RouterLinkStub } from '@vue/test-utils'
import axios from 'axios'
import io from 'socket.io-client'
import ACLPage from '@/ACLPage.vue'
import MacCheck from '@/MacCheck.vue'
import PlanDialog from '@/PlanDialog.vue'
import RuleDetails from '@/RuleDetails.vue'
import { names, routers } from '@/networks'

const RULES = [
  { id: 'm1', mac: 'AA:AA', interface: 'private', action: 'accept', comment: 'phone', disabled: false },
  { id: 'm2', mac: '', interface: 'private', action: 'reject', comment: '', disabled: true },
  { id: 'm3', mac: 'BB:BB', interface: '', action: 'accept', comment: 'tv', disabled: false },
]
const MASTER = {
  initialised: true,
  rules: RULES,
  devices: ['ccr', 'ax3'],
  status: {
    m1: { ccr: { state: 'in_sync' }, ax3: { state: 'missing' } },
    m2: { ccr: { state: 'differs', fields: ['comment', 'disabled'] }, ax3: { state: 'duplicate' } },
    m3: { ccr: { state: 'unknown' }, ax3: { state: 'in_sync' } },
  },
  extra: {
    ccr: [],
    ax3: [{ device: 'ax3', id: '*9', number: 4, mac: 'CC:CC', interface: 'guests', action: 'reject', comment: 'old', disabled: true }],
  },
  order_drift: { ccr: false, ax3: true },
  errors: { ccr: 'router error' },
}

const OPTS = {
  missing: [{ id: 'add_to_device', label: 'Add it to the router' }, { id: 'remove_from_master', label: 'Remove it from the master list and the routers' }],
  extra: [{ id: 'adopt', label: 'Adopt it into the master list' }, { id: 'delete_from_device', label: 'Delete it from the router' }],
  remove: [{ id: 'remove', label: 'Remove it from the master list and the routers' }, { id: 'disable', label: 'Disable it in the master list and the routers' }],
}
const F_MISSING = { id: 'f1', type: 'missing_on_device', device: 'ax3', rule: RULES[0], description: 'ax3: AA:AA on private (accept) is not on the router', options: OPTS.missing, default: 'add_to_device' }
const F_EXTRA = { id: 'f2', type: 'extra_on_device', device: 'ax3', rule: { id: '*9' }, description: 'ax3: CC:CC on guests (reject) is not in the master list', options: OPTS.extra, default: null }
const F_SHADOWED = { id: 'f3', type: 'shadowed', device: null, rule: RULES[1], description: 'any MAC on private (reject) is never used', options: OPTS.remove, default: null }
const F_DIFFERS = { id: 'f4', type: 'differs', device: 'ccr', rule: RULES[2], description: 'ccr: BB:BB differs in comment', options: [{ id: 'device_to_master', label: 'Set the router to the master value' }], default: 'device_to_master' }
const FINDINGS = [F_MISSING, F_EXTRA, F_SHADOWED, F_DIFFERS]

const SAFE = ['missing_on_device', 'differs']

function serve(master, findings, safe = findings.filter(f => SAFE.includes(f.type)).length) {
  axios.get.mockImplementation(url => Promise.resolve({ data: url === '/api/master' ? master : { findings, counts: {}, safe } }))
}

async function mountPage(master = MASTER, findings = []) {
  serve(master, findings)
  const w = mount(ACLPage, { global: { stubs: { RouterLink: RouterLinkStub, MacCheck: true, RuleDetails: true } } })
  await flushPromises()
  return w
}

const socketOf = () => io.mock.results.at(-1).value
const rows = (w) => w.findAll('.master-table tbody tr')

describe('ACLPage', () => {
  it('lists master rules in master order with the per-device badges', async () => {
    const w = await mountPage()
    expect(rows(w).map(r => [r.find('.rule-name').text(), r.find('.rule-sub').text()])).toEqual([
      ['phone', '#0 · AA:AA'],
      ['', '#1 · any MAC'],
      ['tv', '#2 · BB:BB'],
    ])
    expect(w.findAll('.master-table th').map(h => h.text()).slice(-3)).toEqual(['ccr', 'ax3 order differs', ''])
    const badges = rows(w).map(r => r.findAll('.status').map(b => [b.text().replace(/\s+/g, ' '), b.classes().filter(c => c.startsWith('bg-'))[0]]))
    expect(badges).toEqual([
      [['in_sync', 'bg-success'], ['missing', 'bg-danger']],
      [['differs (comment, disabled)', 'bg-warning'], ['duplicate', 'bg-warning']],
      [['unknown', 'bg-secondary'], ['in_sync', 'bg-success']],
    ])
    expect(rows(w)[1].find('.status').attributes('title')).toBe('comment, disabled')
    expect(rows(w)[0].find('.status').attributes('title')).toBe('')
  })

  it('shows the last use under each router badge, and nothing where the state has no value', async () => {
    const used = (last_used, last_used_since) => ({ state: 'in_sync', last_used, last_used_kind: last_used && 'allowed', last_used_since })
    const status = {
      ...MASTER.status,
      m1: { ccr: used('2026-10-18 11:13:45', '2026-10-18 09:00:00'), ax3: used(null, '2026-10-18 09:00:00') },
    }
    const w = await mountPage({ ...MASTER, status })
    expect(rows(w)[0].findAll('.last-used').map(l => l.text())).toEqual(['Last used 2026-10-18 11:13:45', 'Not seen in the router log'])
    expect(rows(w)[1].find('.last-used').exists()).toBe(false)
    expect(rows(w)[2].findAll('.last-used')).toHaveLength(0)
    expect(w.find('.last-used-note').text()).toContain('so older use may not show')
  })

  describe('interface columns', () => {
    const cells = (w, i) => rows(w)[i].findAll('.iface-cell')
    const cls = (c, prefix) => c.classes().filter(x => x.startsWith(prefix))

    it('has one column per interface of the master and the extra rules, sorted, headed by the name', async () => {
      const w = await mountPage()
      expect(w.findAll('.master-table th.iface-col').map(h => h.text())).toEqual(['guests', 'private'])
      expect(cells(w, 0)).toHaveLength(2)
    })

    it('shows the action of a rule on its own interface and nothing on the others', async () => {
      const w = await mountPage()
      const [guests, priv] = cells(w, 0)
      expect(guests.classes()).toContain('cell-none')
      expect(guests.text()).toBe('')
      expect(priv.classes()).toContain('cell-accept')
      expect(priv.text()).toBe('\u2713')
      expect(priv.find('[role=img]').attributes('aria-label')).toBe('accept on private')
      expect(priv.attributes('title')).toBe('accept on private')
      expect(guests.attributes('title')).toBe('')
    })

    it('spans a rule without an interface over every column', async () => {
      const w = await mountPage()
      expect(cells(w, 2).map(c => cls(c, 'cell-'))).toEqual([['cell-accept'], ['cell-accept']])
    })

    it('shows a disabled rule striped and labelled disabled', async () => {
      const w = await mountPage()
      const priv = cells(w, 1)[1]
      expect(priv.classes()).toContain('cell-disabled')
      expect(priv.find('[role=img]').attributes('aria-label')).toBe('disabled reject on private')
      expect(rows(w)[1].classes()).not.toContain('catchall-row')
    })

    const ENABLED_CATCHALL = [
      { id: 'c0', mac: 'BB:BB', interface: 'private', action: 'accept', comment: 'first', disabled: false },
      { id: 'c1', mac: '', interface: 'guests', action: 'reject', comment: 'wall', disabled: false },
      { id: 'c2', mac: 'AA:AA', interface: 'guests', action: 'accept', comment: 'late', disabled: false },
      { id: 'c3', mac: 'AA:AA', interface: 'private', action: 'accept', comment: 'other', disabled: false },
    ]
    const withRules = (rules) => ({ ...MASTER, rules, status: Object.fromEntries(rules.map(r => [r.id, { ccr: { state: 'in_sync' }, ax3: { state: 'in_sync' } }])) })

    it('emphasises the catch-all row, shades its column below it and strikes the rules it decides', async () => {
      const w = await mountPage(withRules(ENABLED_CATCHALL))
      expect(rows(w)[1].classes()).toEqual(expect.arrayContaining(['catchall-row', 'catchall-reject']))
      expect(rows(w)[0].classes()).not.toContain('catchall-row')
      expect(rows(w)[2].classes()).not.toContain('catchall-row')
      const [, wall, late, other] = [0, 1, 2, 3].map(i => cells(w, i))
      expect(cls(wall[0], 'shade-')).toEqual([])
      expect(cls(late[0], 'shade-')).toEqual(['shade-reject'])
      expect(cls(late[0], 'cell-')).toEqual(['cell-unreachable'])
      expect(late[0].attributes('title')).toBe('decided earlier by wall (any MAC, guests, reject)')
      expect(rows(w)[2].classes()).toContain('row-unreachable')
      expect(cls(late[1], 'shade-')).toEqual([])
      expect(cls(other[0], 'shade-')).toEqual(['shade-reject'])
      expect(rows(w)[3].classes()).not.toContain('row-unreachable')
      expect(cls(other[1], 'cell-')).toEqual(['cell-accept'])
    })

    it('colours an accept catch-all green', async () => {
      const w = await mountPage(withRules([{ ...ENABLED_CATCHALL[1], action: 'accept' }, ENABLED_CATCHALL[3]]))
      expect(rows(w)[0].classes()).toContain('catchall-accept')
      expect(cls(cells(w, 1)[0], 'shade-')).toEqual(['shade-accept'])
    })

    it('explains the colours in a legend', async () => {
      const w = await mountPage()
      expect(w.find('.legend').text()).toContain('never reached')
    })
  })

  it('opens the details drawer from a master row and closes it', async () => {
    const w = await mountPage()
    expect(w.findComponent(RuleDetails).exists()).toBe(false)
    await rows(w)[2].find('.details-button').trigger('click')
    expect(w.findComponent(RuleDetails).props('ruleId')).toBe('m3')
    expect(w.findComponent(RuleDetails).props('mac')).toBeNull()
    await rows(w)[0].find('.details-button').trigger('click')
    expect(w.findComponent(RuleDetails).props('ruleId')).toBe('m1')
    w.findComponent(RuleDetails).vm.$emit('close')
    await flushPromises()
    expect(w.findComponent(RuleDetails).exists()).toBe(false)
  })

  it('opens the details drawer by MAC from a Not in master row, and has no button without a MAC', async () => {
    const noMac = { ...MASTER.extra.ax3[0], id: '*8', mac: '' }
    const w = await mountPage({ ...MASTER, extra: { ccr: [], ax3: [MASTER.extra.ax3[0], noMac] } })
    const buttons = w.findAll('.extra-table .extra-details')
    expect(buttons).toHaveLength(1)
    await buttons[0].trigger('click')
    expect(w.findComponent(RuleDetails).props('mac')).toBe('CC:CC')
    expect(w.findComponent(RuleDetails).props('ruleId')).toBeNull()
  })

  it('shows the enabled state on the toggle and a device error', async () => {
    const w = await mountPage()
    expect(rows(w).map(r => r.find('.toggle').text())).toEqual(['Enabled', 'Disabled', 'Enabled'])
    expect(w.find('.device-error').text()).toBe('ccr: router error')
  })

  it('lists the extra rules under Not in master with the device name', async () => {
    const w = await mountPage()
    expect(w.find('h4').text()).toBe('Not in master')
    expect(w.findAll('.extra-table tbody tr').map(r => r.findAll('td').map(c => c.text()))).toEqual([
      ['ax3', '4', 'old', 'CC:CC', 'guests', 'reject', 'disabled', 'Details'],
    ])
    expect(w.find('.extra-table .extra-option').exists()).toBe(false)
  })

  it('says so when there are no extra rules', async () => {
    const w = await mountPage({ ...MASTER, extra: { ccr: [], ax3: [] }, errors: {} })
    expect(w.find('.no-extra').exists()).toBe(true)
    expect(w.find('.extra-table').exists()).toBe(false)
    expect(w.find('.device-error').exists()).toBe(false)
  })

  it('an extra enabled rule says enabled', async () => {
    const w = await mountPage({ ...MASTER, extra: { ax3: [{ ...MASTER.extra.ax3[0], disabled: false }] } })
    expect(w.find('.extra-table tbody td:nth-child(7)').text()).toBe('enabled')
  })

  it('shows a call to action instead of the table when uninitialised', async () => {
    const w = await mountPage({ initialised: false, rules: [], devices: ['ccr'], status: {}, extra: { ccr: [] }, errors: {} })
    expect(w.find('.state-uninitialised').exists()).toBe(true)
    const links = w.findAllComponents(RouterLinkStub).map(l => l.props('to'))
    expect(links).toContain('/acl/import')
    expect(links).toContain('/acl/raw')
    expect(links).not.toContain('/acl/master/new')
    expect(w.find('.master-table').exists()).toBe(false)
    expect(w.find('h4').exists()).toBe(false)
  })

  it('shows no import link once initialised but keeps add and raw view', async () => {
    const w = await mountPage()
    const links = w.findAllComponents(RouterLinkStub).map(l => l.props('to'))
    expect(links).not.toContain('/acl/import')
    expect(links).toContain('/acl/master/new')
    expect(links).toContain('/acl/raw')
    expect(w.find('.state-uninitialised').exists()).toBe(false)
  })

  it('edit links point at the master rule', async () => {
    const w = await mountPage()
    const edits = w.findAllComponents(RouterLinkStub).filter(l => l.props('to').name === 'EditMasterRule')
    expect(edits.map(l => l.props('to').params.id)).toEqual(['m1', 'm2', 'm3'])
  })

  it('renders nothing but the check before the master has loaded and shows a failed load', async () => {
    serve(MASTER, [])
    axios.get.mockRejectedValueOnce({ response: { data: { error: 'boom' } } })
    const w = mount(ACLPage, { global: { stubs: { RouterLink: RouterLinkStub, MacCheck: true, RuleDetails: true } } })
    await flushPromises()
    expect(w.find('.master-table').exists()).toBe(false)
    expect(w.find('.state-uninitialised').exists()).toBe(false)
    expect(w.find('.alert-danger').text()).toBe('boom')
  })

  it('replaces the master on master_update', async () => {
    const w = await mountPage()
    socketOf().handlers.master_update({ ...MASTER, rules: [RULES[0]], status: { m1: MASTER.status.m1 } })
    await flushPromises()
    expect(rows(w)).toHaveLength(1)
  })

  it('disconnects the socket on unmount', async () => {
    const w = await mountPage()
    w.unmount()
    expect(socketOf().disconnect).toHaveBeenCalled()
  })

  describe('writes', () => {
    it('toggles an enabled rule through the disable url and a disabled one through enable', async () => {
      const w = await mountPage()
      axios.post.mockResolvedValue({ data: { success: true } })
      await rows(w)[0].find('.toggle').trigger('click')
      await rows(w)[1].find('.toggle').trigger('click')
      expect(axios.post.mock.calls).toEqual([
        ['/api/master/rule/disable', { id: 'm1' }],
        ['/api/master/rule/enable', { id: 'm2' }],
      ])
    })

    it('deletes only after the user confirms', async () => {
      const w = await mountPage()
      axios.post.mockResolvedValue({ data: { success: true } })
      const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValue(true)
      await rows(w)[1].find('.remove').trigger('click')
      expect(axios.post).not.toHaveBeenCalled()
      await rows(w)[1].find('.remove').trigger('click')
      expect(axios.post).toHaveBeenCalledWith('/api/master/rule/delete', { id: 'm2' })
      expect(confirm.mock.calls[0][0]).toContain('any MAC on private (reject)')
      expect(confirm.mock.calls[1][0]).toContain('any MAC on private (reject)')
      await rows(w)[2].find('.remove').trigger('click')
      expect(confirm.mock.calls[2][0]).toContain('BB:BB on any interface (accept)')
    })

    it('disables the buttons while a write is running', async () => {
      const w = await mountPage()
      let finish
      axios.post.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
      await rows(w)[0].find('.toggle').trigger('click')
      expect(rows(w)[0].find('.toggle').attributes('disabled')).toBeDefined()
      expect(rows(w)[0].find('.remove').attributes('disabled')).toBeDefined()
      finish({ data: {} })
      await flushPromises()
      expect(rows(w)[0].find('.toggle').attributes('disabled')).toBeUndefined()
    })

    it.each([
      ['server error', { response: { data: { error: 'router error' } }, message: 'm' }, 'router error'],
      ['failed devices named', { response: { data: { error: 'router error', results: [{ device: 'ccr', result: 'added', verified: true }, { device: 'ax3', error: 'router error' }, { device: 'x', result: 'added', verified: false }] } } }, 'Saved in the master list; not applied on: ax3 (router error), x (not verified).'],
      ['no data', { response: {}, message: 'no data' }, 'no data'],
      ['no response', { message: 'offline' }, 'offline'],
      ['results all fine', { response: { data: { error: 'e', results: [{ device: 'ccr', result: 'ok', verified: true }] } } }, 'e'],
    ])('shows an error: %s', async (_, err, expected) => {
      const w = await mountPage()
      axios.post.mockRejectedValueOnce(err)
      await rows(w)[0].find('.toggle').trigger('click')
      await flushPromises()
      expect(w.find('.alert-danger span').text()).toBe(expected)
      expect(rows(w)[0].find('.toggle').attributes('disabled')).toBeUndefined()
    })

    it('offers a retry after a partial failure that re-sends the same request, not the opposite toggle', async () => {
      const w = await mountPage()
      axios.post.mockRejectedValueOnce({ response: { data: { error: 'router error', results: [{ device: 'ax3', error: 'router error' }] } } })
      await rows(w)[0].find('.toggle').trigger('click')
      await flushPromises()
      const flipped = { ...MASTER, rules: [{ ...RULES[0], disabled: true }, RULES[1], RULES[2]] }
      socketOf().handlers.master_update(flipped)
      await flushPromises()
      axios.post.mockRejectedValueOnce({ response: { data: { error: 'router error', results: [{ device: 'ax3', error: 'router error' }] } } })
      await w.find('.retry').trigger('click')
      await flushPromises()
      expect(w.find('.retry').exists()).toBe(true)
      axios.post.mockResolvedValueOnce({ data: {} })
      await w.find('.retry').trigger('click')
      await flushPromises()
      expect(axios.post.mock.calls).toEqual([
        ['/api/master/rule/disable', { id: 'm1' }],
        ['/api/master/rule/disable', { id: 'm1' }],
        ['/api/master/rule/disable', { id: 'm1' }],
      ])
      expect(w.find('.alert-danger').exists()).toBe(false)
    })

    it('hides the retry button while the retried request is pending', async () => {
      const w = await mountPage()
      axios.post.mockRejectedValueOnce({ response: { data: { results: [{ device: 'ax3', error: 'x' }] } } })
      await rows(w)[0].find('.toggle').trigger('click')
      await flushPromises()
      let finish
      axios.post.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
      await w.find('.retry').trigger('click')
      expect(w.find('.retry').exists()).toBe(false)
      expect(axios.post).toHaveBeenCalledTimes(2)
      finish({ data: {} })
      await flushPromises()
    })

    it('offers no retry for other errors or after delete', async () => {
      const w = await mountPage()
      axios.post.mockRejectedValueOnce({ response: { data: { results: [{ device: 'ax3', error: 'x' }] } } })
      await rows(w)[0].find('.toggle').trigger('click')
      await flushPromises()
      expect(w.find('.retry').exists()).toBe(true)
      axios.post.mockRejectedValueOnce({ message: 'down' })
      await rows(w)[0].find('.toggle').trigger('click')
      await flushPromises()
      expect(w.find('.retry').exists()).toBe(false)
      axios.post.mockRejectedValueOnce({ response: { data: { results: [{ device: 'ax3', error: 'x' }] } } })
      vi.spyOn(window, 'confirm').mockReturnValue(true)
      await rows(w)[0].find('.remove').trigger('click')
      await flushPromises()
      expect(w.find('.alert-danger').text()).toContain('Removed from the master list; still present on: ax3 (x)')
      expect(w.find('.retry').exists()).toBe(false)
    })

    it('clears the error on the next write', async () => {
      const w = await mountPage()
      axios.post.mockRejectedValueOnce({ message: 'down' })
      await rows(w)[0].find('.toggle').trigger('click')
      await flushPromises()
      axios.post.mockResolvedValueOnce({ data: {} })
      await rows(w)[0].find('.toggle').trigger('click')
      await flushPromises()
      expect(w.find('.alert-danger').exists()).toBe(false)
    })
  })

  describe('check highlight', () => {
    const verdicts = (rule) => [{ device: 'master', verdict: 'accept', reason: '', rule }, { device: 'ccr', verdict: 'default-accept', rule: null }]

    it('marks the master row that matched and scrolls to it', async () => {
      const w = await mountPage()
      w.findComponent(MacCheck).vm.$emit('result', verdicts({ id: 'm3' }))
      await flushPromises()
      expect(rows(w).map(r => r.classes().includes('acl-match'))).toEqual([false, false, true])
      expect(Element.prototype.scrollIntoView).toHaveBeenCalledWith({ block: 'center' })
    })

    it('scrolls a focused master-table control into view horizontally only as far as needed', async () => {
      const w = await mountPage()
      Element.prototype.scrollIntoView.mockClear()
      const button = rows(w)[0].find('button.toggle')
      await button.trigger('focusin')
      expect(Element.prototype.scrollIntoView).toHaveBeenCalledTimes(1)
      expect(Element.prototype.scrollIntoView.mock.contexts[0]).toBe(button.element)
      expect(Element.prototype.scrollIntoView).toHaveBeenCalledWith({ inline: 'nearest', block: 'nearest' })
    })

    it('also reveals a focused control of the "Not in master" table', async () => {
      const w = await mountPage()
      Element.prototype.scrollIntoView.mockClear()
      const button = w.find('.extra-table .extra-details')
      await button.trigger('focusin')
      expect(Element.prototype.scrollIntoView.mock.contexts).toEqual([button.element])
    })

    it('does not scroll for a focused grip: its column is sticky', async () => {
      const w = await mountPage()
      Element.prototype.scrollIntoView.mockClear()
      await rows(w)[0].find('button.grip').trigger('focusin')
      expect(Element.prototype.scrollIntoView).not.toHaveBeenCalled()
    })

    it('does not mark a master row for a device rule with the same id', async () => {
      const w = await mountPage()
      w.findComponent(MacCheck).vm.$emit('result', [{ device: 'ccr', verdict: 'accept', rule: { id: 'm3' } }])
      await flushPromises()
      expect(w.findAll('.acl-match')).toHaveLength(0)
    })

    it('does not scroll when nothing matched', async () => {
      const w = await mountPage()
      Element.prototype.scrollIntoView.mockClear()
      w.findComponent(MacCheck).vm.$emit('result', [])
      await flushPromises()
      expect(Element.prototype.scrollIntoView).not.toHaveBeenCalled()
    })

    it('drops the mark when the rule disappears and keeps it otherwise', async () => {
      const w = await mountPage()
      w.findComponent(MacCheck).vm.$emit('result', verdicts({ id: 'm3' }))
      await flushPromises()
      socketOf().handlers.master_update({ ...MASTER, rules: [RULES[0], RULES[2]] })
      await flushPromises()
      expect(rows(w).map(r => r.classes().includes('acl-match'))).toEqual([false, true])
      socketOf().handlers.master_update({ ...MASTER, rules: [RULES[0]] })
      await flushPromises()
      socketOf().handlers.master_update({ ...MASTER, rules: [RULES[0], RULES[2]] })
      await flushPromises()
      expect(w.findAll('.acl-match')).toHaveLength(0)
    })

    it('re-posts the shown check when the master changes', async () => {
      serve(MASTER, [])
      const w = mount(ACLPage, { global: { stubs: { RouterLink: RouterLinkStub } } })
      await flushPromises()
      axios.post.mockResolvedValue({ data: { results: [] } })
      await w.find('.mac-input').setValue('aa')
      await w.find('form').trigger('submit')
      await flushPromises()
      expect(axios.post).toHaveBeenCalledTimes(1)
      socketOf().handlers.master_update({ ...MASTER })
      await flushPromises()
      expect(axios.post.mock.calls.map(c => c[0])).toEqual(['/api/acl/check', '/api/acl/check'])
    })
  })
  it('marks only the device whose order differs', async () => {
    const w = await mountPage()
    const heads = w.findAll('.master-table th').filter(h => h.text().startsWith('ccr') || h.text().startsWith('ax3'))
    expect(heads.map(h => [h.text().replace(/\s+/g, ' '), h.find('.order-drift').exists()])).toEqual([
      ['ccr', false],
      ['ax3 order differs', true],
    ])
  })

  describe('preview and apply', () => {
    const PREVIEW = { state: 's1', master_changes: [], verdict_changes: [], devices: [{ device: 'ccr', ops: [{ cmd: 'c' }], verdict_changes: [] }] }
    const CHANGE = { mac: 'AA:AA', interface: 'private', old: { verdict: 'reject', rule: null }, new: { verdict: 'accept', rule: null } }

    it.each([
      ['.reorder', '/api/master/order', 'Reorder the master list and the routers'],
      ['.sync', '/api/master/sync', 'Sync the routers to the master list'],
    ])('%s previews with dry_run and shows the dialog without writing', async (button, url, title) => {
      const w = await mountPage()
      axios.post.mockResolvedValueOnce({ data: PREVIEW })
      await w.find(button).trigger('click')
      await flushPromises()
      expect(axios.post.mock.calls).toEqual([[url, { dry_run: true }]])
      expect(w.findComponent(PlanDialog).props()).toEqual({ confirmLabel: 'Confirm', holdWhileBusy: false, preview: PREVIEW, title, notice: '', busy: false, rules: MASTER.rules })
    })

    it('hides the buttons until the master is initialised', async () => {
      const w = await mountPage({ ...MASTER, initialised: false })
      expect(w.find('.reorder').exists()).toBe(false)
      expect(w.find('.sync').exists()).toBe(false)
    })

    it('shows a failed preview as an error without a dialog', async () => {
      const w = await mountPage()
      axios.post.mockRejectedValueOnce({ response: { data: { error: 'master not initialised' } } })
      await w.find('.sync').trigger('click')
      await flushPromises()
      expect(w.find('.alert-danger').text()).toBe('master not initialised')
      expect(w.findComponent(PlanDialog).exists()).toBe(false)
    })

    async function open(w) {
      axios.post.mockResolvedValueOnce({ data: PREVIEW })
      await w.find('.reorder').trigger('click')
      await flushPromises()
    }

    it.each([true, false])('confirm posts the preview state and the accepted flag (%s), then closes', async (accepted) => {
      const w = await mountPage()
      await open(w)
      axios.post.mockResolvedValueOnce({ data: { success: true } })
      w.findComponent(PlanDialog).vm.$emit('confirm', accepted)
      await flushPromises()
      expect(axios.post.mock.calls.at(-1)).toEqual(['/api/master/order', { confirm: true, state: 's1', accept_verdict_changes: accepted }])
      expect(w.findComponent(PlanDialog).exists()).toBe(false)
    })

    it('cancel closes without a write', async () => {
      const w = await mountPage()
      await open(w)
      w.findComponent(PlanDialog).vm.$emit('cancel')
      await flushPromises()
      expect(w.findComponent(PlanDialog).exists()).toBe(false)
      expect(axios.post).toHaveBeenCalledTimes(1)
    })

    it('a stale 409 swaps in the new preview inside the dialog and needs a fresh review', async () => {
      const w = await mountPage()
      await open(w)
      const fresh = { ...PREVIEW, state: 's2' }
      axios.post.mockRejectedValueOnce({ response: { data: { error: 'stale', preview: fresh } } })
      w.findComponent(PlanDialog).vm.$emit('confirm', false)
      await flushPromises()
      const dialog = w.findComponent(PlanDialog)
      expect(dialog.props('preview')).toEqual(fresh)
      expect(dialog.find('.notice').text()).toContain('The routers changed since the preview')
      expect(w.find('.alert-danger').exists()).toBe(false)
      expect(dialog.find('.confirm').attributes('disabled')).toBeDefined()
    })

    it('a stale swap resets what was ticked in the old dialog', async () => {
      const w = await mountPage()
      axios.post.mockResolvedValueOnce({ data: { ...PREVIEW, verdict_changes: [CHANGE] } })
      await w.find('.reorder').trigger('click')
      await flushPromises()
      await w.find('.accept').setValue(true)
      axios.post.mockRejectedValueOnce({ response: { data: { error: 'stale', preview: { ...PREVIEW, state: 's2', verdict_changes: [CHANGE] } } } })
      await w.find('.confirm').trigger('click')
      await flushPromises()
      expect(w.find('.accept').element.checked).toBe(false)
      expect(w.find('.reviewed').element.checked).toBe(false)
    })

    it('disables Confirm while the apply request is in flight', async () => {
      const w = await mountPage()
      await open(w)
      let finish
      axios.post.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
      await w.find('.confirm').trigger('click')
      expect(w.find('.confirm').attributes('disabled')).toBeDefined()
      finish({ data: { success: true } })
      await flushPromises()
    })

    it('a failed reorder says the master order was saved', async () => {
      const w = await mountPage()
      await open(w)
      axios.post.mockRejectedValueOnce({ response: { data: { error: 'router error', results: [{ device: 'ax3', error: 'router error' }] } } })
      w.findComponent(PlanDialog).vm.$emit('confirm', false)
      await flushPromises()
      expect(w.find('.alert-danger').text()).toBe('Saved in the master list; not applied on: ax3 (router error).')
    })

    it('names the devices that failed and closes the dialog', async () => {
      const w = await mountPage()
      axios.post.mockResolvedValueOnce({ data: PREVIEW })
      await w.find('.sync').trigger('click')
      await flushPromises()
      axios.post.mockRejectedValueOnce({ response: { data: { error: 'router error', results: [{ device: 'ccr', result: 'ok', verified: true }, { device: 'ax3', error: 'router error' }, { device: 'x', result: 'ok', verified: false }] } } })
      w.findComponent(PlanDialog).vm.$emit('confirm', false)
      await flushPromises()
      expect(w.find('.alert-danger').text()).toBe('Not applied on: ax3 (router error), x (not verified).')
      expect(w.findComponent(PlanDialog).exists()).toBe(false)
    })

    it('shows any other error and closes the dialog', async () => {
      const w = await mountPage()
      await open(w)
      axios.post.mockRejectedValueOnce({ response: { data: { error: 'storage error' } } })
      w.findComponent(PlanDialog).vm.$emit('confirm', false)
      await flushPromises()
      expect(w.find('.alert-danger').text()).toBe('storage error')
      expect(w.findComponent(PlanDialog).exists()).toBe(false)
    })
  })
  describe('problems', () => {
    const FIX_PREVIEW = { state: 'f-s1', master_changes: ['x'], verdict_changes: [], devices: [{ device: 'ccr', ops: [], verdict_changes: [] }] }

    it('shows the count badge and the findings grouped by type with a count each', async () => {
      const w = await mountPage(MASTER, FINDINGS)
      expect(w.find('.problems-count').text()).toBe('4')
      expect(w.find('.problems-count').classes()).toContain('bg-warning')
      expect(w.findAll('.problem-group').map(g => [g.attributes('data-type'), g.find('.group-count').text(), g.findAll('.description').map(d => d.text())])).toEqual([
        ['missing_on_device', '1', [F_MISSING.description]],
        ['extra_on_device', '1', [F_EXTRA.description]],
        ['differs', '1', [F_DIFFERS.description]],
        ['shadowed', '1', [F_SHADOWED.description]],
      ])
      expect(w.find('.no-problems').exists()).toBe(false)
    })

    it('has one button per option and marks the default one', async () => {
      const w = await mountPage(MASTER, FINDINGS)
      const first = w.findAll('.finding')[0]
      expect(first.findAll('.option').map(b => [b.text(), b.classes().includes('btn-primary')])).toEqual([
        ['Add it to the router', true],
        ['Remove it from the master list and the routers', false],
      ])
      expect(w.findAll('.finding')[1].findAll('.option').map(b => b.classes().includes('btn-primary'))).toEqual([false, false])
    })

    it('says so with a green badge when there are no problems and offers no fix-all', async () => {
      const w = await mountPage()
      expect(w.find('.problems-count').text()).toBe('0')
      expect(w.find('.problems-count').classes()).toContain('bg-success')
      expect(w.find('.no-problems').exists()).toBe(true)
      expect(w.find('.fix-all').exists()).toBe(false)
      expect(w.find('.problem-group').exists()).toBe(false)
    })

    it('counts only the safe types on the fix-all button and does not offer it for other types', async () => {
      const w = await mountPage(MASTER, FINDINGS)
      expect(w.find('.fix-all').text()).toBe('Apply all safe fixes (2, preview)')
      const only = await mountPage(MASTER, [F_EXTRA, F_SHADOWED])
      expect(only.find('.fix-all').exists()).toBe(false)
    })

    it('takes the fix-all count from the API instead of counting types itself', async () => {
      serve(MASTER, [F_EXTRA, F_SHADOWED], 7)
      const w = mount(ACLPage, { global: { stubs: { RouterLink: RouterLinkStub, MacCheck: true, RuleDetails: true } } })
      await flushPromises()
      expect(w.find('.fix-all').text()).toBe('Apply all safe fixes (7, preview)')
    })

    it('fix-all previews with dry_run, shows the dialog, and confirm posts the preview state', async () => {
      const w = await mountPage(MASTER, FINDINGS)
      axios.post.mockResolvedValueOnce({ data: FIX_PREVIEW })
      await w.find('.fix-all').trigger('click')
      await flushPromises()
      expect(axios.post.mock.calls).toEqual([['/api/master/fix-all', { dry_run: true }]])
      expect(w.findComponent(PlanDialog).props('title')).toBe('Apply all safe fixes')
      axios.post.mockResolvedValueOnce({ data: { success: true } })
      w.findComponent(PlanDialog).vm.$emit('confirm', true)
      await flushPromises()
      expect(axios.post.mock.calls.at(-1)).toEqual(['/api/master/fix-all', { confirm: true, state: 'f-s1', accept_verdict_changes: true }])
      expect(w.findComponent(PlanDialog).exists()).toBe(false)
    })

    it('an option previews that finding and option, titles the dialog with the option, and confirm repeats them', async () => {
      const w = await mountPage(MASTER, FINDINGS)
      axios.post.mockResolvedValueOnce({ data: FIX_PREVIEW })
      await w.findAll('.finding')[0].findAll('.option')[1].trigger('click')
      await flushPromises()
      expect(axios.post.mock.calls).toEqual([['/api/master/fix', { finding_id: 'f1', option: 'remove_from_master', dry_run: true }]])
      expect(w.findComponent(PlanDialog).props('title')).toBe('Remove it from the master list and the routers')
      axios.post.mockRejectedValueOnce({ response: { data: { error: 'stale', preview: { ...FIX_PREVIEW, state: 'f-s2' } } } })
      w.findComponent(PlanDialog).vm.$emit('confirm', false)
      await flushPromises()
      axios.post.mockResolvedValueOnce({ data: { success: true } })
      w.findComponent(PlanDialog).vm.$emit('confirm', true)
      await flushPromises()
      expect(axios.post.mock.calls.slice(1)).toEqual([
        ['/api/master/fix', { finding_id: 'f1', option: 'remove_from_master', confirm: true, state: 'f-s1', accept_verdict_changes: false }],
        ['/api/master/fix', { finding_id: 'f1', option: 'remove_from_master', confirm: true, state: 'f-s2', accept_verdict_changes: true }],
      ])
    })

    it('the Not in master rows get adopt and delete buttons for their finding only', async () => {
      const w = await mountPage({ ...MASTER, extra: { ax3: [MASTER.extra.ax3[0], { ...MASTER.extra.ax3[0], id: '*8', number: 5 }] } }, [{ ...F_EXTRA, rule: { id: '*9' } }])
      const [first, second] = w.findAll('.extra-table tbody tr')
      expect(first.findAll('.extra-option').map(b => b.text())).toEqual(['Adopt', 'Delete from router'])
      expect(second.find('.extra-option').exists()).toBe(false)
      axios.post.mockResolvedValue({ data: FIX_PREVIEW })
      await first.findAll('.extra-option')[0].trigger('click')
      await flushPromises()
      await first.findAll('.extra-option')[1].trigger('click')
      expect(axios.post.mock.calls.map(c => c[1])).toEqual([
        { finding_id: 'f2', option: 'adopt', dry_run: true },
        { finding_id: 'f2', option: 'delete_from_device', dry_run: true },
      ])
    })

    it('does not match a finding of another device or another rule to an extra row', async () => {
      const w = await mountPage(MASTER, [{ ...F_EXTRA, device: 'ccr' }, { ...F_EXTRA, rule: { id: '*1' } }, F_MISSING])
      expect(w.find('.extra-option').exists()).toBe(false)
    })

    it('reloads the findings when the master changes', async () => {
      const w = await mountPage(MASTER, FINDINGS)
      serve(MASTER, [F_SHADOWED])
      socketOf().handlers.master_update({ ...MASTER })
      await flushPromises()
      expect(w.find('.problems-count').text()).toBe('1')
    })

    it('shows a failed findings load', async () => {
      const w = await mountPage()
      axios.get.mockRejectedValueOnce({ response: { data: { error: 'nope' } } })
      socketOf().handlers.master_update({ ...MASTER })
      await flushPromises()
      expect(w.find('.alert-danger').text()).toBe('nope')
    })

    it('a problem that is gone shows a message and reloads the list, on preview and on confirm', async () => {
      const w = await mountPage(MASTER, FINDINGS)
      const gone = { response: { status: 409, data: { success: false, error: 'stale finding' } } }
      serve(MASTER, [F_SHADOWED])
      axios.post.mockRejectedValueOnce(gone)
      await w.findAll('.finding')[0].findAll('.option')[0].trigger('click')
      await flushPromises()
      expect(w.find('.alert-danger').text()).toBe('That problem has changed; the list was reloaded.')
      expect(w.find('.problems-count').text()).toBe('1')
      axios.post.mockResolvedValueOnce({ data: FIX_PREVIEW })
      await w.find('.option').trigger('click')
      await flushPromises()
      serve(MASTER, [])
      axios.post.mockRejectedValueOnce(gone)
      w.findComponent(PlanDialog).vm.$emit('confirm', false)
      await flushPromises()
      expect(w.find('.alert-danger').text()).toBe('That problem has changed; the list was reloaded.')
      expect(w.find('.problems-count').text()).toBe('0')
      expect(w.findComponent(PlanDialog).exists()).toBe(false)
    })

    it('disables the problem buttons while busy', async () => {
      const w = await mountPage(MASTER, FINDINGS)
      let finish
      axios.post.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
      await w.find('.option').trigger('click')
      expect(w.findAll('.option, .fix-all, .extra-option').every(b => b.attributes('disabled') !== undefined)).toBe(true)
      finish({ data: FIX_PREVIEW })
      await flushPromises()
    })

    it('a failed fix-all names the routers that were not changed', async () => {
      const w = await mountPage(MASTER, FINDINGS)
      axios.post.mockResolvedValueOnce({ data: FIX_PREVIEW })
      await w.find('.fix-all').trigger('click')
      await flushPromises()
      axios.post.mockRejectedValueOnce({ response: { data: { error: 'router error', results: [{ device: 'ax3', error: 'router error' }] } } })
      w.findComponent(PlanDialog).vm.$emit('confirm', false)
      await flushPromises()
      expect(w.find('.alert-danger').text()).toBe('Not applied on: ax3 (router error).')
    })
  })
  describe('drag reorder', () => {
    const A = { id: 'a', mac: '02:00:00:00:00:01', interface: 'private', action: 'accept', comment: 'alpha', disabled: false }
    const B = { id: 'b', mac: '02:00:00:00:00:02', interface: 'private', action: 'accept', comment: 'bravo', disabled: false }
    const WALL = { id: 'w', mac: '', interface: 'private', action: 'reject', comment: 'wall', disabled: false }
    const LIST = {
      ...MASTER,
      rules: [A, B, WALL],
      status: Object.fromEntries(['a', 'b', 'w'].map(id => [id, { ccr: { state: 'in_sync' }, ax3: { state: 'in_sync' } }])),
      extra: { ccr: [], ax3: [] },
    }
    const order = (w) => rows(w).map(r => r.attributes('data-id'))
    const bar = (w) => w.find('.unsaved-text').text()
    const shaded = (w) => rows(w).map(r => r.find('.iface-cell').classes().includes('shade-reject'))
    const tick = () => flushPromises()

    let box
    beforeEach(() => {
      // rows are 30px high, laid out in DOM order
      box = vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function () {
        const top = [...this.parentNode.children].indexOf(this) * 30
        return { top, height: 30, bottom: top + 30 }
      })
      vi.spyOn(window, 'scrollBy').mockImplementation(() => {})
    })
    afterEach(() => { vi.restoreAllMocks() })

    const down = (w, i, init = {}) => {
      const e = new PointerEvent('pointerdown', { button: 0, bubbles: true, cancelable: true, ...init })
      rows(w)[i].find('.grip').element.dispatchEvent(e)
      return e
    }
    const move = async (y, pointerId) => { window.dispatchEvent(new PointerEvent('pointermove', { clientY: y, pointerId })); await tick() }
    const up = async (type = 'pointerup', pointerId) => { window.dispatchEvent(new PointerEvent(type, { pointerId })); await tick() }

    it('describes the keyboard moves on every grip', async () => {
      const w = await mountPage(LIST)
      const hint = w.find('#grip-hint')
      expect(hint.text()).toBe('Arrow up or down moves the rule')
      expect(hint.classes()).toContain('visually-hidden')
      expect(rows(w).map(r => r.find('.grip').attributes('aria-describedby'))).toEqual(['grip-hint', 'grip-hint', 'grip-hint'])
    })

    it('has a grip button per row labelled with the rule', async () => {
      const w = await mountPage(LIST)
      expect(rows(w).map(r => r.find('.grip').attributes('aria-label'))).toEqual([
        'Move alpha (02:00:00:00:00:01, private, accept)',
        'Move bravo (02:00:00:00:00:02, private, accept)',
        'Move wall (any MAC, private, reject)',
      ])
      expect(w.find('.unsaved').exists()).toBe(false)
    })

    it('moves the dragged row with the pointer and recomputes the shading before the drop', async () => {
      const w = await mountPage(LIST)
      expect(shaded(w)).toEqual([false, false, false])
      const e = down(w, 2)
      expect(e.defaultPrevented).toBe(true)
      await tick()
      expect(rows(w)[2].classes()).toContain('dragging')
      await move(5)
      expect(order(w)).toEqual(['w', 'a', 'b'])
      expect(bar(w)).toBe('Unsaved order (3 rules moved)')
      expect(shaded(w)).toEqual([false, true, true])
      expect(rows(w)[0].classes()).toEqual(expect.arrayContaining(['catchall-row', 'row-moved', 'dragging']))
      expect(rows(w)[1].classes()).toContain('row-unreachable')
      expect(w.findAll('.row-moved')).toHaveLength(3)
      await up()
      expect(w.find('.dragging').exists()).toBe(false)
      expect(order(w)).toEqual(['w', 'a', 'b'])
    })

    it('follows the pointer past the middle of the neighbours, one place at a time', async () => {
      const w = await mountPage(LIST)
      down(w, 0)
      await move(50)
      expect(order(w)).toEqual(['b', 'a', 'w'])
      await move(200)
      expect(order(w)).toEqual(['b', 'w', 'a'])
      await move(0)
      expect(order(w)).toEqual(['a', 'b', 'w'])
      await up()
    })

    it('a second drag continues from the unsaved order', async () => {
      const w = await mountPage(LIST)
      down(w, 2)
      await move(5)
      await up()
      down(w, 2)
      await move(5)
      expect(order(w)).toEqual(['b', 'w', 'a'])
      await up()
    })

    it('stops following after the pointer is released', async () => {
      const w = await mountPage(LIST)
      down(w, 2)
      await move(5)
      await up()
      await move(500)
      expect(order(w)).toEqual(['w', 'a', 'b'])
    })

    it.each(['pointerup', 'pointercancel'])('%s ends the drag', async (type) => {
      const w = await mountPage(LIST)
      down(w, 2)
      await move(5)
      await up(type)
      await move(500)
      expect(order(w)).toEqual(['w', 'a', 'b'])
      expect(w.find('.dragging').exists()).toBe(false)
    })

    it('ignores a pointer that is not the primary button', async () => {
      const w = await mountPage(LIST)
      const e = down(w, 2, { button: 2 })
      await move(5)
      expect(e.defaultPrevented).toBe(false)
      expect(order(w)).toEqual(['a', 'b', 'w'])
      expect(w.find('.dragging').exists()).toBe(false)
    })

    it('leaves no unsaved order after a drag back to where it started or a click on the grip', async () => {
      const w = await mountPage(LIST)
      down(w, 2)
      await move(5)
      await move(500)
      await up()
      expect(w.find('.unsaved').exists()).toBe(false)
      expect(w.find('.reorder').attributes('disabled')).toBeUndefined()
      down(w, 1)
      await tick()
      expect(w.find('.unsaved').exists()).toBe(false)
      await up()
      expect(w.find('.unsaved').exists()).toBe(false)
      expect(w.find('.reorder').attributes('disabled')).toBeUndefined()
    })

    it('follows only the pointer that started the drag', async () => {
      const w = await mountPage(LIST)
      down(w, 2, { pointerId: 7 })
      await move(5, 8)
      expect(order(w)).toEqual(['a', 'b', 'w'])
      await up('pointerup', 8)
      expect(w.find('.dragging').exists()).toBe(true)
      await move(5, 7)
      expect(order(w)).toEqual(['w', 'a', 'b'])
      await up('pointerup', 7)
      expect(w.find('.dragging').exists()).toBe(false)
    })

    it('a master update that ends the unsaved order mid-drag ends the drag cleanly', async () => {
      const w = await mountPage(LIST)
      down(w, 2)
      socketOf().handlers.master_update({ ...LIST, rules: [...LIST.rules] })
      await flushPromises()
      expect(w.find('.dragging').exists()).toBe(false)
      await move(5)
      await up()
      expect(order(w)).toEqual(['a', 'b', 'w'])
      expect(w.find('.alert-danger').exists()).toBe(false)
    })

    it('a master update that discards the unsaved order mid-drag ends the drag cleanly', async () => {
      const w = await mountPage(LIST)
      down(w, 2)
      await move(5)
      socketOf().handlers.master_update({ ...LIST, rules: [A, WALL] })
      await flushPromises()
      await move(5)
      await up()
      expect(order(w)).toEqual(['a', 'w'])
      expect(w.find('.dragging').exists()).toBe(false)
    })

    it('does not start a drag or a nudge while a request runs or a preview is open', async () => {
      const w = await mountPage(LIST)
      axios.post.mockReturnValueOnce(new Promise(() => {}))
      w.find('.reorder').trigger('click')
      await tick()
      const e = down(w, 2)
      await move(5)
      rows(w)[2].find('.grip').element.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true }))
      await tick()
      expect(e.defaultPrevented).toBe(false)
      expect(order(w)).toEqual(['a', 'b', 'w'])
      const open = await mountPage(LIST)
      axios.post.mockResolvedValueOnce({ data: { state: 's1', master_changes: [], verdict_changes: [], moves: [], devices: [] } })
      await open.find('.reorder').trigger('click')
      await flushPromises()
      expect(open.findComponent(PlanDialog).exists()).toBe(true)
      down(open, 2)
      await move(5)
      rows(open)[2].find('.grip').element.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true }))
      await tick()
      expect(order(open)).toEqual(['a', 'b', 'w'])
    })

    it('scrolls the window near its top and bottom edge only', async () => {
      const w = await mountPage(LIST)
      down(w, 1)
      await move(10)
      expect(window.scrollBy).toHaveBeenLastCalledWith(0, -16)
      await move(window.innerHeight - 10)
      expect(window.scrollBy).toHaveBeenLastCalledWith(0, 16)
      expect(window.scrollBy).toHaveBeenCalledTimes(2)
      await move(window.innerHeight / 2)
      expect(window.scrollBy).toHaveBeenCalledTimes(2)
      await up()
    })

    it('stops listening when the page goes away mid-drag', async () => {
      const w = await mountPage(LIST)
      down(w, 2)
      const remove = vi.spyOn(window, 'removeEventListener')
      w.unmount()
      expect(remove.mock.calls.map(c => c[0]).sort()).toEqual(['pointercancel', 'pointermove', 'pointerup'])
    })

    describe('keyboard', () => {
      const key = async (w, i, k) => {
        const e = new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true })
        rows(w)[i].find('.grip').element.dispatchEvent(e)
        await tick()
        return e
      }
      const mountAttached = async () => {
        serve(LIST, [])
        const w = mount(ACLPage, { attachTo: document.body, global: { stubs: { RouterLink: RouterLinkStub, MacCheck: true, RuleDetails: true } } })
        await flushPromises()
        return w
      }

      it('moves a row one place, keeps the focus on its grip and says where it went', async () => {
        const w = await mountAttached()
        rows(w)[0].find('.grip').element.focus()
        const e = await key(w, 0, 'ArrowDown')
        expect(e.defaultPrevented).toBe(true)
        expect(order(w)).toEqual(['b', 'a', 'w'])
        expect(document.activeElement).toBe(rows(w)[1].find('.grip').element)
        expect(w.find('.announce').text()).toBe('Moved to position 2 of 3')
        expect(w.find('.announce').attributes('aria-live')).toBe('polite')
        expect(bar(w)).toBe('Unsaved order (2 rules moved)')
        await key(w, 1, 'ArrowUp')
        expect(order(w)).toEqual(['a', 'b', 'w'])
        expect(document.activeElement).toBe(rows(w)[0].find('.grip').element)
        expect(w.find('.announce').text()).toBe('Moved to position 1 of 3')
        expect(w.find('.unsaved').exists()).toBe(false)
        expect(w.find('.reorder').attributes('disabled')).toBeUndefined()
        w.unmount()
      })

      it('does nothing at the top and bottom of the list but still stops the page from scrolling', async () => {
        const w = await mountPage(LIST)
        expect((await key(w, 0, 'ArrowUp')).defaultPrevented).toBe(true)
        expect((await key(w, 2, 'ArrowDown')).defaultPrevented).toBe(true)
        expect(order(w)).toEqual(['a', 'b', 'w'])
        expect(w.find('.announce').text()).toBe('')
        expect(w.find('.reorder').attributes('disabled')).toBeUndefined()
      })

      it('continues from the unsaved order', async () => {
        const w = await mountPage(LIST)
        await key(w, 2, 'ArrowUp')
        expect(order(w)).toEqual(['a', 'w', 'b'])
        await key(w, 1, 'ArrowUp')
        expect(order(w)).toEqual(['w', 'a', 'b'])
      })

      it('ignores other keys', async () => {
        const w = await mountPage(LIST)
        const e = await key(w, 1, 'ArrowLeft')
        expect(e.defaultPrevented).toBe(false)
        expect(order(w)).toEqual(['a', 'b', 'w'])
      })
    })

    describe('apply and discard', () => {
      const PREVIEW = { state: 's1', master_changes: [], verdict_changes: [], moves: [], devices: [] }
      const dragWall = async (w) => { down(w, 2); await move(5); await up() }

      it('Discard restores the saved order', async () => {
        const w = await mountPage(LIST)
        await dragWall(w)
        await w.find('.discard-order').trigger('click')
        expect(order(w)).toEqual(['a', 'b', 'w'])
        expect(w.find('.unsaved').exists()).toBe(false)
      })

      it('Apply previews the proposed order, and Confirm sends the same order with the preview state', async () => {
        const w = await mountPage(LIST)
        await dragWall(w)
        axios.post.mockResolvedValueOnce({ data: PREVIEW })
        await w.find('.apply-order').trigger('click')
        await flushPromises()
        expect(axios.post.mock.calls).toEqual([['/api/master/order', { order: ['w', 'a', 'b'], dry_run: true }]])
        expect(w.findComponent(PlanDialog).props('title')).toBe('Apply the new order')
        axios.post.mockResolvedValueOnce({ data: { success: true } })
        w.findComponent(PlanDialog).vm.$emit('confirm', true)
        await flushPromises()
        expect(axios.post.mock.calls[1]).toEqual(['/api/master/order', { order: ['w', 'a', 'b'], confirm: true, state: 's1', accept_verdict_changes: true }])
        expect(w.findComponent(PlanDialog).exists()).toBe(false)
        socketOf().handlers.master_update({ ...LIST, rules: [WALL, A, B] })
        await flushPromises()
        expect(w.find('.unsaved').exists()).toBe(false)
        expect(order(w)).toEqual(['w', 'a', 'b'])
        expect(w.find('.reorder').attributes('disabled')).toBeUndefined()
      })

      it('Cancel in the dialog keeps the unsaved order', async () => {
        const w = await mountPage(LIST)
        await dragWall(w)
        axios.post.mockResolvedValueOnce({ data: PREVIEW })
        await w.find('.apply-order').trigger('click')
        await flushPromises()
        w.findComponent(PlanDialog).vm.$emit('cancel')
        await flushPromises()
        expect(w.findComponent(PlanDialog).exists()).toBe(false)
        expect(order(w)).toEqual(['w', 'a', 'b'])
        expect(bar(w)).toBe('Unsaved order (3 rules moved)')
      })

      it('shows a stale order and keeps the draft', async () => {
        const w = await mountPage(LIST)
        await dragWall(w)
        axios.post.mockRejectedValueOnce({ response: { status: 409, data: { success: false, error: 'stale order' } } })
        await w.find('.apply-order').trigger('click')
        await flushPromises()
        expect(w.find('.alert-danger').text()).toBe('stale order')
        expect(order(w)).toEqual(['w', 'a', 'b'])
      })

      it('disables the other previews and fixes while an order is unsaved', async () => {
        const w = await mountPage({ ...LIST, extra: { ccr: [], ax3: [MASTER.extra.ax3[0]] } }, [F_MISSING, F_EXTRA])
        const buttons = () => ['.reorder', '.sync', '.fix-all', '.option', '.extra-option'].map(s => w.findAll(s).map(b => b.attributes('disabled') !== undefined))
        expect(buttons()).toEqual([[false], [false], [false], [false, false, false, false], [false, false]])
        await dragWall(w)
        expect(buttons()).toEqual([[true], [true], [true], [true, true, true, true], [true, true]])
        await w.find('.discard-order').trigger('click')
        expect(buttons()).toEqual([[false], [false], [false], [false, false, false, false], [false, false]])
      })

      it('disables Apply and Discard while a request runs', async () => {
        const w = await mountPage(LIST)
        await dragWall(w)
        axios.post.mockReturnValueOnce(new Promise(() => {}))
        await w.find('.apply-order').trigger('click')
        expect(w.find('.apply-order').attributes('disabled')).toBeDefined()
        expect(w.find('.discard-order').attributes('disabled')).toBeDefined()
      })

      it('keeps the unsaved order when another change arrives for the same rules', async () => {
        const w = await mountPage(LIST)
        await dragWall(w)
        socketOf().handlers.master_update({ ...LIST, rules: [{ ...A, disabled: true }, B, WALL] })
        await flushPromises()
        expect(order(w)).toEqual(['w', 'a', 'b'])
        expect(w.find('.alert-danger').exists()).toBe(false)
      })

      it.each([
        ['one is added', [A, B, WALL, { ...A, id: 'n' }]],
        ['one is deleted', [A, WALL]],
        ['one is replaced', [A, B, { ...A, id: 'n' }]],
      ])('discards the unsaved order and says so when %s', async (_, rules) => {
        const w = await mountPage(LIST)
        await dragWall(w)
        socketOf().handlers.master_update({ ...LIST, rules, status: { ...LIST.status, n: LIST.status.a } })
        await flushPromises()
        expect(w.find('.unsaved').exists()).toBe(false)
        expect(order(w)).toEqual(rules.map(r => r.id))
        expect(w.find('.alert-danger').text()).toBe('The master list changed; the unsaved order was discarded.')
      })
    })
  })

  it('shows one any column when no rule names an interface', async () => {
    const rule = { id: 'x', mac: '', interface: '', action: 'reject', comment: 'all', disabled: false }
    const w = await mountPage({ ...MASTER, rules: [rule], status: { x: MASTER.status.m1 }, extra: { ccr: [], ax3: [] } })
    expect(w.findAll('.iface-col').map(t => t.text())).toEqual(['any'])
    expect(w.find('.iface-cell').attributes('title')).toBe('reject on any')
    expect(w.find('.iface-cell [role=img]').text()).toBe('\u2715')
  })

  it('titles a disabled rule in the any column with "any"', async () => {
    const rule = { id: 'x', mac: '', interface: '', action: 'reject', comment: 'all', disabled: true }
    const w = await mountPage({ ...MASTER, rules: [rule], status: { x: MASTER.status.m1 }, extra: { ccr: [], ax3: [] } })
    expect(w.find('.iface-cell').attributes('title')).toBe('disabled reject on any')
  })
})

describe('ACLPage networks', () => {
  const TOKEN_RULES = [
    { id: 'n1', mac: 'AA:AA', interface: '@1', action: 'reject', comment: 'deny', disabled: false },
    { id: 'n2', mac: 'BB:BB', interface: '@9', action: 'accept', comment: '', disabled: false },
  ]
  const WITH_TOKENS = {
    ...MASTER,
    rules: TOKEN_RULES,
    status: {
      n1: { ccr: { state: 'in_sync' }, ax3: { state: 'no_network' } },
      n2: { ccr: { state: 'unknown' }, ax3: { state: 'twin', of: 'n1', disagrees: false, router_disabled: false } },
    },
    extra: { ccr: [], ax3: [] },
  }
  beforeEach(() => { names['@1'] = 'Guests' })
  afterEach(() => { Object.keys(names).forEach(k => delete names[k]) })

  it('heads a network column with its name and says unknown for a deleted network', async () => {
    const w = await mountPage(WITH_TOKENS)
    expect(w.findAll('.iface-col').map(h => h.text())).toEqual(['Guests', 'unknown network'])
    expect(rows(w)[0].find('td[title]').attributes('title')).toBe('reject on Guests')
  })

  it('says in words that a router lacks the network', async () => {
    const w = await mountPage(WITH_TOKENS)
    const badge = rows(w)[0].findAll('.status')[1]
    expect(badge.text()).toBe('network not on this router')
    expect(badge.classes()).toContain('bg-secondary')
  })

  it.each([
    [false, 'bg-warning', 'twin of #0'],
    [true, 'bg-danger', 'disagrees with #0, router: enabled'],
  ])('numbers the rule a twin shares its router rule with (disagrees: %s)', async (disagrees, colour, words) => {
    const twin = { state: 'twin', of: 'n1', disagrees, router_disabled: false }
    const w = await mountPage({ ...WITH_TOKENS, status: { ...WITH_TOKENS.status, n2: { ccr: { state: 'unknown' }, ax3: twin } } })
    const badge = rows(w)[1].findAll('.status')[1]
    expect(badge.text()).toBe(words)
    expect(badge.classes()).toContain(colour)
  })

  it('numbers the other twin as its row shows it while the order is unsaved', async () => {
    const w = await mountPage(WITH_TOKENS)
    await rows(w)[0].find('.grip').trigger('keydown', { key: 'ArrowDown' })
    expect(rows(w)[1].find('.rule-sub').text()).toContain('#1')
    expect(rows(w)[0].findAll('.status')[1].text()).toBe('twin of #1')
  })

  it('names the network in a problem description and in the delete question', async () => {
    const finding = { ...F_SHADOWED, description: 'any MAC on @1 (reject) is never used' }
    const w = await mountPage(WITH_TOKENS, [finding])
    expect(w.find('.finding .description').text()).toBe('any MAC on Guests (reject) is never used')
    const ask = vi.spyOn(window, 'confirm').mockReturnValue(false)
    await rows(w)[0].find('.remove').trigger('click')
    expect(ask).toHaveBeenCalledWith('Delete AA:AA on Guests (reject) from the master list and all routers?')
    ask.mockRestore()
  })
})

describe('ACLPage without routers', () => {
  const rule = { id: 'm1', mac: 'AA:AA', interface: 'private', action: 'accept', comment: 'phone', disabled: false }
  const master = devices => ({ initialised: true, rules: [rule], devices, status: { m1: Object.fromEntries(devices.map(d => [d, { state: 'in_sync' }])) }, extra: {}, order_drift: {}, errors: {} })
  const finding = { id: 'f1', type: 'contradiction', device: null, rule, description: 'x', options: [{ id: 'remove_from_master', label: 'Remove' }], default: null }

  it('disables every plan, and follows master_update', async () => {
    axios.get.mockImplementation(url => Promise.resolve({ data: url === '/api/master' ? master([]) : { findings: [finding], safe: 1 } }))
    const w = mount(ACLPage, { global: { stubs: { RouterLink: RouterLinkStub, MacCheck: true } } })
    await flushPromises()
    const plans = () => ['.reorder', '.sync', '.fix-all', '.option'].map(s => w.find(s).element.disabled)
    expect(plans()).toEqual([true, true, true, true])
    const socket = io.mock.results.at(-1).value
    socket.handlers.master_update(master(['router-1']))
    await flushPromises()
    expect(routers.none).toBe(false)
    expect(plans()).toEqual([false, false, false, false])
    socket.handlers.master_update(master([]))
    await flushPromises()
    expect(routers.none).toBe(true)
  })

  it('disables applying an order', async () => {
    const two = { ...master([]), rules: [rule, { ...rule, id: 'm2', mac: 'BB:BB' }], status: { m1: {}, m2: {} } }
    axios.get.mockImplementation(url => Promise.resolve({ data: url === '/api/master' ? two : { findings: [], safe: 0 } }))
    const w = mount(ACLPage, { global: { stubs: { RouterLink: RouterLinkStub, MacCheck: true } } })
    await flushPromises()
    await w.find('.grip').trigger('keydown.down')
    expect(w.find('.apply-order').element.disabled).toBe(true)
    expect(w.find('.discard-order').element.disabled).toBe(false)
  })
})

describe('ACLPage banner state', () => {
  it('takes the router list from the loaded master', async () => {
    routers.none = true
    axios.get.mockImplementation(url => Promise.resolve({ data: url === '/api/master' ? { initialised: false, rules: [], devices: ['router-1'], status: {}, extra: {}, order_drift: {}, errors: {} } : { findings: [], safe: 0 } }))
    mount(ACLPage, { global: { stubs: { RouterLink: RouterLinkStub, MacCheck: true } } })
    await flushPromises()
    expect(routers.none).toBe(false)
  })
})
