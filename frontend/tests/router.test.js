import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import router from '@/router'

const TEST_ROUTES = ['ChunkTest', 'Variant', 'Boom', 'NoMsg'] // string[]; added by the stale chunk tests below, which may run first

describe('router', () => {
  it.each([
    ['/', 'Menu'],
    ['/candidates', 'WIfi Candidates'],
    ['/acl', 'ACL'],
    ['/ACL', 'ACL'],
    ['/acl/import', 'ImportMaster'],
    ['/acl/raw', 'RawACL'],
    ['/networks', 'Networks'],
    ['/acl/master/new', 'NewMasterRule'],
    ['/acl/master/0a1b', 'EditMasterRule'],
    ['/edit/r1/*1', 'EditRule'],
    ['/history', 'History'],
    ['/configuration', 'Configuration'],
  ])('%s resolves to %s', (path, name) => {
    expect(router.resolve(path).name).toBe(name)
  })

  it.each([
    ['Menu', () => import('@/MenuPage.vue')],
    ['WIfi Candidates', () => import('@/Candidates.vue')],
    ['ACL', () => import('@/ACLPage.vue')],
    ['RawACL', () => import('@/RawACL.vue')],
    ['Networks', () => import('@/NetworksPage.vue')],
    ['NewMasterRule', () => import('@/EditMasterRule.vue')],
    ['EditMasterRule', () => import('@/EditMasterRule.vue')],
    ['ImportMaster', () => import('@/ImportPage.vue')],
    ['EditRule', () => import('@/EditRule.vue')],
    ['History', () => import('@/HistoryPage.vue')],
    ['Configuration', () => import('@/Configuration.vue')],
  ])('route %s loads the right component', async (name, expected) => {
    const record = router.getRoutes().find(r => r.name === name)
    expect((await record.components.default()).default).toBe((await expected()).default)
  })

  it('has no routes besides the mapped ones', () => {
    const names = router.getRoutes().map(r => r.name).filter(n => !TEST_ROUTES.includes(n))
    expect(names.sort()).toEqual(['ACL', 'Configuration', 'EditMasterRule', 'EditRule', 'History', 'ImportMaster', 'Menu', 'Networks', 'NewMasterRule', 'RawACL', 'WIfi Candidates'])
  })

  it('passes device and rule id as params', () => {
    expect(router.resolve('/edit/r1/*1').params).toEqual({ device: 'r1', ruleId: '*1' })
  })
})

describe('stale chunk recovery', () => {
  const assign = vi.fn()
  const stale = new TypeError('Failed to fetch dynamically imported module: /assets/HistoryPage-abc.js')
  const route = { path: '/chunk-test', component: () => Promise.reject(stale) }

  beforeEach(() => {
    assign.mockClear()
    window.name = ''
    vi.stubGlobal('location', { assign })
    if (!router.hasRoute('ChunkTest')) router.addRoute({ ...route, name: 'ChunkTest' })
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('does a full page load of the target route when a chunk fails to load', async () => {
    await router.push('/chunk-test?x=1').catch(() => {})
    expect(assign).toHaveBeenCalledExactlyOnceWith('/chunk-test?x=1')
  })

  it.each([
    ['Chromium', 'Failed to fetch dynamically imported module: /a.js'],
    ['Firefox', 'error loading dynamically imported module: /a.js'],
    ['Safari', 'Importing a module script failed.'],
    ['Vite CSS', 'Unable to preload CSS for /assets/x.css'],
  ])('reloads on the %s wording', async (_, msg) => {
    router.addRoute({ name: 'Variant', path: '/variant', component: () => Promise.reject(new TypeError(msg)) })
    await router.push('/variant').catch(() => {})
    expect(assign).toHaveBeenCalledExactlyOnceWith('/variant')
    router.removeRoute('Variant')
  })

  it('reloads only once when site storage is blocked and the chunk stays missing', async () => {
    const blocked = () => { throw new DOMException('blocked', 'SecurityError') }
    vi.spyOn(window, 'sessionStorage', 'get').mockImplementation(blocked)
    vi.spyOn(window, 'localStorage', 'get').mockImplementation(blocked)
    await router.push('/chunk-test').catch(() => {})
    await router.push('/chunk-test').catch(() => {})
    expect(assign).toHaveBeenCalledTimes(1)
    await expect(router.push('/history')).resolves.not.toThrow()
  })

  it('keeps the loop guard across the reload itself', async () => {
    await router.push('/chunk-test').catch(() => {})
    expect(window.name).toBe('chunk-reload:')
  })

  it("keeps the tab's own name behind the guard and restores it after a navigation", async () => {
    window.name = 'my-tab'
    await router.push('/chunk-test').catch(() => {})
    expect(window.name).toBe('chunk-reload:my-tab')
    await router.push('/history')
    expect(window.name).toBe('my-tab')
  })

  it("does not touch the tab's own name when nothing failed", async () => {
    window.name = 'my-tab'
    await router.push('/configuration')
    expect(window.name).toBe('my-tab')
  })

  it('does not reload a second time in a row', async () => {
    await router.push('/chunk-test').catch(() => {})
    await router.push('/chunk-test').catch(() => {})
    expect(assign).toHaveBeenCalledTimes(1)
  })

  it('allows a new reload after a navigation succeeded', async () => {
    await router.push('/chunk-test').catch(() => {})
    await router.push('/history')
    await router.push('/chunk-test').catch(() => {})
    expect(assign).toHaveBeenCalledTimes(2)
  })

  it('ignores errors that are not chunk load failures', async () => {
    router.addRoute({ name: 'Boom', path: '/boom', component: () => Promise.reject(new Error('boom')) })
    await router.push('/boom').catch(() => {})
    expect(assign).not.toHaveBeenCalled()
    router.addRoute({ name: 'NoMsg', path: '/nomsg', component: () => Promise.reject(undefined) })
    await router.push('/nomsg').catch(() => {})
    expect(assign).not.toHaveBeenCalled()
  })
})
