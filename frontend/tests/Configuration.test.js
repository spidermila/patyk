import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises, enableAutoUnmount, RouterLinkStub } from '@vue/test-utils'
import axios from 'axios'
import Configuration from '@/Configuration.vue'
import PlanDialog from '@/PlanDialog.vue'

enableAutoUnmount(afterEach)

const R1 = { name: 'router-1', address: '192.0.2.1', port: null, username: null, type: 'capsman' }
const R2 = { name: 'router-2', address: '192.0.2.2', port: 2222, username: 'patyk', type: 'wifi' }
const GLOBAL = { log_dir: '/logs', username: 'admin', port: 8022 }
const CONTACTING = 'Checking the values. Contacting the router can take up to a minute.'
const NETWORKS = { networks: [], devices: [] }

let config // what GET /api/configuration answers: a body, or an Error

beforeEach(() => {
  config = { global: GLOBAL, devices: [R1, R2] }
  axios.get.mockReset()
  axios.post.mockReset()
  axios.get.mockImplementation(url => {
    if (url === '/api/networks') return Promise.resolve({ data: NETWORKS })
    return config instanceof Error ? Promise.reject(config) : Promise.resolve({ data: config })
  })
})

const refusal = (status, data) => Object.assign(new Error(`status ${status}`), { response: { status, data } })
const answer = data => axios.post.mockResolvedValueOnce({ data })
const refuse = (status, data) => axios.post.mockRejectedValueOnce(refusal(status, data))
const saved = (name, extra = {}) => answer({ success: true, device: { name }, loaded: true, ...extra })

async function mountPage() {
  const w = mount(Configuration, { attachTo: document.body, global: { stubs: { RouterLink: RouterLinkStub } } })
  await flushPromises()
  return w
}

const rows = w => w.findAll('tbody tr').map(tr => tr.findAll('td').slice(0, 5).map(td => td.text()))
const gets = url => axios.get.mock.calls.filter(c => c[0] === url).length
const focused = () => document.activeElement
const field = (w, id) => w.find(`#device-${id}`)
const status = w => w.find('.form-status').text()

async function openAdd(w) {
  await w.find('.add-device').trigger('click')
  await flushPromises()
}
async function openEdit(w, i) {
  await w.findAll('.edit')[i].trigger('click')
  await flushPromises()
}
async function fill(w, values) {
  for (const [id, value] of Object.entries(values)) await field(w, id).setValue(value)
}
async function test(w) {
  await w.find('.test').trigger('click')
  await flushPromises()
}
async function save(w) {
  await w.find('.device-form').trigger('submit')
  await flushPromises()
}

describe('Configuration list', () => {
  it('shows global settings, devices and their actions', async () => {
    const w = await mountPage()
    expect(w.text()).toContain('/logs')
    expect(rows(w)).toEqual([
      ['router-1', '192.0.2.1', 'Legacy CAPsMAN', '8022 (global)', 'admin (global)'],
      ['router-2', '192.0.2.2', 'wifi package', '2222', 'patyk'],
    ])
    expect(w.findAll('tbody button').map(b => b.attributes('aria-label'))).toEqual(['Edit router-1', 'Remove router-1', 'Edit router-2', 'Remove router-2'])
    expect(w.find('.no-devices').exists()).toBe(false)
  })

  it('names the default port and a device Patyk skips', async () => {
    config = { global: { log_dir: '/logs', username: null, port: null }, devices: [R1] }
    const w = await mountPage()
    expect(rows(w)[0].slice(3)).toEqual(['22 (default)', 'not set: Patyk skips this device'])
  })

  it('says there are no devices', async () => {
    config = { global: GLOBAL, devices: [] }
    const w = await mountPage()
    expect(w.find('.no-devices').text()).toBe('No devices yet.')
    expect(w.find('table').exists()).toBe(false)
    expect(w.find('.add-device').exists()).toBe(true)
  })

  it('reports a failed first load without claiming there are no devices', async () => {
    config = new Error('down')
    const w = await mountPage()
    expect(w.find('.load-error').attributes('role')).toBe('alert')
    expect(w.find('.load-error').text()).toBe('Loading the configuration failed: down.')
    expect(w.text()).not.toContain('No devices')
    expect(w.find('.add-device').exists()).toBe(false)
    expect(console.error).toHaveBeenCalled()
  })
})

