import { describe, it, expect, beforeEach } from 'vitest'
import { mount, flushPromises, RouterLinkStub } from '@vue/test-utils'
import axios from 'axios'
import HistoryPage from '@/HistoryPage.vue'
import PlanDialog from '@/PlanDialog.vue'
import DiffLines from '@/DiffLines.vue'

const S1 = { id: 'id1', time: '2026-01-02T03:04:05+01:00', trigger: { action: 'disable_rule', summary: 'disable r1 *1' }, counts: { r1: 2, r2: null }, master: 3 }
const S2 = { id: 'id2', time: '2026-01-01T00:00:00+01:00', trigger: { action: 'master_import', summary: 'import' }, counts: { r1: 1, r2: 1 }, master: null }
const RULE = { id: '*1', mac: '02:00:00:00:00:01', interface: 'private', action: 'accept', comment: 'phone', disabled: false }
const ANON = { id: '*2', mac: '', interface: '', action: 'reject', comment: '', disabled: true }
const SNAPSHOT = { ...S1, devices: { r1: [RULE, ANON], r2: { error: 'router error' } }, master: { version: 1, rules: [RULE] } }
const NODIFF = { added: [], removed: [], changed: [], order_changed: false }
const DIFF = {
  id: 'id1',
  devices: [
    { device: 'r1', added: [ANON], removed: [RULE], changed: [{ rule: RULE, fields: { comment: { old: 'phone', new: 'tv' } } }], order_changed: true },
    { device: 'r2', error: 'router error' },
    { device: 'old', warning: 'no longer configured' },
    { device: 'r3', ...NODIFF },
  ],
  master: NODIFF,
}
const PREVIEW = { state: 'p1', master_changes: [], verdict_changes: [], warnings: [], devices: [{ device: 'r1', ops: [{ cmd: 'c1' }], verdict_changes: [] }] }
const PREVIEW2 = { ...PREVIEW, devices: [...PREVIEW.devices, { device: 'r2', ops: [], verdict_changes: [] }] }
const S3 = { id: 'id3', time: '2026-01-03T00:00:00+01:00', trigger: { action: 'x', summary: 'x' }, counts: { r1: 2, old: 0 }, master: 3 }
const shown = iso => new Date(iso).toLocaleString()

function serve(items = [S1, S2], total = items.length) {
  axios.get.mockImplementation(url => {
    if (url === '/api/history') return Promise.resolve({ data: items, headers: { 'x-total-count': String(total) } })
    if (url.endsWith('/diff')) return Promise.resolve({ data: DIFF })
    return Promise.resolve({ data: SNAPSHOT })
  })
}

async function mountPage(items, total, attach = false) {
  serve(items, total)
  const w = mount(HistoryPage, { attachTo: attach ? document.body : undefined, global: { stubs: { RouterLink: RouterLinkStub }, components: {} } })
  await flushPromises()
  return w
}

const text = (w, sel) => w.find(sel).text().replace(/\s+/g, ' ')

