import { describe, it, expect, vi, afterEach } from 'vitest'
import { mount, flushPromises, enableAutoUnmount } from '@vue/test-utils'
import axios from 'axios'
import NetworksPage from '@/NetworksPage.vue'
import PlanDialog from '@/PlanDialog.vue'
import { names } from '@/networks'

enableAutoUnmount(afterEach)
afterEach(() => { Object.keys(names).forEach(k => delete names[k]) })

const item = (list, over = {}) => ({ list, vlan_ids: [], ssids: [], interfaces: [], label: null, network: null, mapped: false, ...over })
const member = (device, list, over = {}) => ({ device, list, state: 'ok', vlan_ids: [141], ssids: ['mynet'], interfaces: ['w1'], label: null, ...over })
const proposal = (device, list, reason, network, over = {}) => ({ device, list, vlan_ids: [141], ssids: ['mynet'], label: null, reason, network, candidates: [], ...over })

const EMPTY = { networks: [], devices: [], proposals: [], pending: 0, links: [], unknown_tokens: [] }
const BODY = {
  networks: [
    { id: 1, token: '@1', name: 'Guests', rules: 2, members: [member('ccr', 'guests'), member('ax3', 'haven', { state: 'stale' })], missing_on: ['ap3'] },
    { id: 2, token: '@2', name: 'IoT', rules: 0, members: [], missing_on: ['ccr'] },
  ],
  devices: [
    { name: 'ccr', state: 'ok', lists: [item('guests', { vlan_ids: [141], ssids: ['mynet'], interfaces: ['w1', 'w2'], network: 1, mapped: true }), item('LAN', { mapped: 'ignored' }), item('cams')], unlisted: [{ vlan_id: 300, ssids: ['cam'] }, { vlan_id: 301, ssids: [] }] },
    { name: 'ax3', state: 'unknown', lists: [], unlisted: [] },
  ],
  proposals: [],
  pending: 0,
  links: [],
  unknown_tokens: [],
}
const PROPOSED = {
  ...BODY,
  devices: [{ ...BODY.devices[0], state: 'new' }, BODY.devices[1]],
  proposals: [
    proposal('ccr', 'private', 'new', { new: 'private' }),
    proposal('ccr', 'cams', 'same_vlan', 1),
    proposal('ccr', 'tv', 'ambiguous', null, { candidates: [{ network: 1, reason: 'same_vlan' }, { network: 2, reason: 'same_ssid' }], vlan_ids: [], ssids: [] }),
  ],
  pending: 3,
}

async function mountPage(body = BODY) {
  axios.get.mockImplementation(() => (body instanceof Error ? Promise.reject(body) : Promise.resolve({ data: body })))
  const w = mount(NetworksPage)
  await flushPromises()
  return w
}
const lastPost = () => axios.post.mock.calls.at(-1)
const post = (ok = { data: { success: true } }) => axios.post.mockResolvedValueOnce(ok)
const reject = (error, status = 400) => axios.post.mockRejectedValueOnce({ response: { status, data: { error } }, message: 'bad' })

describe('NetworksPage loading', () => {
  it('shows a failed load', async () => {
    const w = await mountPage(Object.assign(new Error('down'), { response: { data: { error: 'boom' } } }))
    expect(w.find('.alert-danger').text()).toBe('boom')
    expect(w.find('.networks').exists()).toBe(false)
  })

  it('fills the shared names with the loaded networks', async () => {
    await mountPage()
    expect({ ...names }).toEqual({ '@1': 'Guests', '@2': 'IoT' })
  })

  it('says there are no networks yet and has no proposals section', async () => {
    const w = await mountPage(EMPTY)
    expect(w.find('.no-networks').exists()).toBe(true)
    expect(w.find('.proposals').exists()).toBe(false)
    expect(w.find('.links').exists()).toBe(false)
    expect(w.find('.unknown-tokens').exists()).toBe(false)
  })
})