describe('Configuration form', () => {
  it('opens empty for an add, with the note, the hints and the focus on the name', async () => {
    const w = await mountPage()
    await openAdd(w)
    expect(w.find('h3').text()).toBe('Add device')
    expect(w.find('.note').text()).toBe('Adding a device writes nothing to it. After that, master edits and Sync will write to this router.')
    expect(['name', 'address', 'port', 'username', 'type'].map(id => field(w, id).element.value)).toEqual(['', '', '', '', ''])
    expect(field(w, 'type').find('option').text()).toBe('Choose a type')
    expect(field(w, 'port').attributes()).toMatchObject({ inputmode: 'numeric', placeholder: '8022', 'aria-describedby': 'hint-port' })
    expect(field(w, 'username').attributes('placeholder')).toBe('admin')
    expect(w.find('#hint-port').text()).toBe('Empty uses the global value')
    expect(w.find('#hint-username').text()).toBe('Empty uses the global value')
    expect(focused()).toBe(field(w, 'name').element)
    expect(w.findAll('label').map(l => l.attributes('for'))).toEqual(['device-name', 'device-address', 'device-port', 'device-username', 'device-type'])
    await w.find('.cancel-form').trigger('click')
    await flushPromises()
    expect(w.find('.device-form').exists()).toBe(false)
    expect(focused()).toBe(w.find('.add-device').element)
  })

  it('says what empty means without global values', async () => {
    config = { global: { log_dir: '', username: null, port: null }, devices: [] }
    const w = await mountPage()
    await openAdd(w)
    expect(w.find('#hint-port').text()).toBe('Empty uses 22')
    expect(w.find('#hint-username').text()).toBe('Required: no global username is set')
    expect(field(w, 'port').attributes('placeholder')).toBe('22')
    expect(field(w, 'username').attributes('placeholder')).toBeUndefined()
  })

  it('opens filled for an edit and gives the focus back to its button', async () => {
    const w = await mountPage()
    await openEdit(w, 1)
    expect(w.find('h3').text()).toBe('Edit router-2')
    expect(w.find('.note').text()).toBe('A new address, port, username or type is treated as the same router. For different hardware, remove the device and add it again.')
    expect(['name', 'address', 'port', 'username', 'type'].map(id => field(w, id).element.value)).toEqual(['router-2', '192.0.2.2', '2222', 'patyk', 'wifi'])
    await w.find('.cancel-form').trigger('click')
    await flushPromises()
    expect(focused()).toBe(w.findAll('.edit')[1].element)
  })

  it('focuses Add on cancel when the row that opened the form is gone', async () => {
    const w = await mountPage()
    await openEdit(w, 1)
    config = { global: GLOBAL, devices: [] }
    await w.findAll('.remove')[0].trigger('click')
    answer({ success: true })
    await w.find('.plan-dialog .confirm').trigger('click')
    await flushPromises()
    await w.find('.cancel-form').trigger('click')
    await flushPromises()
    expect(focused()).toBe(w.find('.add-device').element)
  })

  it('tests a new device without its name, converts empty and numeric values and waits visibly', async () => {
    const w = await mountPage()
    await openAdd(w)
    await fill(w, { name: 'router-3', address: '192.0.2.3', port: ' 2200 ', type: 'wifi' })
    let done
    axios.post.mockReturnValueOnce(new Promise(resolve => { done = resolve }))
    await w.find('.test').trigger('click')
    expect(axios.post).toHaveBeenCalledWith('/api/devices/test', { address: '192.0.2.3', port: 2200, username: null, type: 'wifi' })
    expect(status(w)).toBe(CONTACTING)
    expect(w.find('.form-status').attributes('role')).toBe('status')
    expect(w.find('.test').text()).toBe('Testing…')
    expect(w.find('fieldset').element.disabled).toBe(true)
    expect([...w.findAll('tbody button'), w.find('.add-device')].every(b => b.element.disabled)).toBe(true)
    done({ data: { success: true, result: 'ok', rules: 12 } })
    await flushPromises()
    expect(status(w)).toBe('Connection works: 12 rules read.')
    expect(w.find('fieldset').element.disabled).toBe(false)
    expect(focused()).toBe(w.find('.test').element)
    // the result was about the old values
    await fill(w, { address: '192.0.2.4' })
    expect(status(w)).toBe('')
  })

  it('tests an edit under the stored name and counts one rule', async () => {
    const w = await mountPage()
    await openEdit(w, 0)
    await fill(w, { name: 'router-9', port: 'x', username: 'u' })
    answer({ success: true, result: 'ok', rules: 1 })
    await test(w)
    expect(axios.post).toHaveBeenCalledWith('/api/devices/test', { device: 'router-1', address: '192.0.2.1', port: 'x', username: 'u', type: 'capsman' })
    expect(status(w)).toBe('Connection works: 1 rule read.')
  })

  it.each([
    ['unreachable', 'No answer. Check the address and port'],
    ['auth_failed', 'The router refused the login.'],
    ['host_key_rejected', 'add it to config/known_hosts by hand'],
    ['read_failed', 'Logged in, but this type of access list could not be read.'],
    ['error', 'The test failed inside Patyk.'],
    ['surprise', 'surprise'],
  ])('announces the %s result of a test, again on a repeat', async (result, text) => {
    const w = await mountPage()
    await openEdit(w, 0)
    answer({ success: false, result })
    await test(w)
    const first = w.find('.test-error')
    expect(first.attributes('role')).toBe('alert')
    expect(first.text()).toContain(text)
    expect(status(w)).toBe('')
    let done
    axios.post.mockReturnValueOnce(new Promise(resolve => { done = resolve }))
    await w.find('.test').trigger('click')
    expect(w.find('.test-error').exists()).toBe(false)
    done({ data: { success: false, result } })
    await flushPromises()
    expect(w.find('.test-error').text()).toContain(text)
  })

  it('says a test request that got no answer failed', async () => {
    const w = await mountPage()
    await openEdit(w, 0)
    axios.post.mockRejectedValueOnce(new Error('Network Error'))
    await test(w)
    expect(w.find('.form-error').text()).toBe('The test request failed: Network Error.')
    expect(focused()).toBe(w.find('.form-error').element)
    expect(gets('/api/configuration')).toBe(1)
  })

  it.each([
    [400, 'address must be an IPv4 or IPv6 address or a host name', 'address', 'address must be an IPv4 or IPv6 address or a host name'],
    [400, 'type must be capsman or wifi', 'type', 'Choose a type.'],
    [409, 'name_taken', 'name', 'Another device already has this name.'],
    [409, 'address_taken', 'address', 'Another device already uses this address and port.'],
    [409, 'name_in_history', 'name', 'History has snapshots of another router with this name. Choose a different name.'],
    [400, 'port must be a whole number from 1 to 65535', 'port', 'port must be a whole number from 1 to 65535'],
  ])('puts a %i %s at its field and focuses it', async (code, error, id, text) => {
    const w = await mountPage()
    await openEdit(w, 0)
    refuse(code, { success: false, error, field: id })
    await save(w)
    expect(w.find(`#error-${id}`).text()).toBe(text)
    expect(field(w, id).attributes('aria-invalid')).toBe('true')
    expect(field(w, id).attributes('aria-describedby')).toContain(`error-${id}`)
    expect(focused()).toBe(field(w, id).element)
    expect(w.find('.form-error').exists()).toBe(false)
    await fill(w, { username: 'other' })
    expect(w.find(`#error-${id}`).exists()).toBe(false)
    expect(field(w, id).attributes('aria-invalid')).toBeUndefined()
  })

  it('adds a device, reloads, and reports it', async () => {
    const w = await mountPage()
    await openAdd(w)
    await fill(w, { name: 'router-3', address: '192.0.2.3', type: 'capsman' })
    let done
    axios.post.mockReturnValueOnce(new Promise(resolve => { done = resolve }))
    config = { global: GLOBAL, devices: [R1, R2, { ...R1, name: 'router-3' }] }
    await w.find('.device-form').trigger('submit')
    expect(status(w)).toBe(CONTACTING)
    expect(w.find('.save').text()).toBe('Saving…')
    done({ data: { success: true, device: { name: 'router-3' }, loaded: true, in_history: false } })
    await flushPromises()
    expect(axios.post).toHaveBeenCalledWith('/api/devices', { name: 'router-3', address: '192.0.2.3', port: null, username: null, type: 'capsman' })
    expect(w.find('.device-form').exists()).toBe(false)
    expect(w.find('.done').text()).toBe('router-3 added.')
    expect(focused()).toBe(w.find('.done').element)
    expect(status(w)).toBe('')
    expect(rows(w)).toHaveLength(3)
    expect(gets('/api/networks')).toBe(1)
    await openAdd(w)
    expect(w.find('.done').exists()).toBe(false)
  })

  it('says when the data was not read and when history knows the name', async () => {
    const w = await mountPage()
    await openAdd(w)
    saved('router-3', { loaded: false, in_history: true })
    await save(w)
    expect(w.find('.done').text()).toBe('router-3 added. Reading its data failed; use Refresh on the Networks page. History has snapshots of a router with this name; rolling back to one would write to this router.')
  })

  it.each([
    [{ name: 'router-9' }, 'Saving…'],
    [{}, 'Saving…'],
    [{ port: '23' }, CONTACTING],
    [{ address: '192.0.2.9' }, CONTACTING],
    [{ username: 'x' }, CONTACTING],
    [{ type: 'wifi' }, CONTACTING],
  ])('saves an edit %o and says what it waits for', async (values, waiting) => {
    const w = await mountPage()
    await openEdit(w, 0)
    await fill(w, values)
    let done
    axios.post.mockReturnValueOnce(new Promise(resolve => { done = resolve }))
    await w.find('.device-form').trigger('submit')
    expect(status(w)).toBe(waiting)
    done({ data: { success: true, device: { name: 'router-1' }, loaded: true } })
    await flushPromises()
    expect(axios.post.mock.calls[0][0]).toBe('/api/devices/update')
    expect(axios.post.mock.calls[0][1].device).toBe('router-1')
    expect(w.find('.done').text()).toBe('router-1 saved.')
  })

  it.each([
    ['unreachable', 'Nothing was saved. No answer. Check the address and port, and that SSH is enabled on the router.'],
    ['storage error', 'Nothing was saved: the database write failed.'],
  ])('keeps the values after a 502 %s', async (error, text) => {
    const w = await mountPage()
    await openAdd(w)
    await fill(w, { name: 'router-3' })
    refuse(502, { success: false, error })
    await save(w)
    expect(w.find('.form-error').text()).toBe(text)
    expect(focused()).toBe(w.find('.form-error').element)
    expect(field(w, 'name').element.value).toBe('router-3')
    expect(gets('/api/configuration')).toBe(1)
  })

  it.each([
    ['no answer', new Error('Network Error'), 'Network Error'],
    ['a server error page', refusal(500, '<h1>Internal Server Error</h1>'), 'status 500'],
    ['a proxy timeout', refusal(504, '<h1>Gateway Timeout</h1>'), 'status 504'],
  ])('reloads the list when a save gets %s', async (_, error, message) => {
    const w = await mountPage()
    await openAdd(w)
    axios.post.mockRejectedValueOnce(error)
    await save(w)
    expect(w.find('.form-error').text()).toBe(`The request to Patyk failed: ${message}. Check the device list before trying again.`)
    expect(gets('/api/configuration')).toBe(2)
    expect(w.find('.device-form').exists()).toBe(true)
  })

  it('keeps the success message and says the list may be out of date when the reload fails', async () => {
    const w = await mountPage()
    await openAdd(w)
    saved('router-3')
    config = new Error('down')
    await save(w)
    expect(w.find('.done').text()).toBe('router-3 added.')
    expect(w.find('.load-error').text()).toBe('Reloading the configuration failed; the list may be out of date: down.')
    expect(rows(w)).toHaveLength(2)
    // recovered by the next change
    config = { global: GLOBAL, devices: [R1] }
    await openEdit(w, 0)
    saved('router-1')
    await save(w)
    expect(w.find('.load-error').exists()).toBe(false)
  })

  it('logs a failed reload of the shared names', async () => {
    const w = await mountPage()
    await openAdd(w)
    axios.get.mockImplementation(url => (url === '/api/networks' ? Promise.reject(new Error('down')) : Promise.resolve({ data: config })))
    saved('router-3')
    await save(w)
    expect(console.error).toHaveBeenCalled()
    expect(w.find('.done').exists()).toBe(true)
  })

  it.each([
    ['test', () => ({ success: false, result: 'ok' })],
    ['save', null],
  ])('closes the form when a %s finds the device gone', async action => {
    const w = await mountPage()
    await openEdit(w, 0)
    refuse(404, { success: false, error: 'device not found' })
    config = { global: GLOBAL, devices: [R2] }
    await (action === 'test' ? test(w) : save(w))
    expect(w.find('.device-form').exists()).toBe(false)
    expect(w.find('.error').text()).toBe('That device no longer exists; the list was reloaded.')
    expect(focused()).toBe(w.find('.error').element)
    expect(rows(w)).toHaveLength(1)
  })

  it('does not claim a reload that failed', async () => {
    const w = await mountPage()
    await openEdit(w, 0)
    refuse(404, { success: false, error: 'device not found' })
    config = new Error('down')
    await save(w)
    expect(w.find('.error').text()).toBe('That device no longer exists.')
  })
})

