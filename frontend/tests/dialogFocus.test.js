import { describe, it, expect, vi, afterEach } from 'vitest'
import { lastOpener, restoreFocus, keepFocusInside } from '@/dialogFocus'

const add = (tag = 'button') => document.body.appendChild(document.createElement(tag))

afterEach(() => {
  vi.useRealTimers()
  document.body.innerHTML = ''
})

describe('modal opener', () => {
  it('is the last element clicked or focused outside a modal, and a click needs no focus', () => {
    const a = add(), b = add('a')
    b.href = '#x'
    a.focus()
    expect(lastOpener()).toBe(a)
    b.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    expect(lastOpener()).toBe(b)
    expect(document.activeElement).toBe(a)
  })

  it('takes the button for a click on something inside it, and ignores clicks on plain elements and inside a modal', () => {
    const button = add()
    const icon = button.appendChild(document.createElement('span'))
    icon.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    expect(lastOpener()).toBe(button)
    add('div').dispatchEvent(new MouseEvent('click', { bubbles: true }))
    expect(lastOpener()).toBe(button)
    const inside = add('div')
    inside.className = 'details-drawer'
    inside.appendChild(document.createElement('button')).dispatchEvent(new MouseEvent('click', { bubbles: true }))
    expect(lastOpener()).toBe(button)
  })
})

describe('restoreFocus', () => {
  it('focuses an enabled opener at once and does nothing for null or a removed element', () => {
    const button = add()
    restoreFocus(button)
    expect(document.activeElement).toBe(button)
    button.remove()
    restoreFocus(button)
    restoreFocus(null)
  })

  it('waits for a disabled opener to be enabled again, and gives up after about a second', () => {
    vi.useFakeTimers()
    const button = add()
    button.disabled = true
    restoreFocus(button)
    vi.advanceTimersByTime(200)
    expect(document.activeElement).toBe(document.body)
    button.disabled = false
    vi.advanceTimersByTime(50)
    expect(document.activeElement).toBe(button)

    document.activeElement.blur()
    const stuck = add()
    stuck.disabled = true
    const spy = vi.spyOn(globalThis, 'setTimeout')
    restoreFocus(stuck)
    vi.advanceTimersByTime(5000)
    expect(spy).toHaveBeenCalledTimes(20)
    stuck.disabled = false
    vi.advanceTimersByTime(5000)
    expect(document.activeElement).toBe(document.body)
  })
})

describe('restoreFocus retries do not steal focus', () => {
  const busy = () => {
    vi.useFakeTimers()
    const button = add()
    button.disabled = true
    restoreFocus(button)
    return button
  }

  it('give up when something else took focus', () => {
    const button = busy()
    const other = add('input')
    other.focus()
    button.disabled = false
    vi.advanceTimersByTime(500)
    expect(document.activeElement).toBe(other)
  })

  it('give up while another dialog is open (the dialog was re-keyed while the opener was busy)', () => {
    const button = busy()
    const dialog = add('div')
    dialog.className = 'plan-dialog'
    button.disabled = false
    vi.advanceTimersByTime(500)
    expect(document.activeElement).toBe(document.body)
  })

  it('the first call still works while the closing dialog is in the DOM', () => {
    const button = add()
    add('div').className = 'plan-dialog'
    restoreFocus(button)
    expect(document.activeElement).toBe(button)
  })
})

describe('keepFocusInside', () => {
  it('wraps at both edges, pulls a stray focus in, and leaves a Tab in the middle alone', () => {
    const box = add('div')
    box.tabIndex = -1
    const first = box.appendChild(document.createElement('button'))
    const last = box.appendChild(document.createElement('button'))
    const tab = (shiftKey = false) => {
      const event = new KeyboardEvent('keydown', { key: 'Tab', shiftKey, cancelable: true })
      keepFocusInside(event, box)
      return event.defaultPrevented
    }
    last.focus()
    expect(tab()).toBe(true)
    expect(document.activeElement).toBe(first)
    expect(tab(true)).toBe(true)
    expect(document.activeElement).toBe(last)
    expect(tab(true)).toBe(false)
    box.focus()
    expect(tab()).toBe(false)
    expect(tab(true)).toBe(true)
    document.body.focus()
    expect(tab()).toBe(true)
    expect(document.activeElement).toBe(first)
  })
})

describe('keepFocusInside with nothing to stop at', () => {
  it('holds the Tab without failing', () => {
    const box = add('div')
    const event = new KeyboardEvent('keydown', { key: 'Tab', cancelable: true })
    keepFocusInside(event, box)
    expect(event.defaultPrevented).toBe(true)
    box.remove()
  })
})