describe('NetworksPage proposals', () => {
  it('lists each proposal under its router with VLANs, SSIDs, the reason and a pre-selected network', async () => {
    const w = await mountPage(PROPOSED)
    expect(w.find('.pending-count').text()).toBe('3')
    expect(w.find('.new-router').text()).toBe('New router')
    const rows = w.findAll('.proposal')
    expect(rows.map(r => r.find('td').text())).toEqual(['private', 'cams', 'tv'])
    expect(rows[0].find('[data-label=VLANs]').text()).toBe('141')
    expect(rows[0].find('[data-label=SSIDs]').text()).toBe('mynet')
    expect(rows[2].find('[data-label=VLANs]').text()).toBe('none')
    expect(rows.map(r => r.find('.reason').text())).toEqual(['new network', 'same VLAN id', 'ambiguous: choose'])
    expect(rows.map(r => r.find('.choice').element.value)).toEqual(['new', 'id:1', ''])
    expect(rows[0].find('.new-name').element.value).toBe('private')
    expect(rows[1].find('.new-name').exists()).toBe(false)
    expect(rows[0].findAll('.choice option').map(o => o.text())).toEqual(['Choose a network', 'Guests', 'IoT', 'New network', 'Ignore this list'])
  })

  it('blocks Confirm all while a row has no choice or an empty new name, with a hint', async () => {
    const w = await mountPage(PROPOSED)
    expect(w.find('.confirm-all').attributes('disabled')).toBeDefined()
    expect(w.find('.confirm-hint').exists()).toBe(true)
    await w.findAll('.choice')[2].setValue('ignore')
    expect(w.find('.confirm-all').attributes('disabled')).toBeUndefined()
    await w.find('.new-name').setValue('   ')
    expect(w.find('.confirm-all').attributes('disabled')).toBeDefined()
    await w.find('.new-name').setValue('Private')
    expect(w.find('.confirm-all').attributes('disabled')).toBeUndefined()
    expect(w.find('.confirm-hint').exists()).toBe(false)
  })

  it('posts every row as an id, a new name or ignore, then reloads', async () => {
    const w = await mountPage(PROPOSED)
    await w.findAll('.choice')[2].setValue('id:2')
    await w.find('.new-name').setValue(' Private ')
    post()
    axios.get.mockClear()
    await w.find('.confirm-all').trigger('click')
    await flushPromises()
    expect(lastPost()).toEqual(['/api/networks/confirm', { items: [
      { device: 'ccr', list: 'private', network: { new: 'Private' } },
      { device: 'ccr', list: 'cams', network: 1 },
      { device: 'ccr', list: 'tv', network: 2 },
    ] }])
    expect(axios.get).toHaveBeenCalledWith('/api/networks')
    await w.findAll('.choice')[2].setValue('ignore')
    post()
    await w.find('.confirm-all').trigger('click')
    expect(lastPost()[1].items[2].network).toBe('ignore')
  })

  it('keeps what the user picked when the page reloads', async () => {
    const w = await mountPage(PROPOSED)
    await w.findAll('.choice')[2].setValue('id:2')
    await w.find('.new-name').setValue('Mine')
    post()
    await w.find('#name-2').setValue('IoT 2')
    await w.findAll('.rename')[1].trigger('click')
    await flushPromises()
    expect(w.findAll('.choice')[2].element.value).toBe('id:2')
    expect(w.find('.new-name').element.value).toBe('Mine')
  })

  it('does not mark a router new when it is only unknown', async () => {
    const w = await mountPage({ ...PROPOSED, devices: [{ ...PROPOSED.devices[0], state: 'ok' }, PROPOSED.devices[1]] })
    expect(w.find('.new-router').exists()).toBe(false)
  })
})