describe('Configuration removal', () => {
  const dialog = w => w.findComponent(PlanDialog)
  async function openRemove(w, i = 0) {
    const button = w.findAll('.remove')[i]
    button.element.focus()
    await button.trigger('click')
    await flushPromises()
  }
  async function confirm(w) {
    await w.find('.plan-dialog .confirm').trigger('click')
    await flushPromises()
  }

  it('names the device and what is kept, and sends nothing on cancel', async () => {
    const w = await mountPage()
    await openRemove(w)
    expect(w.find('.plan-title').text()).toBe('Remove router-1?')
    expect(w.find('.plan-dialog p').text()).toBe('Patyk stops managing router-1. The access list on the router is not touched. Its network matches and last-used times are deleted. The master list and the history snapshots are kept.')
    expect(w.find('.plan-dialog .confirm').text()).toBe('Remove device')
    await w.find('.plan-dialog .cancel').trigger('click')
    await flushPromises()
    expect(dialog(w).exists()).toBe(false)
    expect(axios.post).not.toHaveBeenCalled()
    expect(focused()).toBe(w.findAll('.remove')[0].element)
  })

  it('removes with confirm, holds the dialog while busy and reports it', async () => {
    const w = await mountPage()
    await openEdit(w, 0)
    await openRemove(w)
    let done
    axios.post.mockReturnValueOnce(new Promise(resolve => { done = resolve }))
    await w.find('.plan-dialog .confirm').trigger('click')
    expect(w.find('.plan-dialog .confirm').element.disabled).toBe(true)
    expect(w.find('.plan-dialog .confirm').text()).toBe('Removing…')
    expect(w.find('.plan-dialog .cancel').element.disabled).toBe(true)
    expect(status(w)).toBe('Removing…')
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await flushPromises()
    expect(dialog(w).exists()).toBe(true)
    config = { global: GLOBAL, devices: [R2] }
    done({ data: { success: true } })
    await flushPromises()
    expect(axios.post).toHaveBeenCalledWith('/api/devices/delete', { device: 'router-1', confirm: true })
    expect(dialog(w).exists()).toBe(false)
    expect(w.find('.device-form').exists()).toBe(false)
    expect(w.find('.done').text()).toBe('router-1 removed.')
    expect(focused()).toBe(w.find('.done').element)
  })

  it('keeps the form of another device open', async () => {
    const w = await mountPage()
    await openEdit(w, 1)
    await openRemove(w)
    answer({ success: true })
    await confirm(w)
    expect(w.find('.device-form').exists()).toBe(true)
  })

  it.each([
    [refusal(502, { error: 'storage error' }), 'Nothing was removed: the database write failed.'],
    [new Error('Network Error'), 'The request to Patyk failed: Network Error. Check the device list before trying again.'],
  ])('reports a failed removal', async (error, text) => {
    const w = await mountPage()
    await openRemove(w)
    axios.post.mockRejectedValueOnce(error)
    await confirm(w)
    expect(dialog(w).exists()).toBe(false)
    expect(w.find('.error').text()).toBe(text)
    expect(focused()).toBe(w.find('.error').element)
    expect(gets('/api/configuration')).toBe(2)
  })

  it('reloads when the device was already gone', async () => {
    const w = await mountPage()
    await openRemove(w)
    refuse(404, { error: 'device not found' })
    await confirm(w)
    expect(w.find('.error').text()).toBe('That device no longer exists; the list was reloaded.')
  })

  it('does not fail when the page is left during a request', async () => {
    const w = await mountPage()
    await openRemove(w)
    let done
    axios.post.mockReturnValueOnce(new Promise(resolve => { done = resolve }))
    await w.find('.plan-dialog .confirm').trigger('click')
    w.unmount()
    done({ data: { success: true } })
    await flushPromises()
    expect(document.querySelector('.configuration-page')).toBeNull()
  })
})

