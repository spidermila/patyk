import { describe, it, expect, vi, afterEach } from 'vitest'
import { mount, enableAutoUnmount } from '@vue/test-utils'
import PlanDialog from '@/PlanDialog.vue'
import { names } from '@/networks'

enableAutoUnmount(afterEach) // the dialog listens on window: a leftover instance would answer the next test's keys

const RULE = { id: 'm1', mac: '', interface: 'private', action: 'reject', comment: 'block' }
const CHANGE = {
  mac: 'AA:AA', interface: 'private',
  old: { verdict: 'reject', rule: RULE },
  new: { verdict: 'accept', rule: { id: 'm2', mac: 'AA:AA', interface: 'private', action: 'accept', comment: '' } },
}
const PREVIEW = {
  state: 's1',
  master_changes: [],
  verdict_changes: [],
  devices: [
    { device: 'ccr', ops: [{ cmd: '/a move *2 destination=*1' }, { cmd: '/a remove *4' }], verdict_changes: [] },
    { device: 'ax3', ops: [], verdict_changes: [] },
    { device: 'bad', error: 'router error' },
  ],
}

const mountDialog = (preview = PREVIEW) => mount(PlanDialog, { props: { preview, title: 'Do it' } })

describe('PlanDialog', () => {
  it('names its confirm button', () => {
    expect(mountDialog().find('.confirm').text()).toBe('Confirm')
    const w = mount(PlanDialog, { props: { preview: PREVIEW, title: 'Do it', confirmLabel: 'Remove device' } })
    expect(w.find('.confirm').text()).toBe('Remove device')
  })

  it('shows the title, each device with its commands, no changes, or its error', () => {
    const w = mountDialog()
    expect(w.find('.plan-title').text()).toBe('Do it')
    const devices = w.findAll('.plan-device')
    expect(devices[0].find('summary').text()).toBe('2 commands')
    expect(devices[0].find('details').attributes('open')).toBeUndefined()
    expect(devices[0].find('.commands').text()).toBe('/a move *2 destination=*1\n/a remove *4')
    expect(devices[1].find('.no-ops').exists()).toBe(true)
    expect(devices[1].find('.commands').exists()).toBe(false)
    expect(devices[2].find('.device-error').text()).toBe('router error')
    expect(w.find('.master-changes').exists()).toBe(false)
  })

  it('lists master changes', () => {
    const w = mountDialog({ ...PREVIEW, master_changes: ['master order changes'] })
    expect(w.find('.master-changes').text()).toBe('master order changes')
  })

  it('confirms straight away when no verdict changes exist', async () => {
    const w = mountDialog()
    expect(w.find('.verdict-changes').exists()).toBe(false)
    expect(w.find('.confirm').attributes('disabled')).toBeUndefined()
    await w.find('.confirm').trigger('click')
    expect(w.emitted('confirm')).toEqual([[false]])
  })

  it('shows one deduplicated table of verdict changes and blocks Confirm until they are accepted', async () => {
    const other = { ...CHANGE, mac: '', interface: '', old: { verdict: 'accept', rule: null }, new: { verdict: 'reject', rule: RULE } }
    const w = mountDialog({
      ...PREVIEW,
      verdict_changes: [CHANGE],
      devices: [
        { ...PREVIEW.devices[0], verdict_changes: [CHANGE, other] },
        { device: 'ax3', ops: [], verdict_changes: [CHANGE] },
        PREVIEW.devices[2],
      ],
    })
    const rows = w.findAll('.verdict-change').map(tr => tr.findAll('td').map(td => td.text().replace(/\s+/g, ' ')))
    expect(rows).toEqual([
      ['AA:AA', 'private', 'master, ccr, ax3: reject → accept (block (any MAC, private, reject) → AA:AA, private, accept)'],
      ['any other MAC', 'other interfaces', 'ccr: accept → reject (no rule → block (any MAC, private, reject))'],
    ])
    expect(w.find('.verdict-changes').classes()).toContain('alert-danger')
    expect(w.find('.verdict-changes').element.compareDocumentPosition(w.find('.plan-device').element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(w.find('.confirm').attributes('disabled')).toBeDefined()
    await w.find('.confirm').trigger('click')
    expect(w.emitted('confirm')).toBeUndefined()
    await w.find('.accept').setValue(true)
    expect(w.find('.confirm').attributes('disabled')).toBeUndefined()
    await w.find('.confirm').trigger('click')
    expect(w.emitted('confirm')).toEqual([[true]])
  })

  it('keeps different verdict flips of one point apart', () => {
    const back = { ...CHANGE, old: CHANGE.new, new: CHANGE.old }
    const w = mountDialog({ ...PREVIEW, verdict_changes: [CHANGE], devices: [{ device: 'ccr', ops: [], verdict_changes: [back] }] })
    expect(w.findAll('.verdict-item').map(i => i.text().split(' (')[0])).toEqual(['master: reject → accept', 'ccr: accept → reject'])
  })

  it('puts one MAC flipping on two interfaces in two rows', () => {
    const guests = { ...CHANGE, interface: 'guests' }
    const w = mountDialog({ ...PREVIEW, verdict_changes: [CHANGE, guests] })
    expect(w.findAll('.verdict-change').map(tr => tr.findAll('td').slice(0, 2).map(td => td.text()))).toEqual([
      ['AA:AA', 'private'],
      ['AA:AA', 'guests'],
    ])
  })

  it('keeps one flip apart when the routers decide it with different rules', () => {
    const extra = { id: '*9', mac: '', interface: 'private', action: 'reject', comment: 'old extra' }
    const decidedByExtra = { ...CHANGE, old: { verdict: 'reject', rule: extra } }
    const newExtra = { ...CHANGE, new: { verdict: 'accept', rule: { ...CHANGE.new.rule, comment: 'other' } } }
    const w = mountDialog({
      ...PREVIEW,
      devices: [
        { device: 'ccr', ops: [], verdict_changes: [CHANGE] },
        { device: 'ax3', ops: [], verdict_changes: [decidedByExtra] },
        { device: 'r3', ops: [], verdict_changes: [newExtra] },
        { device: 'r4', ops: [], verdict_changes: [CHANGE] },
      ],
    })
    expect(w.findAll('.verdict-item').map(i => i.text().replace(/\s+/g, ' '))).toEqual([
      'ccr, r4: reject → accept (block (any MAC, private, reject) → AA:AA, private, accept)',
      'ax3: reject → accept (old extra (any MAC, private, reject) → AA:AA, private, accept)',
      'r3: reject → accept (block (any MAC, private, reject) → other (AA:AA, private, accept))',
    ])
  })

  it('names the master moves readably and falls back to the id', () => {
    const rules = [{ id: 'm1', comment: 'block', interface: 'private', action: 'reject' }, { id: 'm2', comment: '', mac: 'AA:AA', interface: '', action: 'accept' }, { id: 'm4', comment: '', mac: '', interface: 'x', action: 'reject' }]
    const moves = [{ op: 'move', id: 'm2', before: 'm1' }, { op: 'move', id: 'zz', before: 'm2' }, { op: 'move', id: 'm4', before: 'zz' }]
    const w = mount(PlanDialog, { props: { preview: { ...PREVIEW, moves }, title: 'Do it', rules } })
    expect(w.findAll('.master-moves li').map(li => li.text())).toEqual([
      'move AA:AA, any interface, accept before block (any MAC, private, reject)',
      'move zz before AA:AA, any interface, accept',
      'move any MAC, x, reject before zz',
    ])
    expect(mountDialog().find('.master-moves').exists()).toBe(false)
    expect(mountDialog({ ...PREVIEW, moves: [] }).find('.master-moves').exists()).toBe(false)
  })

  it('warns that a router with an error is skipped', () => {
    expect(mountDialog().find('.device-skip').text()).toContain('still saved')
    expect(mountDialog({ ...PREVIEW, devices: [PREVIEW.devices[0]] }).find('.device-skip').exists()).toBe(false)
  })

  it('shows the notice and keeps Confirm disabled until the new plan is reviewed', async () => {
    const w = mount(PlanDialog, { props: { preview: PREVIEW, title: 'Do it', notice: 'The routers changed' } })
    expect(w.find('.notice').text()).toContain('The routers changed')
    expect(w.find('.confirm').attributes('disabled')).toBeDefined()
    await w.find('.confirm').trigger('click')
    expect(w.emitted('confirm')).toBeUndefined()
    await w.find('.reviewed').setValue(true)
    expect(w.find('.confirm').attributes('disabled')).toBeUndefined()
    await w.find('.confirm').trigger('click')
    expect(w.emitted('confirm')).toEqual([[false]])
    expect(mountDialog().find('.notice').exists()).toBe(false)
  })

  it('disables Confirm while busy', () => {
    const w = mount(PlanDialog, { props: { preview: PREVIEW, title: 'Do it', busy: true } })
    expect(w.find('.confirm').attributes('disabled')).toBeDefined()
  })

  it('describes a rule by mac when it has no comment', () => {
    const w = mountDialog({ ...PREVIEW, verdict_changes: [{ ...CHANGE, old: { verdict: 'reject', rule: { ...RULE, comment: '', mac: 'BB:BB' } } }] })
    expect(w.find('.verdict-item').text()).toContain('(BB:BB, private, reject')
    const any = mountDialog({ ...PREVIEW, verdict_changes: [{ ...CHANGE, old: { verdict: 'reject', rule: { ...RULE, comment: '', interface: '' } } }] })
    expect(any.find('.verdict-item').text()).toContain('(any MAC, any interface, reject')
  })

  it('emits cancel', async () => {
    const w = mountDialog()
    await w.find('.cancel').trigger('click')
    expect(w.emitted('cancel')).toHaveLength(1)
  })
})

describe('PlanDialog slot', () => {
  it('renders the slot content under the title', () => {
    const w = mount(PlanDialog, {
      props: { preview: { master_changes: [], verdict_changes: [], devices: [] }, title: 'T' },
      slots: { default: '<p class="slotted">options</p>' },
    })
    expect(w.find('.plan-title + .slotted').text()).toBe('options')
  })
})

describe('PlanDialog keyboard', () => {
  const key = (init) => {
    const event = new KeyboardEvent('keydown', { cancelable: true, ...init })
    window.dispatchEvent(event)
    return event
  }
  const open = (props = {}, slot = '') => mount(PlanDialog, { props: { preview: PREVIEW, title: 'Do it', ...props }, slots: { default: slot }, attachTo: document.body })

  it('is a labelled modal dialog that takes focus, and gives it back to the opener', async () => {
    const opener = document.createElement('button')
    document.body.appendChild(opener)
    opener.focus()
    const w = open()
    const dialog = w.find('.plan-dialog')
    expect(dialog.attributes('role')).toBe('dialog')
    expect(dialog.attributes('aria-modal')).toBe('true')
    expect(document.getElementById(dialog.attributes('aria-labelledby')).textContent).toBe('Do it')
    expect(document.activeElement).toBe(dialog.element)
    w.unmount()
    expect(document.activeElement).toBe(opener)
    opener.remove()
  })

  it('returns focus to a trigger that lost it while the preview loaded (a disabled button drops the focus to body)', () => {
    const opener = document.createElement('button')
    document.body.appendChild(opener)
    opener.focus()
    opener.blur()
    expect(document.activeElement).toBe(document.body)
    const w = open()
    w.unmount()
    expect(document.activeElement).toBe(opener)
    opener.remove()
  })

  it('returns focus to a button that was clicked but never focused (Safari, iOS, Firefox on macOS)', () => {
    const typed = document.createElement('input')
    const opener = document.createElement('button')
    document.body.append(typed, opener)
    typed.focus()
    opener.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    const w = open()
    w.unmount()
    expect(document.activeElement).toBe(opener)
    typed.remove()
    opener.remove()
  })

  it('returns focus after a Confirm, once the opener is enabled again', () => {
    vi.useFakeTimers()
    const opener = document.createElement('button')
    document.body.appendChild(opener)
    opener.focus()
    opener.disabled = true
    const w = open()
    w.unmount()
    expect(document.activeElement).toBe(document.body)
    opener.disabled = false
    vi.advanceTimersByTime(60)
    expect(document.activeElement).toBe(opener)
    vi.useRealTimers()
    opener.remove()
  })

  it('does not take a control inside the dialog for its opener', () => {
    const opener = document.createElement('button')
    document.body.appendChild(opener)
    opener.focus()
    const w = open()
    w.find('.cancel').element.focus()
    w.unmount()
    const second = open()
    second.unmount()
    expect(document.activeElement).toBe(opener)
    opener.remove()
  })

  it('cancels on Escape only, and stops listening once unmounted', () => {
    const w = open()
    key({ key: 'a' })
    expect(w.emitted('cancel')).toBeUndefined()
    key({ key: 'Escape' })
    const cancels = w.emitted('cancel')
    expect(cancels).toHaveLength(1)
    w.unmount()
    key({ key: 'Escape' })
    expect(cancels).toHaveLength(1)
  })

  it('wraps Tab and Shift+Tab inside the dialog, skips disabled controls, and leaves a Tab in the middle alone', () => {
    const w = open({}, '<input class="skipped" disabled><input class="first">')
    const last = w.find('.cancel').element
    last.focus()
    expect(key({ key: 'Tab' }).defaultPrevented).toBe(true)
    expect(document.activeElement).toBe(w.find('.first').element)
    expect(key({ key: 'Tab', shiftKey: true }).defaultPrevented).toBe(true)
    expect(document.activeElement).toBe(last)
    w.find('.confirm').element.focus()
    expect(key({ key: 'Tab' }).defaultPrevented).toBe(false)
    expect(key({ key: 'Tab', shiftKey: true }).defaultPrevented).toBe(false)
    w.unmount()
  })

  it('pulls focus back in from outside, and lets the first Tab or Shift+Tab from the dialog itself move naturally or wrap', () => {
    const outside = document.createElement('button')
    document.body.appendChild(outside)
    const w = open()
    outside.focus()
    expect(key({ key: 'Tab' }).defaultPrevented).toBe(true)
    expect(document.activeElement).toBe(w.find('summary').element)
    w.find('.plan-dialog').element.focus()
    expect(key({ key: 'Tab' }).defaultPrevented).toBe(false)
    expect(key({ key: 'Tab', shiftKey: true }).defaultPrevented).toBe(true)
    expect(document.activeElement).toBe(w.find('.cancel').element)
    w.unmount()
    outside.remove()
  })
})

describe('PlanDialog networks', () => {
  afterEach(() => { Object.keys(names).forEach(k => delete names[k]) })

  it('names the network in the verdict table and in the changes of the master', () => {
    names['@1'] = 'Guests'
    const token = { ...CHANGE, interface: '@1', new: { ...CHANGE.new, rule: { ...CHANGE.new.rule, interface: '@1' } } }
    const w = mountDialog({ ...PREVIEW, verdict_changes: [token], master_changes: ['guests -> network @1', 'x -> @9'] })
    expect(w.find('.verdict-change td[data-label=Interface]').text()).toBe('Guests')
    expect(w.find('.verdict-item').text()).toContain('AA:AA, Guests, accept')
    expect(w.findAll('.master-changes li').map(li => li.text())).toEqual(['guests -> network Guests', 'x -> unknown network'])
  })
})

describe('PlanDialog that holds while busy', () => {
  const press = key => window.dispatchEvent(new KeyboardEvent('keydown', { key, cancelable: true }))
  const open = props => mount(PlanDialog, { attachTo: document.body, props: { preview: PREVIEW, title: 'Do it', ...props } })

  it('disables Cancel, ignores Escape and keeps the focus, only while busy', async () => {
    const w = open({ holdWhileBusy: true })
    w.find('.confirm').element.focus()
    expect(w.find('.cancel').element.disabled).toBe(false)
    await w.setProps({ busy: true })
    expect(w.find('.cancel').element.disabled).toBe(true)
    expect(document.activeElement).toBe(w.find('.plan-dialog').element)
    press('Escape')
    expect(w.emitted('cancel')).toBeUndefined()
    await w.setProps({ busy: false })
    press('Escape')
    expect(w.emitted('cancel')).toHaveLength(1)
  })

  it('leaves Cancel and Escape to the other users', async () => {
    const w = open({})
    await w.setProps({ busy: true })
    expect(w.find('.cancel').element.disabled).toBe(false)
    press('Escape')
    expect(w.emitted('cancel')).toHaveLength(1)
  })
})