describe('NetworksPage networks', () => {
  it('shows each network with its members, states and warnings', async () => {
    const w = await mountPage()
    const nets = w.findAll('.network')
    expect(nets.map(n => n.find('.network-name').element.value)).toEqual(['Guests', 'IoT'])
    expect(nets[0].find('.rules-count').text()).toBe('2 master rules use it')
    expect(nets[0].find('.missing-on').text()).toBe('Not on ap3: master rules on this network are not written there.')
    expect(nets[1].find('.missing-on').exists()).toBe(false)
    expect(nets[1].find('.no-members').exists()).toBe(true)
    const rows = nets[0].findAll('.member')
    expect(rows[0].find('[data-label=List]').text()).toBe('guests')
    expect(rows[0].find('[data-label=VLANs]').text()).toBe('141')
    expect(rows.map(r => r.find('.member-state').text())).toEqual(['ok', 'stale: the list is not on the router'])
  })

  it('says rule in the singular for one master rule', async () => {
    const w = await mountPage({ ...BODY, networks: [{ ...BODY.networks[0], rules: 1 }] })
    expect(w.find('.rules-count').text()).toBe('1 master rule uses it')
  })

  it.each([
    [{ state: 'gone' }, 'the router is no longer configured'],
    [{ state: 'unknown' }, 'networks unknown'],
    [{ vlan_ids: [], ssids: [] }, 'no VLAN or SSID: no datapath assigns this list'],
    [{ vlan_ids: [], ssids: ['x'] }, 'ok'],
    [{ vlan_ids: [5], ssids: [] }, 'ok'],
  ])('words the state of a member %j', async (over, text) => {
    const w = await mountPage({ ...BODY, networks: [{ ...BODY.networks[0], members: [member('ccr', 'guests', over)] }] })
    expect(w.find('.member-state').text()).toBe(text)
  })

  it('creates a network, clears the name and reloads', async () => {
    const w = await mountPage()
    expect(w.find('.create').attributes('disabled')).toBeDefined()
    await w.find('.create-name').setValue(' Cameras ')
    post()
    await w.find('.create-form').trigger('submit')
    await flushPromises()
    expect(lastPost()).toEqual(['/api/networks', { name: ' Cameras ' }])
    expect(w.find('.create-name').element.value).toBe('')
  })

  it('keeps the typed name and says why when the name is taken', async () => {
    const w = await mountPage()
    await w.find('.create-name').setValue('Guests')
    reject('network_name_taken')
    await w.find('.create-form').trigger('submit')
    await flushPromises()
    expect(w.find('.alert-danger').text()).toBe('That name is already used by another network.')
    expect(w.find('.create-name').element.value).toBe('Guests')
  })

  it('renames only when the name changed and is not blank', async () => {
    const w = await mountPage()
    const button = () => w.find('.rename')
    expect(button().attributes('disabled')).toBeDefined()
    await w.find('.network-name').setValue('  ')
    expect(button().attributes('disabled')).toBeDefined()
    await w.find('.network-name').setValue('Hosté')
    expect(button().attributes('disabled')).toBeUndefined()
    post()
    await button().trigger('click')
    await flushPromises()
    expect(lastPost()).toEqual(['/api/networks/update', { id: 1, name: 'Hosté' }])
  })

  it('blocks deleting a network that master rules use, and asks before deleting another', async () => {
    const w = await mountPage()
    const [used, free] = w.findAll('.remove')
    expect(used.attributes('disabled')).toBeDefined()
    expect(used.attributes('title')).toBe('Master rules use this network')
    expect(free.attributes('title')).toBe('')
    const ask = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
    await free.trigger('click')
    expect(axios.post).not.toHaveBeenCalled()
    post()
    await free.trigger('click')
    await flushPromises()
    expect(ask).toHaveBeenLastCalledWith('Delete the network IoT? Its lists go back to "to confirm".')
    expect(lastPost()).toEqual(['/api/networks/delete', { id: 2 }])
    ask.mockRestore()
  })

  it('moves a member to another network and unassigns it', async () => {
    const w = await mountPage()
    const select = w.find('.move')
    expect(select.findAll('option').map(o => o.text())).toEqual(['Move to', 'IoT'])
    post()
    await select.setValue('2')
    await flushPromises()
    expect(lastPost()).toEqual(['/api/networks/member', { device: 'ccr', list: 'guests', network: 2 }])
    post()
    await w.find('.unassign').trigger('click')
    await flushPromises()
    expect(lastPost()).toEqual(['/api/networks/member/delete', { device: 'ccr', list: 'guests' }])
  })

  it('cannot move when there is no other network', async () => {
    const w = await mountPage({ ...BODY, networks: [BODY.networks[0]] })
    expect(w.find('.move').attributes('disabled')).toBeDefined()
  })

  it('shows the server code in words, or the server text, and the busy state ends', async () => {
    const w = await mountPage()
    reject('network_taken_on_device', 409)
    await w.find('.unassign').trigger('click')
    await flushPromises()
    expect(w.find('.alert-danger').text()).toBe('That router already has another list in this network.')
    reject('something else')
    await w.find('.unassign').trigger('click')
    await flushPromises()
    expect(w.find('.alert-danger').text()).toBe('something else')
    expect(w.find('.unassign').attributes('disabled')).toBeUndefined()
  })
})