describe('HistoryPage list', () => {
  it('lists time, change and per-device counts, newest first', async () => {
    const w = await mountPage()
    expect(axios.get).toHaveBeenCalledWith('/api/history', { params: { limit: 50, offset: 0 } })
    const rows = w.findAll('.history-table tbody tr')
    expect(rows.map(r => [r.findAll('td')[0].text(), r.findAll('td')[1].text(), r.findAll('.count').map(c => c.text())])).toEqual([
      [shown(S1.time), 'disable r1 *1', ['r1: 2', 'r2: unreadable', 'master: 3']],
      [shown(S2.time), 'import', ['r1: 1', 'r2: 1', 'master: none']],
    ])
    expect(text(w, '.range')).toBe('1–2 of 2')
    expect(w.find('.history-table').text()).not.toContain('T03:04:05')
  })

  it('says so when there are no snapshots', async () => {
    const w = await mountPage([], 0)
    expect(w.find('.empty').exists()).toBe(true)
    expect(text(w, '.range')).toBe('0–0 of 0')
  })

  it('pages with Older and Newer', async () => {
    const w = await mountPage([S1], 120)
    expect(w.find('.prev').attributes('disabled')).toBeDefined()
    await w.find('.next').trigger('click')
    await flushPromises()
    expect(axios.get).toHaveBeenLastCalledWith('/api/history', { params: { limit: 50, offset: 50 } })
    expect(text(w, '.range')).toBe('51–51 of 120')
    expect(w.find('.next').attributes('disabled')).toBeUndefined()
    await w.find('.next').trigger('click')
    await flushPromises()
    expect(axios.get).toHaveBeenLastCalledWith('/api/history', { params: { limit: 50, offset: 100 } })
    expect(w.find('.next').attributes('disabled')).toBeDefined()
    await w.find('.prev').trigger('click')
    await flushPromises()
    expect(axios.get).toHaveBeenLastCalledWith('/api/history', { params: { limit: 50, offset: 50 } })
  })

  it('has no Older page when the total is an exact multiple of the page size', async () => {
    const w = await mountPage([S1], 100)
    expect(w.find('.next').attributes('disabled')).toBeUndefined()
    await w.find('.next').trigger('click')
    await flushPromises()
    expect(text(w, '.range')).toBe('51–51 of 100')
    expect(w.find('.next').attributes('disabled')).toBeDefined()
  })

  it('shows a failed load as an error', async () => {
    axios.get.mockRejectedValueOnce({ response: { data: { error: 'boom' } } })
    const w = mount(HistoryPage, { global: { stubs: { RouterLink: RouterLinkStub } } })
    await flushPromises()
    expect(text(w, '.error')).toBe('boom')
  })
})

