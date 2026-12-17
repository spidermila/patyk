import { describe, it, expect } from 'vitest'
import { mount, flushPromises, RouterLinkStub } from '@vue/test-utils'
import { vi } from 'vitest'
import axios from 'axios'
import EditMasterRule from '@/EditMasterRule.vue'

const RULE = { id: 'm1', mac: 'AA:AA', interface: 'private', action: 'reject', comment: 'phone', disabled: true }

async function mountPage({ id, master = { rules: [RULE] }, interfaces = ['guests', 'private'] } = {}) {
  const push = vi.fn()
  axios.get.mockImplementation(url => {
    if (url === '/api/acl/interfaces') return interfaces instanceof Error ? Promise.reject(interfaces) : Promise.resolve({ data: interfaces })
    return master instanceof Error ? Promise.reject(master) : Promise.resolve({ data: master })
  })
  const w = mount(EditMasterRule, {
    global: {
      stubs: { RouterLink: RouterLinkStub },
      mocks: { $router: { push }, $route: { params: id ? { id } : {} } },
    },
  })
  await flushPromises()
  return { w, push }
}

describe('EditMasterRule', () => {
  it('starts an empty accept rule for a new one and does not load a master rule', async () => {
    const { w } = await mountPage()
    expect(w.find('h1').text()).toBe('Add master rule')
    expect(w.find('#comment').element.value).toBe('')
    expect(w.find('#action').element.value).toBe('accept')
    expect(w.find('#disabled').element.checked).toBe(false)
    expect(axios.get).not.toHaveBeenCalledWith('/api/master')
  })

  it('offers the known interfaces as suggestions', async () => {
    const { w } = await mountPage()
    expect(w.findAll('datalist option').map(o => o.element.value)).toEqual(['guests', 'private'])
    expect(w.find('#interface').attributes('list')).toBe('interfaces')
  })

  it('survives a failed interface load', async () => {
    const { w } = await mountPage({ interfaces: new Error('down') })
    expect(w.findAll('datalist option')).toHaveLength(0)
  })

  it('loads the rule being edited from the master list', async () => {
    const { w } = await mountPage({ id: 'm1' })
    expect(w.find('h1').text()).toBe('Edit master rule')
    expect(w.find('#comment').element.value).toBe('phone')
    expect(w.find('#mac').element.value).toBe('AA:AA')
    expect(w.find('#interface').element.value).toBe('private')
    expect(w.find('#action').element.value).toBe('reject')
    expect(w.find('#disabled').element.checked).toBe(true)
  })

  it('says so when the rule is not in the master list', async () => {
    const { w } = await mountPage({ id: 'gone' })
    expect(w.find('.alert-danger').text()).toBe('rule not found')
  })

  it('shows a failed master load', async () => {
    const { w } = await mountPage({ id: 'm1', master: Object.assign(new Error('m'), { response: { data: { error: 'boom' } } }) })
    expect(w.find('.alert-danger').text()).toBe('boom')
  })

  it('creates through the create url with every field and returns to the list', async () => {
    const { w, push } = await mountPage()
    await w.find('#comment').setValue('tv')
    await w.find('#mac').setValue('BB:BB')
    await w.find('#interface').setValue('guests')
    await w.find('#action').setValue('reject')
    await w.find('#disabled').setValue(true)
    axios.post.mockResolvedValueOnce({ data: { success: true } })
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(axios.post).toHaveBeenCalledWith('/api/master/rule', {
      comment: 'tv', mac: 'BB:BB', interface: 'guests', action: 'reject', disabled: true,
    })
    expect(push).toHaveBeenCalledWith('/acl')
  })

  it('updates through the update url with the id', async () => {
    const { w, push } = await mountPage({ id: 'm1' })
    await w.find('#comment').setValue('new')
    axios.post.mockResolvedValueOnce({ data: { success: true } })
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(axios.post).toHaveBeenCalledWith('/api/master/rule/update', {
      id: 'm1', comment: 'new', mac: 'AA:AA', interface: 'private', action: 'reject', disabled: true,
    })
    expect(push).toHaveBeenCalledWith('/acl')
  })

  it('stays and shows the error and per-device results on a partial failure', async () => {
    const { w, push } = await mountPage()
    axios.post.mockRejectedValueOnce({
      response: { data: { error: 'router error', results: [{ device: 'ccr', result: 'added', verified: true }, { device: 'ax3', error: 'router error' }, { device: 'x', result: 'added', verified: false }] } },
    })
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(push).not.toHaveBeenCalled()
    expect(w.find('.alert-danger').text()).toBe('Saved in the master list; not applied on: ax3 (router error), x (not verified). Save again to retry.')
    expect(w.findAll('.device-results li').map(l => l.text())).toEqual([
      'ccr: added', 'ax3: router error', 'x: added (not verified)',
    ])
    expect(w.find('button[type=submit]').attributes('disabled')).toBeUndefined()
  })

  it('turns a retry after a failed create into an update of the saved rule', async () => {
    const { w, push } = await mountPage()
    await w.find('#comment').setValue('tv')
    axios.post.mockRejectedValueOnce({ response: { data: { error: 'router error', rule: { id: 'new1' }, results: [{ device: 'ax3', error: 'router error' }] } } })
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(w.find('h1').text()).toBe('Edit master rule')
    axios.post.mockResolvedValueOnce({ data: {} })
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(axios.post).toHaveBeenLastCalledWith('/api/master/rule/update', {
      id: 'new1', comment: 'tv', mac: '', interface: '', action: 'accept', disabled: false,
    })
    expect(push).toHaveBeenCalledWith('/acl')
  })

  const FAIL = { response: { data: { error: 'router error', rule: { id: 'm1' }, results: [{ device: 'ax3', error: 'router error' }] } } }

  it('retries a failed key change with the key the rule had before it, even after a second failure', async () => {
    const { w } = await mountPage({ id: 'm1' })
    await w.find('#action').setValue('accept')
    axios.post.mockRejectedValueOnce(FAIL)
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(axios.post.mock.calls.at(-1)[1]).not.toHaveProperty('previous_key')
    axios.post.mockRejectedValueOnce(FAIL)
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(axios.post.mock.calls.at(-1)[1].previous_key).toEqual({ mac: 'AA:AA', interface: 'private', action: 'reject' })
    axios.post.mockResolvedValueOnce({ data: {} })
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(axios.post.mock.calls.at(-1)[1].previous_key).toEqual({ mac: 'AA:AA', interface: 'private', action: 'reject' })
  })

  it('sends no previous key when the retry does not change the key', async () => {
    const { w } = await mountPage({ id: 'm1' })
    await w.find('#comment').setValue('x')
    axios.post.mockRejectedValueOnce(FAIL)
    await w.find('form').trigger('submit')
    await flushPromises()
    axios.post.mockResolvedValueOnce({ data: {} })
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(axios.post.mock.calls.at(-1)[1]).not.toHaveProperty('previous_key')
  })

  it('keeps the key first submitted for a created rule and sends it once the key is edited', async () => {
    const { w } = await mountPage()
    await w.find('#mac').setValue('BB:BB')
    axios.post.mockRejectedValueOnce(FAIL)
    await w.find('form').trigger('submit')
    await flushPromises()
    await w.find('#mac').setValue('CC:CC')
    axios.post.mockRejectedValueOnce(FAIL)
    await w.find('form').trigger('submit')
    await flushPromises()
    await w.find('#mac').setValue('DD:DD')
    // The first-submitted key is the stored one here. The backend accepts a
    // previous_key equal to the rule's current key as a redundant old key, so
    // keep sending it.
    axios.post.mockResolvedValueOnce({ data: {} })
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(axios.post.mock.calls.at(-2)[1].previous_key.mac).toBe('BB:BB')
    expect(axios.post.mock.calls.at(-1)[1].previous_key.mac).toBe('BB:BB')
  })

  it.each(['comment', 'mac', 'interface', 'action'])('marks the %s field the server refused and clears it on the next save', async (field) => {
    const { w } = await mountPage()
    axios.post.mockRejectedValueOnce({ response: { data: { error: 'bad', field } } })
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(w.findAll('.is-invalid').map(e => e.attributes('id'))).toEqual([field])
    axios.post.mockResolvedValueOnce({ data: {} })
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(w.findAll('.is-invalid')).toHaveLength(0)
  })

  it('hides the form when the rule is not found', async () => {
    const { w } = await mountPage({ id: 'gone' })
    expect(w.find('form').exists()).toBe(false)
    const { w: ok } = await mountPage({ id: 'm1' })
    expect(ok.find('form').exists()).toBe(true)
  })

  it.each([
    [{ response: { data: { error: 'bad mac', field: 'mac' } } }, 'bad mac'],
    [{ response: {}, message: 'no data' }, 'no data'],
    [{ response: { data: {} }, message: 'no err' }, 'no err'],
    [{ message: 'offline' }, 'offline'],
  ])('falls back to the message: %#', async (err, expected) => {
    const { w } = await mountPage()
    axios.post.mockRejectedValueOnce(err)
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(w.find('.alert-danger').text()).toBe(expected)
    expect(w.find('.device-results').exists()).toBe(false)
  })

  it('clears the previous error and results on the next save and blocks double submits', async () => {
    const { w } = await mountPage()
    axios.post.mockRejectedValueOnce({ response: { data: { error: 'e', results: [{ device: 'ccr', error: 'x' }] } } })
    await w.find('form').trigger('submit')
    await flushPromises()
    let finish
    axios.post.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    await w.find('form').trigger('submit')
    expect(w.find('.alert-danger').exists()).toBe(false)
    expect(w.find('.device-results').exists()).toBe(false)
    expect(w.find('button[type=submit]').attributes('disabled')).toBeDefined()
    finish({ data: {} })
    await flushPromises()
  })
})

