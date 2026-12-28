import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises, RouterLinkStub } from '@vue/test-utils'
import { createRouter, createMemoryHistory } from 'vue-router'
import axios from 'axios'
import MenuPage from '@/MenuPage.vue'
import MacCheck from '@/MacCheck.vue'
import App from '@/App.vue'
import { names, routers } from '@/networks'
import { readFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'
import { trim, readSources, VENDOR, OUTPUT } from '../scripts/trim-bootstrap.mjs'

describe('MenuPage', () => {
  const NETWORKS = { networks: [], pending: 0 }
  const mountMenu = async (reply = Promise.resolve({ data: NETWORKS })) => {
    axios.get.mockReturnValueOnce(reply)
    const w = mount(MenuPage, { global: { stubs: { RouterLink: RouterLinkStub, MacCheck: true } } })
    await flushPromises()
    return w
  }

  it('links to the pages', async () => {
    const w = await mountMenu()
    const targets = w.findAllComponents(RouterLinkStub).map(l => l.props('to'))
    expect(targets).toEqual(['/candidates', '/acl', '/networks', '/history', '/configuration'])
    expect(w.text()).toContain('The Patyk')
  })

  it('shows no banner when every list has a network, or when the networks cannot be read', async () => {
    expect((await mountMenu()).find('.pending-networks').exists()).toBe(false)
    const w = await mountMenu(Promise.reject(new Error('down')))
    expect(w.find('.pending-networks').exists()).toBe(false)
    expect(console.error).toHaveBeenCalled()
  })

  it.each([
    [1, '1 interface list needs a network'],
    [6, '6 interface lists need a network'],
  ])('links to the Networks page when %i lists wait for a network', async (pending, text) => {
    const w = await mountMenu(Promise.resolve({ data: { networks: [], pending } }))
    const banner = w.find('.pending-networks')
    expect(banner.text()).toBe(text)
    expect(banner.findComponent(RouterLinkStub).props('to')).toBe('/networks')
  })

  it('has the MAC check above the buttons', () => {
    axios.get.mockResolvedValueOnce({ data: { networks: [], pending: 0 } })
    const w = mount(MenuPage, { global: { stubs: { RouterLink: RouterLinkStub, MacCheck: true } } })
    expect(w.findComponent(MacCheck).exists()).toBe(true)
  })
})

describe('App shell', () => {
  const mountApp = async (options = {}) => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: ['/', '/candidates', '/acl', '/networks', '/history', '/configuration'].map(path => ({ path, component: { template: '<h1>page</h1>' } })),
    })
    router.push('/acl')
    await router.isReady()
    return { router, w: mount(App, { global: { plugins: [router] }, ...options }) }
  }

  it('has a skip link to main, landmarks and the six links', async () => {
    const { w } = await mountApp()
    expect(w.find('a.skip-link').attributes('href')).toBe('#main')
    expect(w.find('main#main').text()).toBe('page')
    expect(w.findAll('header nav[aria-label=Main] a').map(a => a.attributes('href'))).toEqual(['/', '/candidates', '/acl', '/networks', '/history', '/configuration'])
  })

  it('loads the network names once the shell is up, and logs a failure', async () => {
    axios.get.mockResolvedValueOnce({ data: { networks: [{ id: 1, token: '@1', name: 'Guests' }], pending: 0 } })
    await mountApp()
    await flushPromises()
    expect(axios.get).toHaveBeenCalledWith('/api/networks')
    expect(names['@1']).toBe('Guests')
    axios.get.mockRejectedValueOnce(new Error('down'))
    await mountApp()
    await flushPromises()
    expect(console.error).toHaveBeenCalled()
  })

  it('says Patyk manages no router, on every page but Configuration, in a live region', async () => {
    axios.get.mockResolvedValueOnce({ data: { networks: [], devices: [] } })
    const { w, router } = await mountApp()
    await flushPromises()
    const banner = w.find('main [role=status] .no-routers')
    expect(banner.text()).toBe('Patyk is not managing any router. Set one up on the Configuration page.')
    expect(banner.find('a').attributes('href')).toBe('/configuration')
    await router.push('/configuration')
    expect(w.find('.no-routers').exists()).toBe(false)
    expect(w.find('main [role=status]').exists()).toBe(true)
    await router.push('/history')
    expect(w.find('.no-routers').exists()).toBe(true)
    routers.none = false
    await flushPromises()
    expect(w.find('.no-routers').exists()).toBe(false)
  })

  it('marks only the current page', async () => {
    const { w } = await mountApp()
    const current = w.findAll('a[aria-current=page]')
    expect(current.map(a => a.attributes('href'))).toEqual(['/acl'])
  })

  it('toggles the phone menu and closes it after navigation', async () => {
    const { w, router } = await mountApp()
    const button = w.find('button.shell-menu-button')
    expect(button.attributes('aria-expanded')).toBe('false')
    expect(w.find('#shell-links').classes()).not.toContain('open')
    await button.trigger('click')
    expect(button.attributes('aria-expanded')).toBe('true')
    expect(w.find('#shell-links').classes()).toContain('open')
    await router.push('/history')
    await flushPromises()
    expect(button.attributes('aria-expanded')).toBe('false')
    expect(w.find('#shell-links').classes()).not.toContain('open')
  })

  describe('dismissing the open phone menu', () => {
    const open = async () => {
      const { w } = await mountApp({ attachTo: document.body })
      await w.find('button.shell-menu-button').trigger('click')
      expect(w.find('#shell-links').classes()).toContain('open')
      return w
    }

    it('closes on Escape and returns focus to the Menu button', async () => {
      const w = await open()
      await w.find('#shell-links a').trigger('keydown', { key: 'Escape' })
      expect(w.find('#shell-links').classes()).not.toContain('open')
      expect(document.activeElement).toBe(w.find('button.shell-menu-button').element)
      w.unmount()
    })

    it('Escape with the menu closed does not move focus', async () => {
      const { w } = await mountApp({ attachTo: document.body })
      const link = w.find('#shell-links a')
      link.element.focus()
      await link.trigger('keydown', { key: 'Escape' })
      expect(document.activeElement).toBe(link.element)
      w.unmount()
    })

    it('closes on a click outside the nav but not on one inside it', async () => {
      const w = await open()
      await w.find('#shell-links a').trigger('click')
      expect(w.find('#shell-links').classes()).toContain('open')
      document.body.click()
      await w.vm.$nextTick()
      expect(w.find('#shell-links').classes()).not.toContain('open')
      w.unmount()
    })

    it('closes when focus moves out of the nav, and stays open for moves inside it or to nothing', async () => {
      const w = await open()
      const link = w.find('#shell-links a')
      await link.trigger('focusout', { relatedTarget: w.find('.theme-toggle').element })
      expect(w.find('#shell-links').classes()).toContain('open')
      await link.trigger('focusout', { relatedTarget: null })
      expect(w.find('#shell-links').classes()).toContain('open')
      await link.trigger('focusout', { relatedTarget: w.find('main').element })
      expect(w.find('#shell-links').classes()).not.toContain('open')
      w.unmount()
    })

    it('stops listening for outside clicks once unmounted', async () => {
      const w = await open()
      const vm = w.vm
      w.unmount()
      vm.menuOpen = true
      document.body.click()
      expect(vm.menuOpen).toBe(true)
    })
  })
})

