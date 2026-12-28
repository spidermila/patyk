import { describe, it, expect, vi } from 'vitest'
import { mount, flushPromises, RouterLinkStub } from '@vue/test-utils'
import axios from 'axios'
import io from 'socket.io-client'
import ImportPage from '@/ImportPage.vue'
import { routers } from '@/networks'

const PREVIEW = {
  rules: [
    { mac: 'AA', interface: '', action: 'accept', comment: 'a', disabled: false, sources: ['ccr', 'ax3'] },
    { mac: 'BB', interface: 'private', action: 'reject', comment: 'x', disabled: false, sources: ['ccr', 'ax3'] },
  ],
  conflicts: [
    { key: 'AA||accept', field: 'comment', values: { ccr: 'old', ax3: '' }, default: 'old' },
    { key: 'AA||accept', field: 'disabled', values: { ccr: false, ax3: true }, default: false },
    { key: 'BB|private|reject', field: 'comment', values: { ccr: 'x', ax3: 'y' }, default: 'x' },
  ],
  contradictions: [{ mac: 'CC', interface: '', devices: ['ccr', 'ax3'] }, { mac: '', interface: 'guests', devices: ['ccr'] }],
  duplicates: [{ device: 'ccr', key: 'DD||accept', ids: ['*1', '*2'] }],
}
const CLEAN = { rules: [], conflicts: [], contradictions: [], duplicates: [] }

async function mountPage({ initialised = false, preview = PREVIEW, master, previewResult } = {}) {
  const push = vi.fn()
  if (master instanceof Error) axios.get.mockRejectedValueOnce(master)
  else axios.get.mockResolvedValueOnce({ data: { initialised } })
  if (previewResult) axios.post.mockRejectedValueOnce(previewResult)
  else axios.post.mockResolvedValueOnce({ data: preview })
  const w = mount(ImportPage, {
    global: { stubs: { RouterLink: RouterLinkStub }, mocks: { $router: { push } } },
  })
  await flushPromises()
  return { w, push }
}

const socketOf = () => io.mock.results.at(-1).value

