import { describe, it, expect, beforeEach } from 'vitest'
import axios from 'axios'
import { names, loadNetworks, ifaceLabel, textLabel, ERRORS, routers, noteDevices } from '@/networks'
import { errorText } from '@/applyError'

beforeEach(() => { Object.keys(names).forEach(k => delete names[k]) })

describe('loadNetworks', () => {
  it('fills the token -> name map, drops names of deleted networks and returns the body', async () => {
    names['@9'] = 'Gone'
    const body = { networks: [{ id: 1, token: '@1', name: 'Guests' }, { id: 2, token: '@2', name: 'IoT' }], pending: 0 }
    axios.get.mockResolvedValueOnce({ data: body })
    expect(await loadNetworks()).toBe(body)
    expect(axios.get).toHaveBeenCalledWith('/api/networks')
    expect({ ...names }).toEqual({ '@1': 'Guests', '@2': 'IoT' })
  })

  it('rejects when the request fails and keeps the names', async () => {
    names['@1'] = 'Guests'
    axios.get.mockRejectedValueOnce(new Error('down'))
    await expect(loadNetworks()).rejects.toThrow('down')
    expect(names['@1']).toBe('Guests')
  })
})

describe('ifaceLabel', () => {
  it('names a token, says unknown for one without a network and leaves plain names and the empty interface alone', () => {
    names['@1'] = 'Guests'
    expect(ifaceLabel('@1')).toBe('Guests')
    expect(ifaceLabel('@7')).toBe('unknown network')
    expect(ifaceLabel('guests')).toBe('guests')
    expect(ifaceLabel('')).toBe('')
    expect(ifaceLabel(undefined)).toBe(undefined)
  })
})

describe('textLabel', () => {
  it('replaces every token in a sentence', () => {
    names['@1'] = 'Guests'
    expect(textLabel('any MAC on @1 (reject); @1 and @2')).toBe('any MAC on Guests (reject); Guests and unknown network')
    expect(textLabel('no tokens, a@b.cz')).toBe('no tokens, a@b.cz')
    expect(textLabel('on ap@1, x.@1 and y-@1: me@2fa, @1st')).toBe('on ap@1, x.@1 and y-@1: me@2fa, @1st')
    expect(textLabel('|@1|reject (was @1).')).toBe('|Guests|reject (was Guests).')
  })
})

describe('errorText', () => {
  it('names the network where the backend error has its token', () => {
    names['@1'] = 'Guests'
    expect(errorText({ response: { data: { error: '|@1|reject would be the same rule' } } })).toBe('|Guests|reject would be the same rule')
    expect(errorText({ message: 'offline', response: { data: {} } })).toBe('offline')
  })
})

describe('ERRORS', () => {
  it('does not advise linking two rules that differ in disabled without making them agree', () => {
    expect(ERRORS.makes_twin_rules).toContain('make them agree before linking')
  })

  it('has a sentence for every code the pages translate', () => {
    expect(Object.keys(ERRORS).sort()).toEqual([
      'device_not_found', 'makes_twin_rules', 'network_in_use', 'network_name_invalid', 'network_name_taken', 'network_not_found', 'network_taken_on_device', 'no_devices',
    ])
  })
})

describe('noteDevices', () => {
  it('knows when there is no router, and takes a body without the list for some', async () => {
    noteDevices([])
    expect(routers.none).toBe(true)
    noteDevices(['router-1'])
    expect(routers.none).toBe(false)
    noteDevices([])
    noteDevices(undefined)
    expect(routers.none).toBe(false)
  })

  it('is fed by loadNetworks', async () => {
    axios.get.mockResolvedValueOnce({ data: { networks: [], devices: [] } })
    await loadNetworks()
    expect(routers.none).toBe(true)
    axios.get.mockResolvedValueOnce({ data: { networks: [], devices: [{ name: 'router-1' }] } })
    await loadNetworks()
    expect(routers.none).toBe(false)
  })
})

describe('texts for device refusals', () => {
  it('reads no_devices and device_not_found', () => {
    expect(ERRORS.no_devices).toBe('Patyk is not managing any router; check the Configuration page.')
    expect(ERRORS.device_not_found).toBe('That router is no longer configured; reload the page.')
  })
})