describe('theme toggle', () => {
  const html = document.documentElement
  const errorHandler = vi.fn()
  const mountApp = () => mount(App, { global: { stubs: { RouterLink: RouterLinkStub, RouterView: true }, config: { errorHandler } } })
  const button = w => w.find('button.theme-toggle')

  beforeEach(() => {
    localStorage.clear()
    delete html.dataset.bsTheme
  })
  afterEach(() => vi.restoreAllMocks())

  it('starts from the theme the inline script chose', () => {
    html.dataset.bsTheme = 'light'
    const w = mountApp()
    expect(button(w).attributes('aria-pressed')).toBe('true')
    expect(button(w).text()).toBe('\u2600')
  })

  it('starts dark when the attribute is missing', () => {
    const w = mountApp()
    expect(button(w).attributes('aria-pressed')).toBe('false')
    expect(button(w).text()).toBe('\u263E')
  })

  it('has a name that does not change with the state', async () => {
    const w = mountApp()
    await button(w).trigger('click')
    expect(button(w).attributes('aria-label')).toBe('Light theme')
  })

  it('flips the theme on <html>, the pressed state and saves the choice', async () => {
    const w = mountApp()
    await button(w).trigger('click')
    expect(html.dataset.bsTheme).toBe('light')
    expect(button(w).attributes('aria-pressed')).toBe('true')
    expect(localStorage.getItem('patyk-theme')).toBe('light')
    await button(w).trigger('click')
    expect(html.dataset.bsTheme).toBe('dark')
    expect(button(w).attributes('aria-pressed')).toBe('false')
    expect(localStorage.getItem('patyk-theme')).toBe('dark')
  })

  it('still switches when site storage is blocked', async () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError')
    })
    const w = mountApp()
    await button(w).trigger('click')
    expect(html.dataset.bsTheme).toBe('light')
    expect(button(w).attributes('aria-pressed')).toBe('true')
    expect(errorHandler).not.toHaveBeenCalled()
  })
})