describe('HistoryPage view', () => {
  beforeEach(() => Element.prototype.scrollIntoView.mockClear())

  async function view(items) {
    const w = await mountPage(items, undefined, true)
    await w.find('.view').trigger('click')
    await flushPromises()
    return w
  }

  it('shows the diff against now and the snapshot rules', async () => {
    const w = await view()
    expect(axios.get).toHaveBeenCalledWith('/api/history/id1')
    expect(axios.get).toHaveBeenCalledWith('/api/history/id1/diff')
    const [r1, r2, gone, r3] = w.findAll('.diff-device')
    expect(r1.find('.added').text()).toContain('+ any MAC, any interface, reject, disabled (there now, not then)')
    expect(r1.find('.removed').text()).toContain('- phone (02:00:00:00:00:01, private, accept) (there then, gone now)')
    expect(r1.find('.changed').text()).toContain('comment "phone" → "tv"')
    expect(r1.find('.order-changed').exists()).toBe(true)
    expect(r2.find('.diff-note').text()).toBe('router error')
    expect(gone.find('.diff-note').text()).toBe('no longer configured')
    expect(r3.find('.same').text()).toBe('no differences')
    expect(w.find('.diff-master .same').exists()).toBe(true)
    expect(w.find('.no-master').exists()).toBe(false)
    expect(w.findAll('.snapshot-device summary').map(s => s.text())).toEqual(['r1 (2)', 'r2 (unreadable)'])
    expect(w.findAll('.snapshot-device li').map(li => li.text())).toHaveLength(2)
    expect(text(w, '.snapshot-master summary')).toBe('master list (1)')
    expect(w.find('tr.table-active td').text()).toBe(shown(S1.time))
    expect(w.find('.viewed h4').text()).toContain(shown(S1.time))
  })

  it('scrolls the heading of the panel into view and focuses it, also when another snapshot is viewed', async () => {
    const w = await view()
    const heading = () => w.find('.viewed h4').element
    expect(Element.prototype.scrollIntoView.mock.contexts).toEqual([heading()])
    expect(Element.prototype.scrollIntoView).toHaveBeenCalledWith({ block: 'start' })
    expect(heading().getAttribute('tabindex')).toBe('-1')
    expect(document.activeElement).toBe(heading())
    document.activeElement.blur()
    await w.findAll('.view')[1].trigger('click')
    await flushPromises()
    expect(Element.prototype.scrollIntoView).toHaveBeenCalledTimes(2)
    expect(Element.prototype.scrollIntoView.mock.contexts[1]).toBe(heading())
    expect(document.activeElement).toBe(heading())
    w.unmount()
  })

  it('says when the snapshot has no master', async () => {
    axios.get.mockImplementation(url => Promise.resolve(
      url === '/api/history' ? { data: [S2], headers: { 'x-total-count': '1' } }
        : url.endsWith('/diff') ? { data: { id: 'id2', devices: [], master: null } }
          : { data: { ...SNAPSHOT, master: null } }))
    const w = mount(HistoryPage, { global: { stubs: { RouterLink: RouterLinkStub } } })
    await flushPromises()
    await w.find('.view').trigger('click')
    await flushPromises()
    expect(w.find('.no-master').exists()).toBe(true)
    expect(w.find('.diff-master').exists()).toBe(false)
    expect(w.find('.snapshot-master').exists()).toBe(false)
  })

  it('leaving the page while a snapshot loads is harmless', async () => {
    const w = await mountPage()
    const loading = w.vm.view(S1)
    w.unmount()
    await expect(loading).resolves.toBeUndefined()
  })

  it('leaving the page while a view fails is harmless', async () => {
    const w = await mountPage()
    axios.get.mockRejectedValueOnce({ response: { data: { error: 'late' } } })
    const loading = w.vm.view(S1)
    w.unmount()
    await expect(loading).resolves.toBeUndefined()
  })

  it('shows a failed Older/Newer load as an error in view and focused', async () => {
    const w = await mountPage([S1], 120, true)
    axios.get.mockRejectedValueOnce({ response: { data: { error: 'list failed' } } })
    await w.find('.next').trigger('click')
    await flushPromises()
    expect(text(w, '.error')).toBe('list failed')
    expect(Element.prototype.scrollIntoView.mock.contexts).toEqual([w.find('.error').element])
    expect(document.activeElement).toBe(w.find('.error').element)
    w.unmount()
  })

  it('a good Older/Newer load clears the error of an earlier failed one', async () => {
    const w = await mountPage([S1], 120)
    axios.get.mockRejectedValueOnce({ response: { data: { error: 'list failed' } } })
    await w.find('.next').trigger('click')
    await flushPromises()
    expect(w.find('.error').exists()).toBe(true)
    await w.find('.next').trigger('click')
    await flushPromises()
    expect(w.find('.error').exists()).toBe(false)
  })

  it('a good Newer load clears the error of an earlier failed one', async () => {
    const w = await mountPage([S1], 120)
    await w.find('.next').trigger('click')
    await flushPromises()
    axios.get.mockRejectedValueOnce({ response: { data: { error: 'list failed' } } })
    await w.find('.prev').trigger('click')
    await flushPromises()
    expect(w.find('.error').exists()).toBe(true)
    await w.find('.prev').trigger('click')
    await flushPromises()
    expect(w.find('.error').exists()).toBe(false)
  })

  it('a failed Older/Newer load twice shows the error again', async () => {
    const w = await mountPage([S1], 120, true)
    axios.get.mockRejectedValue({ response: { data: { error: 'list failed' } } })
    await w.find('.next').trigger('click')
    await flushPromises()
    document.activeElement.blur()
    Element.prototype.scrollIntoView.mockClear()
    await w.find('.next').trigger('click')
    await flushPromises()
    expect(document.activeElement).toBe(w.find('.error').element)
    expect(Element.prototype.scrollIntoView).toHaveBeenCalledTimes(1)
    w.unmount()
  })

  it('shows a failed view as an error', async () => {
    const w = await mountPage(undefined, undefined, true)
    axios.get.mockRejectedValueOnce({ response: { data: { error: 'snapshot not found' } } })
    await w.find('.view').trigger('click')
    await flushPromises()
    expect(document.activeElement).toBe(w.find('.error').element)
    expect(text(w, '.error')).toBe('snapshot not found')
    expect(Element.prototype.scrollIntoView.mock.contexts).toEqual([w.find('.error').element])
    expect(Element.prototype.scrollIntoView).toHaveBeenCalledWith({ block: 'nearest' })
    w.unmount()
  })
})