describe('NetworksPage routers', () => {
  it('lists the interface lists of a router with the network each belongs to', async () => {
    const w = await mountPage()
    const lists = w.findAll('.router-list')
    expect(lists.map(r => [r.find('td').text(), r.find('[data-label=Network]').text()])).toEqual([
      ['guests', 'Guests'], ['LAN', 'ignored'], ['cams', 'not confirmed'],
    ])
    expect(lists[0].find('[data-label=Interfaces]').text()).toBe('2')
  })

  it('warns about a VLAN that has no interface list and about a router that was not read', async () => {
    const w = await mountPage()
    expect(w.findAll('.unlisted').map(p => p.text())).toEqual([
      'VLAN 300 (cam) has no interface list on ccr.',
      'VLAN 301 has no interface list on ccr.',
    ])
    expect(w.find('.networks-unknown').text()).toContain('Networks unknown')
    expect(w.findAll('.router')[1].find('table').exists()).toBe(false)
  })

  it('shows nothing for a router with no lists', async () => {
    const w = await mountPage({ ...BODY, devices: [{ name: 'x', state: 'ok', lists: [], unlisted: [] }] })
    expect(w.find('.router table').exists()).toBe(false)
    expect(w.find('.networks-unknown').exists()).toBe(false)
  })
})

describe('NetworksPage empty interface list', () => {
  const EMPTY_MEMBER = (over = {}) => member('ccr', 'guests', { vlan_ids: [], ssids: [], interfaces: [], ...over })
  const withMembers = (members, unlisted = BODY.devices[0].unlisted) => ({
    ...BODY,
    networks: [{ ...BODY.networks[0], members }, BODY.networks[1]],
    devices: [{ ...BODY.devices[0], unlisted }, BODY.devices[1]],
  })

  it('names the router, the list and the unlisted VLANs of that router', async () => {
    const w = await mountPage(withMembers([EMPTY_MEMBER()]))
    expect(w.findAll('.empty-list').map(p => p.text())).toEqual([
      'Patyk found no VLAN, SSID or AP interface for the interface list guests on ccr, so rules on it may match nothing there (VLANs without an interface list: 300 (cam), 301). Check that interface-list is set on the datapath.',
    ])
    expect(w.find('.member-state').text()).toBe('no VLAN or SSID: no datapath assigns this list')
  })

  it('leaves out the VLAN part when the router has none and shows the line for a network without rules', async () => {
    const body = withMembers([EMPTY_MEMBER()], [])
    body.networks[0].rules = 0
    const w = await mountPage(body)
    expect(w.find('.empty-list').text()).toBe('Patyk found no VLAN, SSID or AP interface for the interface list guests on ccr, so rules on it may match nothing there. Check that interface-list is set on the datapath.')
  })

  it('has no line for a list with a VLAN, an SSID or an interface, nor for a stale or unknown member', async () => {
    const w = await mountPage(withMembers([
      EMPTY_MEMBER({ vlan_ids: [141] }),
      EMPTY_MEMBER({ list: 'b', ssids: ['x'] }),
      EMPTY_MEMBER({ list: 'c', interfaces: ['w1'] }),
      EMPTY_MEMBER({ list: 'd', state: 'stale' }),
      EMPTY_MEMBER({ list: 'e', state: 'unknown' }),
      EMPTY_MEMBER({ list: 'f', state: 'gone' }),
    ]))
    expect(w.find('.empty-list').exists()).toBe(false)
  })
})