describe('ImportPage', () => {
  it('requests the master state and the preview on mount', async () => {
    await mountPage()
    expect(axios.get).toHaveBeenCalledWith('/api/master')
    expect(axios.post).toHaveBeenCalledWith('/api/master/import/preview')
  })

  it('shows the uninitialised state without a replace box', async () => {
    const { w } = await mountPage()
    expect(w.find('.state-uninitialised').exists()).toBe(true)
    expect(w.find('.state-initialised').exists()).toBe(false)
    expect(w.find('.replace').exists()).toBe(false)
    expect(w.find('.confirm').element.disabled).toBe(false)
  })

  it('shows nothing about the master state until it is known', async () => {
    const { w } = await mountPage({ master: new Error('down') })
    expect(w.find('.state-uninitialised').exists()).toBe(false)
    expect(w.find('.state-initialised').exists()).toBe(false)
    expect(w.find('.alert-danger').text()).toBe('down')
  })

  it('summarises the preview and lists contradictions and duplicates', async () => {
    const { w } = await mountPage()
    expect(w.find('.summary').text()).toBe('2 rules, 3 conflicts to resolve.')
    expect(w.find('.contradictions').text()).toContain('CC on any interface (ccr, ax3)')
    expect(w.find('.contradictions').text()).toContain('any MAC on guests (ccr)')
    expect(w.find('.duplicates').text()).toContain('ccr: DD||accept')
  })

  it('hides empty contradiction and duplicate sections', async () => {
    const { w } = await mountPage({ preview: CLEAN })
    expect(w.find('.contradictions').exists()).toBe(false)
    expect(w.find('.duplicates').exists()).toBe(false)
    expect(w.findAll('.conflict')).toHaveLength(0)
  })

  it('preselects the default device value per conflict', async () => {
    const { w } = await mountPage()
    const radios = w.findAll('input[type=radio]')
    expect(radios).toHaveLength(6)
    expect(radios.map(r => r.element.checked)).toEqual([true, false, true, false, true, false])
    expect(w.findAll('.conflict')[0].text()).toContain('ax3: (empty)')
  })

  it('posts the picked value of every conflict, merged per key', async () => {
    const { w, push } = await mountPage()
    const radios = w.findAll('input[type=radio]')
    await radios[1].setValue()
    await radios[3].setValue()
    axios.post.mockResolvedValueOnce({ data: { success: true } })
    await w.find('.confirm').trigger('click')
    await flushPromises()
    expect(axios.post).toHaveBeenLastCalledWith('/api/master/import', {
      choices: {
        'AA||accept': { comment: '', disabled: true },
        'BB|private|reject': { comment: 'x' },
      },
      replace: false,
    })
    expect(push).toHaveBeenCalledWith('/acl')
  })

  it('needs the replace box when the master already exists', async () => {
    const { w, push } = await mountPage({ initialised: true, preview: CLEAN })
    expect(w.find('.state-initialised').exists()).toBe(true)
    expect(w.find('.state-uninitialised').exists()).toBe(false)
    expect(w.find('.confirm').element.disabled).toBe(true)
    await w.find('.replace').setValue(true)
    expect(w.find('.confirm').element.disabled).toBe(false)
    axios.post.mockResolvedValueOnce({ data: { success: true } })
    await w.find('.confirm').trigger('click')
    await flushPromises()
    expect(axios.post).toHaveBeenLastCalledWith('/api/master/import', { choices: {}, replace: true })
    expect(push).toHaveBeenCalledWith('/acl')
  })

  it('shows the preview error and no confirm button', async () => {
    const { w } = await mountPage({ previewResult: { response: { data: { error: 'router error' } }, message: 'm' } })
    expect(w.find('.alert-danger').text()).toBe('router error')
    expect(w.find('.confirm').exists()).toBe(false)
  })

  it('shows the confirm error, stays on the page and clears it on retry', async () => {
    const { w, push } = await mountPage({ preview: CLEAN })
    axios.post.mockRejectedValueOnce({ response: { data: { error: 'unresolved conflicts' } }, message: 'm' })
    await w.find('.confirm').trigger('click')
    await flushPromises()
    expect(w.find('.alert-danger').text()).toBe('unresolved conflicts')
    expect(push).not.toHaveBeenCalled()
    axios.post.mockResolvedValueOnce({ data: { success: true } })
    await w.find('.confirm').trigger('click')
    expect(w.find('.alert-danger').exists()).toBe(false)
  })

  it('falls back to the error message', async () => {
    const { w } = await mountPage({ preview: CLEAN })
    axios.post.mockRejectedValueOnce({ message: 'offline' })
    await w.find('.confirm').trigger('click')
    await flushPromises()
    expect(w.find('.alert-danger').text()).toBe('offline')
  })

  it('labels conflicts with MAC, interface, action and the disabled values', async () => {
    const { w } = await mountPage()
    const [first, second, third] = w.findAll('.conflict')
    expect(first.find('.conflict-title').text()).toBe('AA on any interface, accept: comment')
    expect(second.find('.conflict-title').text()).toBe('AA on any interface, accept: disabled')
    expect(second.find('.conflict-comment').text()).toBe('a')
    expect(second.text()).toContain('ccr: enabled')
    expect(second.text()).toContain('ax3: disabled')
    expect(third.find('.conflict-title').text()).toBe('BB on private, reject: comment')
    expect(first.find('.conflict-comment').exists()).toBe(false)
  })

  it('labels a rule without a MAC as any MAC', async () => {
    const preview = {
      ...CLEAN,
      rules: [{ mac: '', interface: 'guests', action: 'reject', comment: '', disabled: false, sources: ['ccr', 'ax3'] }],
      conflicts: [{ key: '|guests|reject', field: 'comment', values: { ccr: 'a', ax3: 'b' }, default: 'a' }],
    }
    const { w } = await mountPage({ preview })
    expect(w.find('.conflict-title').text()).toBe('any MAC on guests, reject: comment')
  })

  it('shows the replace box when another client initialises the master', async () => {
    const { w } = await mountPage()
    expect(w.find('.replace').exists()).toBe(false)
    socketOf().handlers.master_update({ initialised: true })
    await flushPromises()
    expect(w.find('.replace').exists()).toBe(true)
    expect(w.find('.state-uninitialised').exists()).toBe(false)
  })

  it('disconnects the socket on unmount', async () => {
    const { w } = await mountPage()
    w.unmount()
    expect(socketOf().disconnect).toHaveBeenCalledOnce()
  })

  it('reloads the state and the preview after a 409 and resets the picks', async () => {
    const { w } = await mountPage()
    await w.findAll('input[type=radio]')[1].setValue()
    axios.post.mockRejectedValueOnce({ response: { status: 409, data: { error: 'master already initialised' } }, message: 'm' })
    axios.get.mockResolvedValueOnce({ data: { initialised: true } })
    axios.post.mockResolvedValueOnce({ data: CLEAN })
    await w.find('.confirm').trigger('click')
    await flushPromises()
    expect(axios.get).toHaveBeenCalledTimes(2)
    expect(axios.post).toHaveBeenCalledTimes(3)
    expect(axios.post).toHaveBeenLastCalledWith('/api/master/import/preview')
    expect(w.find('.replace').exists()).toBe(true)
    expect(w.findAll('.conflict')).toHaveLength(0)
    expect(w.find('.alert-danger').text()).toBe('master already initialised')
  })

  it('does not reload after other errors', async () => {
    const { w } = await mountPage({ preview: CLEAN })
    axios.post.mockRejectedValueOnce({ response: { status: 400, data: { error: 'bad' } }, message: 'm' })
    await w.find('.confirm').trigger('click')
    await flushPromises()
    expect(axios.get).toHaveBeenCalledTimes(1)
    expect(axios.post).toHaveBeenCalledTimes(2)
  })
})

