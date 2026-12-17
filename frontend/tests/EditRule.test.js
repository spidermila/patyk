import { describe, it, expect, vi } from 'vitest'
import { mount, flushPromises, RouterLinkStub } from '@vue/test-utils'
import axios from 'axios'
import EditRule from '@/EditRule.vue'

const RULE = {
  device: 'r 1', id: '*1', comment: 'c', mac: 'AA', interface: 'w1', action: 'accept',
}

async function mountPage(getResult = { data: RULE }) {
  const push = vi.fn()
  if (getResult instanceof Error) axios.get.mockRejectedValueOnce(getResult)
  else axios.get.mockResolvedValueOnce(getResult)
  const w = mount(EditRule, {
    global: {
      stubs: { RouterLink: RouterLinkStub },
      mocks: { $route: { params: { device: 'r 1', ruleId: '*1' } }, $router: { push } },
    },
  })
  await flushPromises()
  return { w, push }
}

describe('EditRule', () => {
  it('loads the rule with url-encoded params into the form', async () => {
    const { w } = await mountPage()
    expect(axios.get).toHaveBeenCalledWith('/api/acl/rule/r%201/*1')
    expect(w.find('#comment').element.value).toBe('c')
    expect(w.find('#action').element.value).toBe('accept')
  })

  it('survives a failed load', async () => {
    const { w } = await mountPage(new Error('down'))
    expect(w.find('#mac').element.value).toBe('')
  })

  it('posts the edited fields and returns to the ACL on success', async () => {
    const { w, push } = await mountPage()
    await w.find('#comment').setValue('new')
    await w.find('#mac').setValue('BB')
    await w.find('#interface').setValue('w2')
    await w.find('#action').setValue('reject')
    axios.post.mockResolvedValueOnce({ data: { success: true } })
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(axios.post).toHaveBeenCalledWith('/api/acl/rule/update', {
      device: 'r 1', id: '*1', comment: 'new', mac: 'BB', interface: 'w2', action: 'reject',
    })
    expect(push).toHaveBeenCalledWith('/acl')
  })

  it('stays on the page when the server reports no success', async () => {
    const { w, push } = await mountPage()
    axios.post.mockResolvedValueOnce({ data: { success: false } })
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(push).not.toHaveBeenCalled()
  })

  it('shows the server error text on failure', async () => {
    const { w, push } = await mountPage()
    axios.post.mockRejectedValueOnce({ response: { data: { error: 'bad mac' } }, message: 'm' })
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(w.find('.alert-danger').text()).toBe('bad mac')
    expect(push).not.toHaveBeenCalled()
  })

  it.each([
    [{ response: {}, message: 'no data' }, 'no data'],
    [{ response: { data: {} }, message: 'no err' }, 'no err'],
    [{ message: 'offline' }, 'offline'],
  ])('falls back to the error message', async (err, expected) => {
    const { w } = await mountPage()
    axios.post.mockRejectedValueOnce(err)
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(w.find('.alert-danger').text()).toBe(expected)
  })
})