describe('NetworksPage refresh', () => {
  const FAILED = { ...BODY, devices: [{ ...BODY.devices[0], read_failed: true }, BODY.devices[1]] }

  // a GET that answers per URL; `refreshing` resolves the refresh call
  function route(networks, refreshed = () => Promise.resolve({ data: [] })) {
    axios.get.mockImplementation(url => (url === '/api/candidates/refresh' ? refreshed() : Promise.resolve({ data: networks() })))
  }

  it('rereads the routers, then the page; the button is disabled and labelled meanwhile', async () => {
    const w = await mountPage()
    let done
    route(() => BODY, () => new Promise(resolve => { done = resolve }))
    axios.get.mockClear()
    await w.find('.refresh').trigger('click')
    expect(axios.get.mock.calls.map(c => c[0])).toEqual(['/api/candidates/refresh'])
    expect(w.find('.refresh').text()).toBe('Refreshing…')
    expect(w.find('.refresh').attributes('disabled')).toBeDefined()
    expect(w.find('.create').attributes('disabled')).toBeDefined()
    done({ data: [] })
    await flushPromises()
    expect(axios.get.mock.calls.map(c => c[0])).toEqual(['/api/candidates/refresh', '/api/networks'])
    expect(w.find('.refresh').text()).toBe('Refresh')
    expect(w.find('.refresh').attributes('disabled')).toBeUndefined()
  })

  it('shows an HTTP error and is usable again', async () => {
    const w = await mountPage()
    route(() => BODY, () => Promise.reject({ response: { data: { error: 'boom' } }, message: 'bad' }))
    await w.find('.refresh').trigger('click')
    await flushPromises()
    expect(w.find('.alert-danger').text()).toBe('boom')
    expect(w.find('.refresh').text()).toBe('Refresh')
    expect(w.find('.refresh').attributes('disabled')).toBeUndefined()
  })

  it('names a router whose read failed until a good refresh, and clears an old error', async () => {
    const w = await mountPage(FAILED)
    expect(w.findAll('.read-failed').map(p => p.text())).toEqual(['Reading ccr failed at the last refresh; its data may be old.'])
    expect(w.find('[role=status] .read-failed').exists()).toBe(true)
    expect(w.find('.routers .read-failed').exists()).toBe(false)
    route(() => BODY, () => Promise.reject({ message: 'bad' }))
    await w.find('.refresh').trigger('click')
    await flushPromises()
    expect(w.find('.alert-danger').exists()).toBe(true)
    route(() => BODY)
    await w.find('.refresh').trigger('click')
    await flushPromises()
    expect(w.find('.alert-danger').exists()).toBe(false)
    expect(w.find('.read-failed').exists()).toBe(false)
  })

  it('is there to recover from a failed first load', async () => {
    const w = await mountPage(Object.assign(new Error('down'), { response: { data: { error: 'boom' } } }))
    route(() => BODY)
    await w.find('.refresh').trigger('click')
    await flushPromises()
    expect(w.find('.alert-danger').exists()).toBe(false)
    expect(w.findAll('.network')).toHaveLength(2)
  })

  it('keeps the choices, new names and unsaved renames', async () => {
    const w = await mountPage(PROPOSED)
    await w.findAll('.choice')[0].setValue('new')
    await w.find('.new-name').setValue('Mine')
    await w.findAll('.choice')[1].setValue('ignore')
    await w.find('.network-name').setValue('Typed')
    route(() => PROPOSED)
    await w.find('.refresh').trigger('click')
    await flushPromises()
    expect(w.findAll('.choice').map(s => s.element.value)).toEqual(['new', 'ignore', ''])
    expect(w.find('.new-name').element.value).toBe('Mine')
    expect(w.find('.network-name').element.value).toBe('Typed')
    expect(w.findAll('.network-name')[1].element.value).toBe('IoT')
  })

  it('takes the new name of a network the user did not touch and shows a saved rename', async () => {
    const w = await mountPage()
    route(() => ({ ...BODY, networks: [{ ...BODY.networks[0], name: 'Visitors' }, BODY.networks[1]] }))
    await w.find('.refresh').trigger('click')
    await flushPromises()
    expect(w.find('.network-name').element.value).toBe('Visitors')
    await w.find('.network-name').setValue('Saved')
    post()
    route(() => ({ ...BODY, networks: [{ ...BODY.networks[0], name: 'Saved' }, BODY.networks[1]] }))
    await w.find('.rename').trigger('click')
    await flushPromises()
    expect(w.find('.network-name').element.value).toBe('Saved')
    expect(w.find('.rename').attributes('disabled')).toBeDefined()
  })
  it('follows a proposal that changed for a row the user did not touch', async () => {
    const first = { ...BODY, proposals: [proposal('ccr', 'guests', 'new', { new: 'guests' }, { vlan_ids: [], ssids: [] })], pending: 1 }
    const w = await mountPage(first)
    expect(w.find('.choice').element.value).toBe('new')
    route(() => ({ ...BODY, proposals: [proposal('ccr', 'guests', 'same_vlan', 1)], pending: 1 }))
    await w.find('.refresh').trigger('click')
    await flushPromises()
    expect(w.find('.choice').element.value).toBe('id:1')
    expect(w.find('.new-name').exists()).toBe(false)
    post()
    await w.find('.confirm-all').trigger('click')
    expect(lastPost()).toEqual(['/api/networks/confirm', { items: [{ device: 'ccr', list: 'guests', network: 1 }] }])
  })

  it('drops a chosen network that no longer exists, keeps a changed choice of one that does', async () => {
    const two = { ...PROPOSED, proposals: [PROPOSED.proposals[0], PROPOSED.proposals[1]], pending: 2 }
    const w = await mountPage(two)
    await w.findAll('.choice')[0].setValue('id:2')
    await w.findAll('.choice')[1].setValue('id:1')
    route(() => ({ ...two, networks: [BODY.networks[0]] }))
    await w.find('.refresh').trigger('click')
    await flushPromises()
    expect(w.findAll('.choice').map(s => s.element.value)).toEqual(['new', 'id:1'])
  })

  // every combination of what the user changed in a row and what the refresh does to its proposal
  const NEW_A = () => proposal('ccr', 'guests', 'new', { new: 'a' }, { vlan_ids: [], ssids: [] })
  const NEW_B = () => proposal('ccr', 'guests', 'new', { new: 'b' }, { vlan_ids: [], ssids: [] })
  const SAME_1 = () => proposal('ccr', 'guests', 'same_vlan', 1)
  const SAME_2 = () => proposal('ccr', 'guests', 'same_vlan', 2)
  const choose = v => async w => { await w.find('.choice').setValue(v) }
  const typeName = v => async w => { await w.find('.new-name').setValue(v) }
  const nothing = async () => {}
  it.each([
    ['untouched, proposal unchanged', NEW_A, nothing, NEW_A, 2, ['new', 'a']],
    ['untouched, proposal changes to another new name', NEW_A, nothing, NEW_B, 2, ['new', 'b']],
    ['untouched, proposal changes to a network', NEW_A, nothing, SAME_1, 2, ['id:1', '']],
    ['untouched, proposal changes from a network to a new name', SAME_1, nothing, NEW_A, 2, ['new', 'a']],
    ['choice changed, proposal changes', NEW_A, choose('id:2'), SAME_1, 2, ['id:2', 'a']],
    ['choice changed to ignore, proposal unchanged', NEW_A, choose('ignore'), NEW_A, 2, ['ignore', 'a']],
    ['chosen network deleted', NEW_A, choose('id:2'), NEW_A, 1, ['new', 'a']],
    ['chosen network deleted, proposal changes', NEW_A, choose('id:2'), SAME_1, 1, ['id:1', '']],
    ['name typed, proposal unchanged', NEW_A, typeName('Mine'), NEW_A, 2, ['new', 'Mine']],
    ['name typed, proposal changes to another new name', NEW_A, typeName('Mine'), NEW_B, 2, ['new', 'Mine']],
    ['name typed, proposal changes to a network', NEW_A, typeName('Mine'), SAME_1, 2, ['new', 'Mine']],
    ['new chosen and named on a row proposed a network, proposal changes', SAME_1, async w => { await choose('new')(w); await typeName('Mine')(w) }, SAME_2, 2, ['new', 'Mine']],
    ['proposed network was deleted, untouched', SAME_2, nothing, NEW_A, 1, ['new', 'a']],
  ])('preselect: %s', async (_, first, act, second, networkCount, [wantChoice, wantName]) => {
    const page = (p, count) => ({ ...BODY, networks: BODY.networks.slice(0, count), proposals: [p()], pending: 1 })
    const w = await mountPage(page(first, 2))
    await act(w)
    route(() => page(second, networkCount))
    await w.find('.refresh').trigger('click')
    await flushPromises()
    expect(w.find('.choice').element.value).toBe(wantChoice)
    if (wantChoice === 'new') expect(w.find('.new-name').element.value).toBe(wantName)
    else expect(w.find('.new-name').exists()).toBe(false)
  })

  it('hides the read-failed lines while refreshing, so a repeated failure is announced again', async () => {
    const failed = { ...BODY, devices: [{ ...BODY.devices[0], read_failed: true }, { ...BODY.devices[1], read_failed: true }] }
    const w = await mountPage(failed)
    expect(w.findAll('.read-failed').map(p => p.text())).toEqual([
      'Reading ccr failed at the last refresh; its data may be old.',
      'Reading ax3 failed at the last refresh.',
    ])
    let done
    route(() => failed, () => new Promise(resolve => { done = resolve }))
    await w.find('.refresh').trigger('click')
    expect(w.find('.read-failed').exists()).toBe(false)
    done({ data: [] })
    await flushPromises()
    expect(w.findAll('.read-failed')).toHaveLength(2)
  })

  it('announces an error', async () => {
    const w = await mountPage(Object.assign(new Error('down'), { response: { data: { error: 'boom' } } }))
    expect(w.find('.alert-danger').attributes('role')).toBe('alert')
  })

  it('shows a rename typed with spaces as saved', async () => {
    const w = await mountPage()
    await w.find('.network-name').setValue('  Hosté ')
    post()
    route(() => ({ ...BODY, networks: [{ ...BODY.networks[0], name: 'Hosté' }, BODY.networks[1]] }))
    await w.find('.rename').trigger('click')
    await flushPromises()
    expect(w.find('.network-name').element.value).toBe('Hosté')
    route(() => ({ ...BODY, networks: [{ ...BODY.networks[0], name: 'Elsewhere' }, BODY.networks[1]] }))
    await w.find('.refresh').trigger('click')
    await flushPromises()
    expect(w.find('.network-name').element.value).toBe('Elsewhere')
  })

  it('shows the error of a page load that fails after a good refresh, and is usable again', async () => {
    const w = await mountPage()
    route(() => { throw Object.assign(new Error('down'), { response: { data: { error: 'late' } } }) })
    await w.find('.refresh').trigger('click')
    await flushPromises()
    expect(w.find('.alert-danger').text()).toBe('late')
    expect(w.find('.refresh').attributes('disabled')).toBeUndefined()
  })
})