describe('inline theme script in index.html', () => {
  const source = readFileSync(join(__dirname, '..', 'index.html'), 'utf8')
  const inline = [...source.matchAll(/<script>([\s\S]*?)<\/script>/g)]
  const run = ({ stored, light = false, throws = false }) => {
    const document = { documentElement: { dataset: {} } }
    const localStorage = {
      getItem: key => {
        if (throws) throw new DOMException('blocked', 'SecurityError')
        return key === 'patyk-theme' ? stored ?? null : 'wrong key'
      },
    }
    const matchMedia = query => ({ matches: light && query === '(prefers-color-scheme: light)' })
    new Function('document', 'localStorage', 'matchMedia', inline[0][1])(document, localStorage, matchMedia)
    return document.documentElement.dataset.bsTheme
  }

  it('is the one tiny inline script, placed before any stylesheet', () => {
    expect(inline).toHaveLength(1)
    expect(inline[0][1].length).toBeLessThan(300)
    expect(source.indexOf('<script>')).toBeLessThan(source.search(/<link[^>]*stylesheet|<script type="module"/))
  })

  it.each([
    ['stored light beats an OS that prefers dark', { stored: 'light' }, 'light'],
    ['stored dark beats an OS that prefers light', { stored: 'dark', light: true }, 'dark'],
    ['garbage is ignored: OS light', { stored: 'blue', light: true }, 'light'],
    ['garbage is ignored: OS dark', { stored: 'blue' }, 'dark'],
    ['nothing stored: OS light', { light: true }, 'light'],
    ['nothing stored: OS dark', {}, 'dark'],
    ['blocked storage follows the OS', { throws: true, light: true }, 'light'],
    ['blocked storage and OS dark', { throws: true }, 'dark'],
  ])('%s', (_, input, theme) => {
    expect(run(input)).toBe(theme)
  })

  it('starts as dark in the markup for browsers without script', () => {
    expect(source).toMatch(/<html lang="en" data-bs-theme="dark">/)
  })
})

describe('no colour literals outside the token file', () => {
  const files = dir =>
    readdirSync(dir, { withFileTypes: true }).flatMap(e => (e.isDirectory() ? files(join(dir, e.name)) : [join(dir, e.name)]))
  // &#10003; style entities are not colours
  const LITERAL = /(?<!&)#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(/

  it('finds none in src/**/*.vue', () => {
    const hits = files(join(__dirname, '..', 'src'))
      .filter(f => f.endsWith('.vue'))
      .filter(f => LITERAL.test(readFileSync(f, 'utf8')))
    expect(hits).toEqual([])
  })

  it('does flag a hex, rgb and hsl literal but not an entity or an anchor', () => {
    expect(LITERAL.test('color: #ced4da')).toBe(true)
    expect(LITERAL.test('background: rgba(0,0,0,.5)')).toBe(true)
    expect(LITERAL.test('color: hsl(1 2% 3%)')).toBe(true)
    expect(LITERAL.test('&#10003; <a href="#main">')).toBe(false)
  })
})