describe('EditMasterRule network', () => {
  const NETS = { networks: [{ id: 1, token: '@1', name: 'Guests' }, { id: 2, token: '@2', name: 'IoT' }], pending: 0 }

  async function mountWith({ id, rule, networks = NETS, interfaces = ['@1', 'guests', 'private'] } = {}) {
    const push = vi.fn()
    axios.get.mockImplementation(url => {
      if (url === '/api/acl/interfaces') return Promise.resolve({ data: interfaces })
      if (url === '/api/networks') return networks instanceof Error ? Promise.reject(networks) : Promise.resolve({ data: networks })
      return Promise.resolve({ data: { rules: [rule] } })
    })
    const w = mount(EditMasterRule, {
      global: { stubs: { RouterLink: RouterLinkStub }, mocks: { $router: { push }, $route: { params: id ? { id } : {} } } },
    })
    await flushPromises()
    return { w, push }
  }

  it('offers none and every network, keeps the interface input for none, and leaves tokens out of the suggestions', async () => {
    const { w } = await mountWith()
    expect(w.findAll('#network option').map(o => [o.text(), o.element.value])).toEqual([
      ['none: name an interface below', ''], ['Guests', '@1'], ['IoT', '@2'],
    ])
    expect(w.find('#network').element.value).toBe('')
    expect(w.find('#interface').exists()).toBe(true)
    expect(w.findAll('datalist option').map(o => o.element.value)).toEqual(['guests', 'private'])
  })

  it('saves the token of the chosen network and hides the interface input', async () => {
    const { w, push } = await mountWith()
    await w.find('#network').setValue('@2')
    expect(w.find('#interface').exists()).toBe(false)
    axios.post.mockResolvedValueOnce({ data: { success: true } })
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(axios.post.mock.calls.at(-1)[1].interface).toBe('@2')
    expect(push).toHaveBeenCalledWith('/acl')
  })

  it('goes back to a plain interface when none is chosen again', async () => {
    const { w } = await mountWith()
    await w.find('#network').setValue('@2')
    await w.find('#network').setValue('')
    expect(w.find('#interface').element.value).toBe('')
  })

  it('shows the network of a rule being edited', async () => {
    const { w } = await mountWith({ id: 'm1', rule: { ...RULE, interface: '@1' } })
    expect(w.find('#network').element.value).toBe('@1')
    expect(w.find('#interface').exists()).toBe(false)
  })

  it('keeps a deleted network selectable as unknown, so saving does not change it', async () => {
    const { w } = await mountWith({ id: 'm1', rule: { ...RULE, interface: '@7' } })
    expect(w.findAll('#network option').map(o => [o.text(), o.element.value]).at(-1)).toEqual(['unknown network', '@7'])
    expect(w.find('#network').element.value).toBe('@7')
  })

  it('marks the network select when the server rejects the interface', async () => {
    const { w } = await mountWith({ id: 'm1', rule: { ...RULE, interface: '@1' } })
    axios.post.mockRejectedValueOnce({ response: { data: { error: 'unknown network', field: 'interface' } } })
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(w.find('#network').classes()).toContain('is-invalid')
  })

  it('survives a failed network load', async () => {
    const { w } = await mountWith({ networks: new Error('down') })
    expect(w.findAll('#network option')).toHaveLength(1)
  })
})