describe('NetworksPage link and tokens', () => {
  const LINKS = { ...BODY, links: [{ rule: 'a', interface: 'guests', network: 1 }, { rule: 'b', interface: 'iot', network: 2 }] }
  const PREVIEW = { state: 's1', master_changes: ['guests -> network Guests'], verdict_changes: [], devices: [{ device: 'ccr', ops: [] }] }

  it('words one or many rules', async () => {
    expect((await mountPage(LINKS)).find('.links p').text()).toContain('2 master rules name interface lists')
    const one = await mountPage({ ...BODY, links: [LINKS.links[0]] })
    expect(one.find('.links p').text()).toContain('1 master rule names an interface list')
  })

  it('previews, then applies with the state and the accepted verdicts, and reloads', async () => {
    const w = await mountPage(LINKS)
    post({ data: PREVIEW })
    await w.find('.link').trigger('click')
    await flushPromises()
    expect(lastPost()).toEqual(['/api/networks/link', { dry_run: true }])
    const dialog = w.findComponent(PlanDialog)
    expect(dialog.props('title')).toBe('Link master rules to networks')
    expect(w.find('.master-changes').text()).toBe('guests -> network Guests')
    post()
    axios.get.mockClear()
    dialog.vm.$emit('confirm', true)
    await flushPromises()
    expect(lastPost()).toEqual(['/api/networks/link', { confirm: true, state: 's1', accept_verdict_changes: true }])
    expect(w.findComponent(PlanDialog).exists()).toBe(false)
    expect(axios.get).toHaveBeenCalledWith('/api/networks')
  })

  it('cancels the preview', async () => {
    const w = await mountPage(LINKS)
    post({ data: PREVIEW })
    await w.find('.link').trigger('click')
    await flushPromises()
    w.findComponent(PlanDialog).vm.$emit('cancel')
    await flushPromises()
    expect(w.findComponent(PlanDialog).exists()).toBe(false)
  })

  it('shows a failed preview', async () => {
    const w = await mountPage(LINKS)
    reject('master not initialised', 409)
    await w.find('.link').trigger('click')
    await flushPromises()
    expect(w.find('.alert-danger').text()).toBe('master not initialised')
    expect(w.findComponent(PlanDialog).exists()).toBe(false)
  })

  it('shows the new plan when the routers changed since the preview', async () => {
    const w = await mountPage(LINKS)
    post({ data: PREVIEW })
    await w.find('.link').trigger('click')
    await flushPromises()
    axios.post.mockRejectedValueOnce({ response: { status: 409, data: { error: 'stale', preview: { ...PREVIEW, state: 's2' } } } })
    w.findComponent(PlanDialog).vm.$emit('confirm', false)
    await flushPromises()
    const dialog = w.findComponent(PlanDialog)
    expect(dialog.props('preview').state).toBe('s2')
    expect(dialog.props('notice')).toBe('The routers changed since the preview; review the new plan.')
  })

  it('names the routers that failed, and any other error as it is', async () => {
    const w = await mountPage(LINKS)
    post({ data: PREVIEW })
    await w.find('.link').trigger('click')
    await flushPromises()
    axios.post.mockRejectedValueOnce({ response: { status: 502, data: { error: 'router error', results: [{ device: 'ax3', error: 'router error' }, { device: 'ccr', verified: false }] } } })
    w.findComponent(PlanDialog).vm.$emit('confirm', false)
    await flushPromises()
    expect(w.find('.alert-danger').text()).toBe('Not applied on: ax3 (router error), ccr (not verified).')
    expect(w.findComponent(PlanDialog).exists()).toBe(false)
    post({ data: PREVIEW })
    await w.find('.link').trigger('click')
    await flushPromises()
    reject('boom', 500)
    w.findComponent(PlanDialog).vm.$emit('confirm', false)
    await flushPromises()
    expect(w.find('.alert-danger').text()).toBe('boom')
  })

  it('says how many master rules reference a deleted network', async () => {
    const one = await mountPage({ ...BODY, unknown_tokens: ['@7'] })
    expect(one.find('.unknown-tokens').text()).toContain('1 master rule references a deleted network')
    expect(one.find('.unknown-tokens').text()).toContain('edit or delete it')
    const two = await mountPage({ ...BODY, unknown_tokens: ['@7', '@8'] })
    expect(two.find('.unknown-tokens').text()).toContain('2 master rules reference a deleted network')
    expect(two.find('.unknown-tokens').text()).toContain('edit or delete them')
  })
})

describe('NetworksPage router names that differ in punctuation', () => {
  it('keeps their choices and ids apart', async () => {
    const body = {
      ...EMPTY,
      devices: ['ap 1', 'ap-1'].map(name => ({ name, state: 'new', lists: [], unlisted: [] })),
      proposals: ['ap 1', 'ap-1'].map(name => proposal(name, 'private', 'new', null)),
      pending: 2,
    }
    const w = await mountPage(body)
    const [first, second] = w.findAll('select.choice')
    expect(first.attributes('id')).not.toBe(second.attributes('id'))
    await first.setValue('ignore')
    expect(second.element.value).toBe('')
  })
})
