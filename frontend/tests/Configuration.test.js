import { describe, it, expect } from 'vitest'
import { mount, flushPromises, RouterLinkStub } from '@vue/test-utils'
import axios from 'axios'
import Configuration from '@/Configuration.vue'

const mountPage = () => mount(Configuration, { global: { stubs: { RouterLink: RouterLinkStub } } })

const rows = w => w.findAll('tbody tr').map(tr => tr.findAll('td').map(td => td.text()))

describe('Configuration', () => {
  it('shows global settings and devices', async () => {
    axios.get.mockResolvedValueOnce({
      data: {
        global: { log_dir: '/logs', username: 'admin', port: 22 },
        devices: [
          { name: 'router-1', address: '192.0.2.1', port: null, username: null, type: 'capsman' },
          { name: 'router-2', address: '192.0.2.2', port: 2222, username: 'patyk', type: 'wifi' },
        ],
      },
    })
    const w = mountPage()
    await flushPromises()
    expect(axios.get).toHaveBeenCalledWith('/api/configuration')
    expect(w.text()).toContain('/logs')
    expect(rows(w)).toEqual([
      ['router-1', '192.0.2.1', 'Legacy CAPsMAN', '22 (global)', 'admin (global)'],
      ['router-2', '192.0.2.2', 'wifi package', '2222', 'patyk'],
    ])
  })

  it('names the default port and a device Patyk skips', async () => {
    axios.get.mockResolvedValueOnce({
      data: {
        global: { log_dir: '/logs', username: null, port: null },
        devices: [{ name: 'router-1', address: '192.0.2.1', port: null, username: null, type: 'wifi' }],
      },
    })
    const w = mountPage()
    await flushPromises()
    expect(rows(w)[0].slice(3)).toEqual(['22 (default)', 'not set: Patyk skips this device'])
  })

  it('renders empty on a failed load', async () => {
    axios.get.mockRejectedValueOnce(new Error('down'))
    const w = mountPage()
    await flushPromises()
    expect(w.findAll('tbody tr')).toHaveLength(0)
    expect(console.error).toHaveBeenCalled()
  })
})