describe('HistoryPage rollback', () => {
  beforeEach(() => Element.prototype.scrollIntoView.mockClear())

  async function open(preview = PREVIEW, item = 0, items, attach = false) {
    const w = await mountPage(items, undefined, attach)
    axios.post.mockResolvedValueOnce({ data: preview })
    await w.findAll('.rollback')[item].trigger('click')
    await flushPromises()
    return w
  }

  it('previews with dry_run without a device list and offers the devices of the preview', async () => {
    const w = await open()
    expect(axios.post.mock.calls).toStrictEqual([['/api/history/id1/rollback', { dry_run: true, restore_master: true }]])
    expect(w.findComponent(PlanDialog).props('title')).toBe(`Roll back to ${shown(S1.time)}`)
    expect(w.findAll('.pick-device').map(c => c.element.value)).toEqual(['r1'])
    expect(w.find('.restore-master').element.checked).toBe(true)
    expect(text(w, '.unmodelled')).toContain('Other rule properties are not')
  })

  it('offers only the devices the backend previews, not a snapshot device that is gone', async () => {
    const warnings = [{ device: 'old', warning: 'no longer configured' }]
    const w = await open({ ...PREVIEW, warnings }, 0, [S3])
    expect(axios.post.mock.calls[0][1]).toStrictEqual({ dry_run: true, restore_master: true })
    expect(w.findAll('.pick-device').map(c => c.element.value)).toEqual(['r1'])
    expect(w.findAll('.warnings li').map(li => li.text())).toEqual(['old: no longer configured'])
    axios.post.mockResolvedValueOnce({ data: { ...PREVIEW, state: 'p2' } })
    await w.find('.restore-master').setValue(false)
    await flushPromises()
    expect(axios.post.mock.calls.at(-1)[1]).toStrictEqual({ dry_run: true, devices: ['r1'], restore_master: false })
  })

  it('cannot untick the last device and offers no master toggle when the snapshot has none', async () => {
    const w = await open(PREVIEW2, 1)
    expect(w.findAll('.pick-device').map(c => c.attributes('disabled'))).toEqual([undefined, undefined])
    expect(w.find('.restore-master').element.checked).toBe(false)
    expect(w.find('.restore-master').attributes('disabled')).toBeDefined()
    expect(axios.post.mock.calls[0][1]).toStrictEqual({ dry_run: true, restore_master: false })
    expect(w.text()).toContain('the snapshot has none; the current one is kept, even if a rollback created it')
  })

  it('asks for a new preview when a device or the master toggle changes', async () => {
    const w = await open(PREVIEW2, 1)
    axios.post.mockResolvedValueOnce({ data: { ...PREVIEW, state: 'p2' } })
    await w.findAll('.pick-device')[1].setValue(false)
    await flushPromises()
    expect(axios.post.mock.calls.at(-1)).toEqual(['/api/history/id2/rollback', { dry_run: true, devices: ['r1'], restore_master: false }])
    expect(w.findComponent(PlanDialog).props('preview').state).toBe('p2')
    expect(w.findAll('.pick-device')[0].attributes('disabled')).toBeDefined()
    expect(w.findAll('.pick-device').map(c => c.element.value)).toEqual(['r1', 'r2'])
    expect(w.findAll('.pick-device')[1].element.checked).toBe(false)
  })

  it('cannot untick the only readable device', async () => {
    const w = await open()
    expect(w.find('.pick-device').attributes('disabled')).toBeDefined()
  })

  it('re-previews when the master toggle changes', async () => {
    const w = await open()
    axios.post.mockResolvedValueOnce({ data: { ...PREVIEW, state: 'p2' } })
    await w.find('.restore-master').setValue(false)
    await flushPromises()
    expect(axios.post.mock.calls.at(-1)[1]).toEqual({ dry_run: true, devices: ['r1'], restore_master: false })
  })

  it('shows the warnings of the preview', async () => {
    const w = await open({ ...PREVIEW, warnings: [{ device: 'old', warning: 'no longer configured' }, { device: null, warning: 'snapshot has no master, kept' }] })
    expect(w.findAll('.warnings li').map(li => li.text())).toEqual(['old: no longer configured', 'master: snapshot has no master, kept'])
  })

  it('a failed preview is an error without a dialog', async () => {
    const w = await mountPage()
    axios.post.mockRejectedValueOnce({ response: { data: { error: 'snapshot not found' } } })
    await w.find('.rollback').trigger('click')
    await flushPromises()
    expect(text(w, '.error')).toBe('snapshot not found')
    expect(Element.prototype.scrollIntoView.mock.contexts).toEqual([w.find('.error').element])
    expect(w.findComponent(PlanDialog).exists()).toBe(false)
  })

  it.each([true, false])('confirm sends the state, options and accepted flag (%s), then reloads the list', async (accepted) => {
    const w = await open()
    await w.find('.view').trigger('click')
    await flushPromises()
    expect(w.find('.viewed').exists()).toBe(true)
    axios.post.mockResolvedValueOnce({ data: { success: true } })
    axios.get.mockClear()
    w.findComponent(PlanDialog).vm.$emit('confirm', accepted)
    await flushPromises()
    expect(axios.post.mock.calls.at(-1)).toEqual(['/api/history/id1/rollback', {
      devices: ['r1'], restore_master: true, confirm: true, state: 'p1', accept_verdict_changes: accepted,
    }])
    expect(w.findComponent(PlanDialog).exists()).toBe(false)
    expect(axios.get).toHaveBeenCalledWith('/api/history', { params: { limit: 50, offset: 0 } })
    expect(text(w, '.done')).toBe('Rolled back.')
    expect(w.find('.viewed').exists()).toBe(false)
  })

  it('confirm sends the devices that are ticked now, not the offered ones', async () => {
    const w = await open(PREVIEW2, 1)
    axios.post.mockResolvedValueOnce({ data: { ...PREVIEW, state: 'p2' } })
    await w.findAll('.pick-device')[1].setValue(false)
    await flushPromises()
    axios.post.mockResolvedValueOnce({ data: { success: true } })
    w.findComponent(PlanDialog).vm.$emit('confirm', false)
    await flushPromises()
    expect(axios.post.mock.calls.at(-1)[1].devices).toEqual(['r1'])
  })

  it('a stale 409 swaps in the new preview and needs a fresh review', async () => {
    const w = await open()
    axios.post.mockRejectedValueOnce({ response: { data: { error: 'stale', preview: { ...PREVIEW, state: 'p2' } } } })
    w.findComponent(PlanDialog).vm.$emit('confirm', false)
    await flushPromises()
    const dialog = w.findComponent(PlanDialog)
    expect(dialog.props('preview').state).toBe('p2')
    expect(dialog.find('.notice').text()).toContain('The routers changed since the preview')
    expect(w.find('.error').exists()).toBe(false)
  })

  it('a failed re-preview closes the dialog so the error is not behind it, and focuses the error', async () => {
    const w = await open(PREVIEW2, 1, undefined, true)
    axios.post.mockRejectedValueOnce({ response: { data: { error: 'router error' } } })
    await w.findAll('.pick-device')[1].setValue(false)
    await flushPromises()
    expect(w.findComponent(PlanDialog).exists()).toBe(false)
    expect(text(w, '.error')).toBe('router error')
    expect(Element.prototype.scrollIntoView.mock.contexts).toEqual([w.find('.error').element])
    expect(document.activeElement).toBe(w.find('.error').element)
    w.unmount()
  })

  it.each(['.view', '.next', '.prev'])('%s clears the rolled back message, which the reload kept', async (button) => {
    const w = await open(PREVIEW, 0)
    axios.post.mockResolvedValueOnce({ data: { success: true } })
    serve(undefined, 100)
    w.findComponent(PlanDialog).vm.$emit('confirm', false)
    await flushPromises()
    expect(text(w, '.done')).toBe('Rolled back.')
    if (button === '.prev') {
      // a rollback reloads page one, where Newer is disabled
      w.vm.offset = 50
      await flushPromises()
    }
    await w.find(button).trigger('click')
    await flushPromises()
    expect(w.find('.done').exists()).toBe(false)
  })

  it('a failed apply closes the dialog, names the routers, reloads and leaves the focus on the error', async () => {
    const w = await open(PREVIEW, 0, undefined, true)
    axios.post.mockRejectedValueOnce({ response: { data: { error: 'router error', results: [{ device: 'r1', error: 'router error' }] } } })
    axios.get.mockClear()
    w.findComponent(PlanDialog).vm.$emit('confirm', false)
    await flushPromises()
    expect(w.findComponent(PlanDialog).exists()).toBe(false)
    expect(text(w, '.error')).toContain('r1 (router error)')
    expect(Element.prototype.scrollIntoView.mock.contexts).toEqual([w.find('.error').element])
    expect(axios.get).toHaveBeenCalledWith('/api/history', { params: { limit: 50, offset: 0 } })
    expect(document.activeElement).toBe(w.find('.error').element)
    w.unmount()
  })

  it('a successful apply brings the message into view and focuses it', async () => {
    const w = await open(PREVIEW, 0, undefined, true)
    axios.post.mockResolvedValueOnce({ data: { success: true } })
    w.findComponent(PlanDialog).vm.$emit('confirm', false)
    await flushPromises()
    expect(text(w, '.done')).toBe('Rolled back.')
    expect(Element.prototype.scrollIntoView.mock.contexts).toEqual([w.find('.done').element])
    expect(document.activeElement).toBe(w.find('.done').element)
    w.unmount()
  })

  it('a failed reload after a failed apply keeps the apply error', async () => {
    const w = await open()
    axios.post.mockRejectedValueOnce({ response: { data: { error: 'router error', results: [{ device: 'r1', error: 'router error' }] } } })
    axios.get.mockRejectedValueOnce({ response: { data: { error: 'list failed' } } })
    w.findComponent(PlanDialog).vm.$emit('confirm', false)
    await flushPromises()
    expect(text(w, '.error')).toContain('r1 (router error)')
    expect(text(w, '.error')).not.toContain('list failed')
  })

  it('a failed reload after a successful apply shows its error', async () => {
    const w = await open()
    axios.post.mockResolvedValueOnce({ data: { success: true } })
    axios.get.mockRejectedValueOnce({ response: { data: { error: 'list failed' } } })
    w.findComponent(PlanDialog).vm.$emit('confirm', false)
    await flushPromises()
    expect(text(w, '.error')).toBe('list failed')
  })

  it('clears an earlier success message when a new preview is requested', async () => {
    const w = await open()
    axios.post.mockResolvedValueOnce({ data: { success: true } })
    w.findComponent(PlanDialog).vm.$emit('confirm', false)
    await flushPromises()
    expect(w.find('.done').exists()).toBe(true)
    axios.post.mockResolvedValueOnce({ data: PREVIEW })
    await w.find('.rollback').trigger('click')
    await flushPromises()
    expect(w.find('.done').exists()).toBe(false)
  })

  it('cancel closes without a write', async () => {
    const w = await open()
    w.findComponent(PlanDialog).vm.$emit('cancel')
    await flushPromises()
    expect(w.findComponent(PlanDialog).exists()).toBe(false)
    expect(axios.post).toHaveBeenCalledTimes(1)
  })
})