describe('trimmed Bootstrap', () => {
  const read = path => readFileSync(path, 'utf8')

  it('is up to date with the templates', () => {
    const fresh = trim(read(VENDOR), readSources())
    expect(fresh === read(OUTPUT), 'bootstrap.trim.css is stale: run `node scripts/trim-bootstrap.mjs`').toBe(true)
  })

  it('keeps the rules for classes the templates use and drops the rest', () => {
    const out = read(OUTPUT)
    expect(out).toContain('.btn-primary{')
    expect(out).not.toContain('.lead{')
    expect(out).toContain('[data-bs-theme=dark]')
    expect(out).not.toContain('.carousel')
  })

  describe('trim()', () => {
    const css = `@charset "UTF-8";
/* c */ :root{--a: 1}
.used,.unused{color:red}
.unused{color:blue}
.used:not(.other),.used.gone{top:0}
.used>:not(.never):not(.nope){left:0}
a:is(.used, .unused) b{x:y}
.used::after{content:"}"}
@media (min-width: 1px){.used{y:z} .unused{y:z}}
@media (min-width: 2px){.unused{y:z}}
@keyframes spin{from{a:b}}
@keyframes lost{from{a:b}}
@keyframes lostspin{from{a:b}}
@keyframes used{from{a:b}}
.used{animation:fade 1s ease,spin .5s linear}
@keyframes fade{from{a:b}}
.empty{}`

    it('keeps the members whose classes all appear as words in the source', () => {
      const out = trim(css, 'class="used other spin"')
      expect(out).toContain(':root{--a: 1}\n')
      expect(out).toContain('.used{color:red}\n')
      expect(out).toContain('.used:not(.other){top:0}\n')
      expect(out).toContain('.used>:not(.never):not(.nope){left:0}\n')
      expect(out).not.toContain('.unused')
    })

    it('drops unused rules, empty media blocks, charset and comments', () => {
      const out = trim(css, 'class="used other"')
      expect(out).not.toMatch(/unused|gone|empty|charset|\/\* c/)
      expect(out).not.toContain('min-width: 2px')
    })

    it('keeps keyframes only when a kept rule animates with them (not by the word alone), and braces inside quotes do not end a block', () => {
      const out = trim(css, 'class="used"')
      expect(out).toContain('@media (min-width: 1px){\n.used{y:z}\n}\n')
      expect(out).toContain('@keyframes spin{from{a:b}}')
      expect(out).toContain('@keyframes fade{from{a:b}}')
      expect(out).not.toContain('lost')
      expect(out).not.toContain('@keyframes used')
      expect(out).toContain('.used::after{content:"}"}')
    })

    it('ignores class names that only appear in comments, not words after "://"', () => {
      const src = '/* \'ghost\' */ <!-- \'ghost2\' --> // \'ghost3\'\nhref="http://link" class="used link"\n/* multi\n\'ghost4\' */'
      const out = trim('.ghost,.ghost2,.ghost3,.ghost4,.link,.used{a:b}', src, [])
      expect(out.split('\n').slice(1).join('')).toBe('.link,.used{a:b}')
    })

    it('counts only class contexts: attributes, :class and string literals, not identifiers, tags or other attributes', () => {
      const src = 'const nav = 1; ref="nav" <h1 id="idonly"> el.active; const a = \'lit\'; const b = `tpl ${x}`; :class="{ dyn: ok }"'
      const out = trim('.nav,.h1,.idonly,.active,.lit,.tpl,.dyn{a:b}', src, [])
      expect(out.split('\n').slice(1).join('')).toBe('.lit,.tpl,.dyn{a:b}')
      expect(trim('.lit{a:b}', src, [])).toContain('.lit{a:b}')
      expect(trim('.tpl{a:b}', src, [])).toContain('.tpl{a:b}')
      expect(trim('.dyn{a:b}', src, [])).toContain('.dyn{a:b}')
    })

    it('keeps safelisted classes that no source names', () => {
      expect(trim('.show{a:b}', '', [])).not.toContain('.show')
      expect(trim('.show{a:b}', '', ['show'])).toContain('.show{a:b}')
    })

    it('fails loudly on unbalanced braces', () => {
      expect(() => trim('.a{b:c', '')).toThrow('unbalanced')
    })
  })
})
