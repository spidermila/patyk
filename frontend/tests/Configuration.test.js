import { describe, it, expect } from 'vitest'
import { mount, flushPromises, RouterLinkStub } from '@vue/test-utils'
import axios from 'axios'
import Configuration from '@/Configuration.vue'

const mountPage = () => mount(Configuration, { global: { stubs: { RouterLink: RouterLinkStub } } })

describe('Configuration', () => {
  it('shows global settings and devices', async () => {
    axios.get.mockResolvedValueOnce({
      data: {
        global: { log_dir: '/logs', username: 'admin', port: 22 },
        devices: [
          { name: 'r1', address: '10.0.0.1', capsman: true, wifi: false },
          { name: 'r2', address: '10.0.0.2', capsman: false, wifi: true },
        ],
      },
    })
    const w = mountPage()
    await flushPromises()
    expect(axios.get).toHaveBeenCalledWith('/api/configuration')
    expect(w.text()).toContain('/logs')
    expect(w.text()).toContain('admin')
    expect(w.findAll('tbody tr')).toHaveLength(2)
    expect(w.findAll('tbody tr')[1].text()).toContain('10.0.0.2')
  })

  it('renders empty on a failed load', async () => {
    axios.get.mockRejectedValueOnce(new Error('down'))
    const w = mountPage()
    await flushPromises()
    expect(w.findAll('tbody tr')).toHaveLength(0)
    expect(console.error).toHaveBeenCalled()
  })
})