describe('ImportPage without routers', () => {
  const TEXT = 'Patyk is not managing any router; check the Configuration page.'
  const refusal = (status, error) => ({ response: { status, data: { error } }, message: 'x' })

  it('reads the refusal out and previews again when a router is back', async () => {
    const { w } = await mountPage({ previewResult: refusal(409, 'no_devices') })
    expect(w.find('[role=alert]').text()).toBe(TEXT)
    socketOf().handlers.master_update({ initialised: false, devices: [] })
    await flushPromises()
    expect(routers.none).toBe(true)
    expect(axios.post).toHaveBeenCalledTimes(1)
    axios.get.mockResolvedValueOnce({ data: { initialised: false } })
    axios.post.mockResolvedValueOnce({ data: CLEAN })
    socketOf().handlers.master_update({ initialised: false, devices: ['router-1'] })
    await flushPromises()
    expect(w.find('[role=alert]').exists()).toBe(false)
    expect(w.find('.summary').exists()).toBe(true)
  })

  it('drops the old preview when the last router went before the import', async () => {
    const { w } = await mountPage({ preview: CLEAN })
    axios.post.mockRejectedValueOnce(refusal(409, 'no_devices'))
    axios.get.mockResolvedValueOnce({ data: { initialised: false } })
    axios.post.mockRejectedValueOnce(refusal(409, 'no_devices'))
    await w.find('.confirm').trigger('click')
    await flushPromises()
    expect(w.find('[role=alert]').text()).toBe(TEXT)
    expect(w.find('.summary').exists()).toBe(false)
  })
})

describe('ImportPage banner state', () => {
  it('takes the router list from the loaded master', async () => {
    routers.none = true
    axios.get.mockResolvedValueOnce({ data: { initialised: false, devices: ['router-1'] } })
    axios.post.mockResolvedValueOnce({ data: CLEAN })
    mount(ImportPage, { global: { stubs: { RouterLink: RouterLinkStub } } })
    await flushPromises()
    expect(routers.none).toBe(false)
  })
})
