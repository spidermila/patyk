import { describe, it, expect, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import axios from 'axios'
import MacCheck from '@/MacCheck.vue'
import { names } from '@/networks'

const RULE = { id: '*1', number: 3, mac: '', interface: 'private', action: 'reject', comment: 'catch' }
const OK = [
  { device: 'ccr', verdict: 'reject', reason: 'matched rule 3', rule: RULE },
  { device: 'ax3', verdict: 'accept', reason: 'matched rule 0', rule: { ...RULE, mac: 'AA', interface: '', action: 'accept', comment: '' } },
  { device: 'x', verdict: 'default-accept', reason: 'no rule matches, accepted by default', rule: null },
  { device: 'down', error: 'router error' },
]

async function mountCheck(interfaces = ['IOT', 'private']) {
  axios.get.mockResolvedValueOnce({ data: interfaces })
  const w = mount(MacCheck)
  await flushPromises()
  return w
}

async function submit(w, mac = 'aa-bb', iface = '') {
  await w.find('.mac-input').setValue(mac)
  await w.find('.iface-select').setValue(iface)
  await w.find('form').trigger('submit')
  await flushPromises()
}

describe('MacCheck', () => {
  it('lists (unspecified) first and then the interfaces from the api', async () => {
    const w = await mountCheck()
    expect(axios.get).toHaveBeenCalledWith('/api/acl/interfaces')
    expect(w.findAll('option').map(o => [o.text(), o.element.value])).toEqual([
      ['(unspecified)', ''], ['IOT', 'IOT'], ['private', 'private'],
    ])
  })

  it('survives a failed interface load', async () => {
    axios.get.mockRejectedValueOnce(new Error('down'))
    const w = mount(MacCheck)
    await flushPromises()
    expect(w.findAll('option')).toHaveLength(1)
    expect(console.error).toHaveBeenCalled()
  })

  it('posts mac and interface and shows a line per device', async () => {
    const w = await mountCheck()
    axios.post.mockResolvedValueOnce({ data: { results: OK } })
    await submit(w, 'aa-bb', 'private')
    expect(axios.post).toHaveBeenCalledWith('/api/acl/check', { mac: 'aa-bb', interface: 'private' })
    const lines = w.findAll('.check-result')
    expect(lines.map(l => l.find('.badge').classes())).toEqual([
      expect.arrayContaining(['bg-danger']),
      expect.arrayContaining(['bg-success']),
      expect.arrayContaining(['bg-secondary']),
      expect.arrayContaining(['bg-warning']),
    ])
    const parts = (l) => [l.find('strong').text(), l.find('.badge').text(), l.find('.matched-rule').exists() ? l.find('.matched-rule').text().replace(/\s+/g, ' ') : null]
    expect(parts(lines[0])).toEqual(['ccr', 'reject', '#3 any MAC private reject catch'])
    expect(parts(lines[1])).toEqual(['ax3', 'accept', '#3 AA any interface accept'])
    expect(parts(lines[2])).toEqual(['x', 'no rule matches, accepted by default', null])
    expect(parts(lines[3])).toEqual(['down', 'router error', null])
    expect(w.emitted('result').at(-1)).toEqual([OK])
  })

  it('posts once per form submit (Enter submits the native form)', async () => {
    const w = await mountCheck()
    axios.post.mockResolvedValueOnce({ data: { results: [] } })
    await w.find('.mac-input').setValue('aa')
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(axios.post).toHaveBeenCalledOnce()
  })

  it.each([
    ['server text', { response: { data: { error: 'invalid MAC address' } }, message: 'm' }, 'invalid MAC address'],
    ['no response', { message: 'offline' }, 'offline'],
    ['response without data', { response: {}, message: 'no data' }, 'no data'],
    ['response data without error', { response: { data: {} }, message: 'no err' }, 'no err'],
  ])('shows an error and clears old results: %s', async (_, err, expected) => {
    const w = await mountCheck()
    axios.post.mockResolvedValueOnce({ data: { results: OK } })
    await submit(w)
    axios.post.mockRejectedValueOnce(err)
    await submit(w)
    expect(w.find('.alert-danger').text()).toBe(expected)
    expect(w.findAll('.check-result')).toHaveLength(0)
    expect(w.emitted('result').at(-1)).toEqual([[]])
  })

  it('clearing the input clears results and the error and emits []', async () => {
    const w = await mountCheck()
    axios.post.mockResolvedValueOnce({ data: { results: OK } })
    await submit(w)
    expect(w.findAll('.check-result')).toHaveLength(4)
    await w.find('.mac-input').setValue('')
    expect(w.findAll('.check-result')).toHaveLength(0)
    expect(w.emitted('result').at(-1)).toEqual([[]])
    axios.post.mockRejectedValueOnce({ message: 'bad' })
    await submit(w)
    await w.find('.mac-input').setValue('')
    expect(w.find('.alert-danger').exists()).toBe(false)
  })

  it('typing does not emit', async () => {
    const w = await mountCheck()
    await w.find('.mac-input').setValue('aa')
    expect(w.emitted('result')).toBeUndefined()
  })

  describe('stale results', () => {
    const deferred = () => {
      let resolve, reject
      const promise = new Promise((res, rej) => { resolve = res; reject = rej })
      return { promise, resolve, reject }
    }
    const start = async (w) => {
      await w.find('.mac-input').setValue('aa')
      await w.find('form').trigger('submit')
    }

    it('ignores a response that is not from the latest check', async () => {
      const w = await mountCheck()
      const first = deferred()
      const second = deferred()
      axios.post.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)
      await start(w)
      await w.find('form').trigger('submit')
      second.resolve({ data: { results: [OK[1]] } })
      await flushPromises()
      first.resolve({ data: { results: [OK[0]] } })
      await flushPromises()
      expect(w.findAll('.check-result').map(l => l.find('strong').text())).toEqual(['ax3'])
      expect(w.emitted('result')).toEqual([[[OK[1]]]])
    })

    it('ignores an error from a superseded check', async () => {
      const w = await mountCheck()
      const first = deferred()
      axios.post.mockReturnValueOnce(first.promise).mockResolvedValueOnce({ data: { results: [OK[1]] } })
      await start(w)
      await w.find('form').trigger('submit')
      await flushPromises()
      first.reject({ message: 'late' })
      await flushPromises()
      expect(w.find('.alert-danger').exists()).toBe(false)
      expect(w.findAll('.check-result')).toHaveLength(1)
    })

    it('drops an in-flight response once the input was cleared', async () => {
      const w = await mountCheck()
      const first = deferred()
      axios.post.mockReturnValueOnce(first.promise)
      await start(w)
      await w.find('.mac-input').setValue('')
      first.resolve({ data: { results: OK } })
      await flushPromises()
      expect(w.findAll('.check-result')).toHaveLength(0)
    })

    it('clears results when the interface changes, and drops in-flight ones', async () => {
      const w = await mountCheck()
      axios.post.mockResolvedValueOnce({ data: { results: OK } })
      await submit(w)
      expect(w.findAll('.check-result')).toHaveLength(4)
      await w.find('.iface-select').setValue('IOT')
      expect(w.findAll('.check-result')).toHaveLength(0)
      expect(w.emitted('result').at(-1)).toEqual([[]])
      const late = deferred()
      axios.post.mockReturnValueOnce(late.promise)
      await w.find('form').trigger('submit')
      await w.find('.iface-select').setValue('private')
      late.resolve({ data: { results: OK } })
      await flushPromises()
      expect(w.findAll('.check-result')).toHaveLength(0)
    })

    it('re-checks the submitted MAC, not the text typed since', async () => {
      const w = await mountCheck()
      axios.post.mockResolvedValueOnce({ data: { results: [OK[0]] } })
      await submit(w, 'aa', 'private')
      await w.find('.mac-input').setValue('11:22')
      axios.post.mockResolvedValueOnce({ data: { results: [OK[1]] } })
      await w.setProps({ refresh: [1] })
      await flushPromises()
      expect(axios.post).toHaveBeenLastCalledWith('/api/acl/check', { mac: 'aa', interface: 'private' })
      expect(w.findAll('.check-result').map(l => l.find('strong').text())).toEqual(['ax3'])
      expect(w.find('.alert-danger').exists()).toBe(false)
    })

    it('re-checks when the ACL changes while the first check is still in flight', async () => {
      const w = await mountCheck()
      const first = deferred()
      axios.post.mockReturnValueOnce(first.promise)
      await submit(w, 'aa', 'private')
      axios.post.mockResolvedValueOnce({ data: { results: [OK[1]] } })
      await w.setProps({ refresh: [1] })
      await flushPromises()
      first.resolve({ data: { results: [OK[0]] } })
      await flushPromises()
      expect(axios.post).toHaveBeenCalledTimes(2)
      expect(w.findAll('.check-result').map(l => l.find('strong').text())).toEqual(['ax3'])
    })

    it('does not re-check after the results were cleared or the check failed', async () => {
      const w = await mountCheck()
      axios.post.mockResolvedValueOnce({ data: { results: [OK[0]] } })
      await submit(w, 'aa', 'private')
      await w.find('.mac-input').setValue('')
      await w.setProps({ refresh: [1] })
      expect(axios.post).toHaveBeenCalledTimes(1)
      axios.post.mockRejectedValueOnce(new Error('boom'))
      await submit(w, 'bb', 'private')
      await w.setProps({ refresh: [2] })
      expect(axios.post).toHaveBeenCalledTimes(2)
    })

    it('re-runs a shown check when refresh changes, but not before one was made', async () => {
      const w = await mountCheck()
      await w.setProps({ refresh: [1] })
      expect(axios.post).not.toHaveBeenCalled()
      axios.post.mockResolvedValueOnce({ data: { results: [OK[0]] } })
      await submit(w, 'aa', 'private')
      axios.post.mockResolvedValueOnce({ data: { results: [OK[1]] } })
      await w.setProps({ refresh: [2] })
      await flushPromises()
      expect(axios.post).toHaveBeenLastCalledWith('/api/acl/check', { mac: 'aa', interface: 'private' })
      expect(w.findAll('.check-result').map(l => l.find('strong').text())).toEqual(['ax3'])
    })
  })

  describe('master comparison', () => {
    const line = (device, verdict) => ({ device, verdict, reason: 'r', rule: null })
    const differs = async (results) => {
      const w = await mountCheck()
      axios.post.mockResolvedValueOnce({ data: { results } })
      await submit(w)
      return w.findAll('.check-result').map(l => l.find('.differs').exists())
    }

    it('flags a device whose verdict differs from the master', async () => {
      expect(await differs([line('ccr', 'reject'), line('ax3', 'accept'), line('master', 'accept')])).toEqual([true, false, false])
    })

    it('treats accept and default-accept as the same verdict', async () => {
      expect(await differs([line('ccr', 'default-accept'), line('master', 'accept')])).toEqual([false, false])
    })

    it('says nothing without a master line or when the master could not be read', async () => {
      expect(await differs([line('ccr', 'reject')])).toEqual([false])
      expect(await differs([line('ccr', 'reject'), { device: 'master', error: 'x' }])).toEqual([false, false])
    })

    it('does not flag a device that has no verdict', async () => {
      expect(await differs([{ device: 'ccr', error: 'router error' }, line('master', 'reject')])).toEqual([false, false])
    })

    it('words the flag', async () => {
      const w = await mountCheck()
      axios.post.mockResolvedValueOnce({ data: { results: [line('ccr', 'reject'), line('master', 'accept')] } })
      await submit(w)
      expect(w.find('.differs').text()).toBe('device differs from master')
    })
  })
})

describe('MacCheck networks', () => {
  afterEach(() => { Object.keys(names).forEach(k => delete names[k]) })

  it('offers a network by name, posts its token and names it in the matched rule', async () => {
    names['@1'] = 'Guests'
    const w = await mountCheck(['@1', 'private'])
    expect(w.findAll('option').map(o => [o.text(), o.element.value])).toEqual([
      ['(unspecified)', ''], ['Guests', '@1'], ['private', 'private'],
    ])
    axios.post.mockResolvedValueOnce({ data: { results: [{ device: 'ccr', verdict: 'reject', reason: 'r', rule: { ...RULE, interface: '@1' } }, { device: 'ax3', error: 'network not on this router' }] } })
    await submit(w, 'aa-bb', '@1')
    expect(axios.post).toHaveBeenCalledWith('/api/acl/check', { mac: 'aa-bb', interface: '@1' })
    const lines = w.findAll('.check-result')
    expect(lines[0].find('.matched-rule').text()).toBe('#3 any MAC Guests reject catch')
    expect(lines[1].find('.badge').text()).toBe('network not on this router')
  })
})