describe('DiffLines', () => {
  it('shows nothing but "no differences" for an empty diff', () => {
    const w = mount(DiffLines, { props: { diff: NODIFF } })
    expect(w.findAll('li').map(li => li.classes())).toEqual([expect.arrayContaining(['same'])])
  })

  it('does not say "no differences" when only the order differs', () => {
    const w = mount(DiffLines, { props: { diff: { ...NODIFF, order_changed: true } } })
    expect(w.find('.same').exists()).toBe(false)
    expect(w.find('.order-changed').exists()).toBe(true)
  })

  it.each(['added', 'removed', 'changed'])('does not say "no differences" when only %s has entries', (field) => {
    const entry = field === 'changed' ? { rule: RULE, fields: {} } : RULE
    const w = mount(DiffLines, { props: { diff: { ...NODIFF, [field]: [entry] } } })
    expect(w.find('.same').exists()).toBe(false)
  })
})

describe('HistoryPage with no router', () => {
  it('reads the rollback refusal out as a sentence', async () => {
    const w = await mountPage()
    axios.post.mockRejectedValueOnce({ response: { status: 409, data: { error: 'no_devices' } }, message: 'x' })
    await w.findAll('.rollback')[1].trigger('click')
    await flushPromises()
    expect(w.find('.error').text()).toBe('Patyk is not managing any router; check the Configuration page.')
  })
})