describe('Configuration edit sends only what was changed', () => {
  it.each([
    [{}, {}],
    [{ name: 'router-9' }, { name: 'router-9' }],
    [{ port: '' }, { port: null }],
    [{ username: '' }, { username: null }],
    [{ port: '23', type: 'capsman' }, { port: 23, type: 'capsman' }],
    [{ address: '192.0.2.9' }, { address: '192.0.2.9' }],
    [{ port: '2222' }, {}],
  ])('%o', async (values, sent) => {
    const w = await mountPage()
    await openEdit(w, 1)
    await fill(w, values)
    saved('router-2')
    await save(w)
    expect(axios.post.mock.calls[0]).toStrictEqual(['/api/devices/update', { ...sent, device: 'router-2' }])
  })

  it('does not send a legacy empty value that was not touched', async () => {
    config = { global: GLOBAL, devices: [{ ...R2, username: '' }] }
    const w = await mountPage()
    await openEdit(w, 0)
    await fill(w, { name: 'router-9' })
    saved('router-9')
    await save(w)
    expect(axios.post.mock.calls[0][1]).toStrictEqual({ name: 'router-9', device: 'router-2' })
  })

  it('compares with what the form opened with, not with what another tab saved since', async () => {
    const w = await mountPage()
    await openEdit(w, 1)
    config = { global: GLOBAL, devices: [R1, { ...R2, port: 23 }] }
    await w.findAll('.remove')[0].trigger('click')
    answer({ success: true })
    await w.find('.plan-dialog .confirm').trigger('click')
    await flushPromises()
    await fill(w, { name: 'router-9' })
    saved('router-9')
    await save(w)
    expect(axios.post.mock.calls[1][1]).toStrictEqual({ name: 'router-9', device: 'router-2' })
  })
})
