import { describe, it, expect } from 'vitest'
import { mount, flushPromises, RouterLinkStub } from '@vue/test-utils'
import axios from 'axios'
import io from 'socket.io-client'
import RawACL from '@/RawACL.vue'
import { routers } from '@/networks'
import MacCheck from '@/MacCheck.vue'

const RULE = (n, extra = {}) => ({
  device: 'r1', id: `*${n}`, number: n, comment: `c${n}`, mac: 'AA', interface: 'w1',
  action: 'accept', disabled: false, active: true, deactivated_by: null,
  overruled_by: null, redundant_by: null, ...extra,
})

async function mountPage(data = [RULE(1)]) {
  axios.get.mockResolvedValueOnce({ data })
  const w = mount(RawACL, { global: { stubs: { RouterLink: RouterLinkStub, MacCheck: true } } })
  await flushPromises()
  return w
}

const socketOf = () => io.mock.results.at(-1).value
const rowClass = (w, i = 0) => w.findAll('tbody tr')[i].classes()

describe('RawACL', () => {
  it('lists rules from the api', async () => {
    const w = await mountPage([RULE(1), RULE(2)])
    expect(w.findAll('tbody tr')).toHaveLength(2)
  })

  it('survives a failed load', async () => {
    axios.get.mockRejectedValueOnce(new Error('down'))
    const w = mount(RawACL, { global: { stubs: { RouterLink: RouterLinkStub, MacCheck: true } } })
    await flushPromises()
    expect(w.findAll('tbody tr')).toHaveLength(0)
  })

  it('replaces rules on acl_update', async () => {
    const w = await mountPage()
    const socket = socketOf()
    socket.handlers.connect()
    socket.handlers.acl_update([RULE(1), RULE(2), RULE(3)])
    await flushPromises()
    expect(w.findAll('tbody tr')).toHaveLength(3)
  })

  it('toggles an enabled rule via the disable url', async () => {
    const w = await mountPage()
    axios.post.mockResolvedValueOnce({ data: { success: true } })
    await w.find('td button').trigger('click')
    await flushPromises()
    expect(axios.post).toHaveBeenCalledWith('/api/acl/disable', { device: 'r1', id: '*1' })
  })

  it('toggles a disabled rule via the enable url', async () => {
    const w = await mountPage([RULE(1, { disabled: true })])
    axios.post.mockResolvedValueOnce({ data: { success: true } })
    await w.find('td button').trigger('click')
    await flushPromises()
    expect(axios.post).toHaveBeenCalledWith('/api/acl/enable', { device: 'r1', id: '*1' })
    expect(w.find('td button').text()).toBe('Disabled')
  })

  it.each([
    ['server error text', { response: { data: { error: 'router error' } }, message: 'm' }, 'router error'],
    ['response without data', { response: {}, message: 'no data' }, 'no data'],
    ['response data without error', { response: { data: {} }, message: 'no err' }, 'no err'],
    ['no response', { message: 'offline' }, 'offline'],
  ])('shows an error: %s', async (_, err, expected) => {
    const w = await mountPage()
    axios.post.mockRejectedValueOnce(err)
    await w.find('td button').trigger('click')
    await flushPromises()
    expect(w.find('.alert-danger').text()).toBe(expected)
    expect(w.find('td button').attributes('disabled')).toBeUndefined()
  })

  describe('row classes', () => {
    it('inactive rule is a warning', async () => {
      const w = await mountPage([RULE(1, { active: false })])
      expect(rowClass(w)).toContain('table-warning')
    })

    it('enabled MAC-less rule is danger', async () => {
      const w = await mountPage([RULE(1, { mac: '' })])
      expect(rowClass(w)).toContain('table-danger')
    })

    it('fully specified rule is dark', async () => {
      const w = await mountPage()
      expect(rowClass(w)).toContain('table-dark')
    })

    it('partially specified enabled rule is secondary', async () => {
      const w = await mountPage([RULE(1, { interface: '' })])
      expect(rowClass(w)).toContain('table-secondary')
    })

    it('partially specified disabled rule has no colour class', async () => {
      const w = await mountPage([RULE(1, { interface: '', disabled: true })])
      const cls = rowClass(w)
      expect(cls.some(c => c.startsWith('table-'))).toBe(false)
    })
  })

  it('explains deactivated, overruled and redundant rules', async () => {
    const w = await mountPage([
      RULE(1, { active: false, deactivated_by: 0 }),
      RULE(2, { active: false, overruled_by: 0 }),
      RULE(3, { active: false, redundant_by: 0 }),
      RULE(4, { overruled_by: 0 }),
    ])
    const rows = w.findAll('tbody tr')
    expect(rows[0].text()).toContain('Deactivated by: 0')
    expect(rows[1].text()).toContain('Overruled by: 0')
    expect(rows[2].text()).toContain('Redundant by: 0')
    expect(rows[3].text()).not.toContain('Overruled')
  })

  it('double-click toggles full MAC and full comment', async () => {
    const w = await mountPage()
    const macCell = () => w.findAll('tbody td')[3]
    const commentCell = () => w.findAll('tbody td')[2]
    await macCell().trigger('dblclick')
    expect(macCell().classes()).toContain('full-mac')
    await w.find('th.mac-header').trigger('dblclick')
    expect(macCell().classes()).not.toContain('full-mac')
    await commentCell().trigger('dblclick')
    expect(commentCell().classes()).toContain('full-comment')
    await w.find('th.comment-header').trigger('dblclick')
    expect(commentCell().classes()).not.toContain('full-comment')
  })

  it('disconnects the socket on unmount', async () => {
    const w = await mountPage()
    const socket = socketOf()
    w.unmount()
    expect(socket.disconnect).toHaveBeenCalledOnce()
  })

  describe('MAC check highlight', () => {
    const hit = (device, n) => ({ device, verdict: 'accept', rule: { id: `*${n}` } })
    const check = (w, results) => w.findComponent(MacCheck).vm.$emit('result', results)
    const matched = (w) => w.findAll('tbody tr').map(r => r.classes().includes('acl-match'))

    it('highlights the matched row of each device and scrolls to the first', async () => {
      const w = await mountPage([RULE(1), RULE(2), RULE(2, { device: 'r2' })])
      check(w, [hit('r1', 2), hit('r2', 2)])
      await flushPromises()
      expect(matched(w)).toEqual([false, true, true])
      expect(Element.prototype.scrollIntoView).toHaveBeenCalledOnce()
      expect(Element.prototype.scrollIntoView.mock.contexts[0]).toBe(w.findAll('tbody tr')[1].element)
      expect(Element.prototype.scrollIntoView).toHaveBeenCalledWith({ block: 'center' })
    })

    it('moves the highlight on a second check and clears it on an empty result', async () => {
      const w = await mountPage([RULE(1), RULE(2)])
      check(w, [hit('r1', 1)])
      await flushPromises()
      expect(matched(w)).toEqual([true, false])
      check(w, [hit('r1', 2), { device: 'r2', error: 'router error' }, { device: 'r3', verdict: 'default-accept', rule: null }])
      await flushPromises()
      expect(matched(w)).toEqual([false, true])
      check(w, [])
      await flushPromises()
      expect(matched(w)).toEqual([false, false])
    })

    it('hands the rules to the check so it can re-run on every ACL change', async () => {
      const w = await mountPage([RULE(1)])
      const before = w.findComponent(MacCheck).props('refresh')
      expect(before).toHaveLength(1)
      socketOf().handlers.acl_update([RULE(1), RULE(2)])
      await flushPromises()
      expect(w.findComponent(MacCheck).props('refresh')).toHaveLength(2)
    })

    it('does not scroll when nothing matched', async () => {
      const w = await mountPage([RULE(1)])
      check(w, [])
      await flushPromises()
      expect(Element.prototype.scrollIntoView).not.toHaveBeenCalled()
    })

    it('drops a highlight when an update removes the row but keeps surviving ones', async () => {
      const w = await mountPage([RULE(1), RULE(2)])
      check(w, [hit('r1', 1), hit('r1', 2)])
      await flushPromises()
      socketOf().handlers.acl_update([RULE(2), RULE(3)])
      await flushPromises()
      expect(matched(w)).toEqual([true, false])
      socketOf().handlers.acl_update([RULE(1), RULE(2)])
      await flushPromises()
      expect(matched(w)).toEqual([false, true])
    })
  })
})

describe('RawACL and the router list', () => {
  it('notes from master_update that there is no router', async () => {
    await mountPage()
    socketOf().handlers.master_update({ devices: [] })
    expect(routers.none).toBe(true)
    socketOf().handlers.master_update({ devices: ['router-1'] })
    expect(routers.none).toBe(false)
  })
})
