import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { evaluate, interfaces, hierarchy } from '@/hierarchy'

const CASES = JSON.parse(readFileSync(resolve(process.cwd(), '../backend/tests/fixtures/evaluate_cases.json'), 'utf8'))

const M = (n) => `02:00:00:00:00:${String(n).padStart(2, '0')}`
let seq = 0
const rule = (mac, interface_, action = 'accept', disabled = false) => ({ id: `r${seq++}`, mac, interface: interface_, action, disabled, comment: '' })
const states = (h, column) => h.map(row => row.cells[column].state)
const shades = (h, column) => h.map(row => row.cells[column].shade && row.cells[column].shade.action)

describe('evaluate (shared cases with the backend)', () => {
  for (const c of CASES) {
    it(c.name, () => {
      for (const [mac, iface, expected] of c.queries) {
        expect(evaluate(c.rules, mac, iface), `${mac} on ${iface}`).toBe(expected)
      }
    })
  }
})

describe('interfaces', () => {
  it('is the distinct non-empty names, case-insensitive and stable', () => {
    const rules = ['private', 'IOT', '', 'guests', 'private', 'iot', 'Iot'].map(i => rule(M(1), i))
    expect(interfaces(rules)).toEqual(['guests', 'IOT', 'Iot', 'iot', 'private'])
    expect(interfaces([...rules].reverse())).toEqual(['guests', 'IOT', 'Iot', 'iot', 'private'])
  })
  it('is empty without interfaces', () => {
    expect(interfaces([rule(M(1), '')])).toEqual([])
  })
})

describe('hierarchy', () => {
  it('marks a rule that is not for the column as none and a spanning rule as strong on every column', () => {
    const rules = [rule(M(1), 'private'), rule(M(2), '', 'reject')]
    const h = hierarchy(rules, ['guests', 'private'])
    expect(states(h, 'private')).toEqual(['accept', 'reject'])
    expect(states(h, 'guests')).toEqual(['none', 'reject'])
  })

  it('shows a disabled rule as disabled, never as a catch-all, and shades nothing below it', () => {
    const rules = [rule('', 'private', 'reject', true), rule(M(1), 'private')]
    const h = hierarchy(rules, ['private'])
    expect(states(h, 'private')).toEqual(['disabled', 'accept'])
    expect(h.map(r => r.catchall)).toEqual([false, false])
    expect(shades(h, 'private')).toEqual([null, null])
    expect(h.map(r => r.unreachable)).toEqual([false, false])
  })

  it('starts the shade below a catch-all and marks later rules on that column unreachable', () => {
    const rules = [rule(M(1), 'guests'), rule('', 'guests', 'reject'), rule(M(2), 'guests'), rule(M(3), 'private')]
    const h = hierarchy(rules, ['guests', 'private'])
    expect(h.map(r => r.catchall)).toEqual([false, true, false, false])
    expect(shades(h, 'guests')).toEqual([null, null, 'reject', 'reject'])
    expect(shades(h, 'private')).toEqual([null, null, null, null])
    expect(states(h, 'guests')).toEqual(['accept', 'reject', 'unreachable', 'none'])
    expect(h[2].cells.guests.by).toBe(rules[1].id)
    expect(h.map(r => r.unreachable)).toEqual([false, false, true, false])
    expect(h[3].cells.private.state).toBe('accept')
  })

  it('colours the shade by the action of the catch-all', () => {
    const rules = [rule('', 'private', 'accept'), rule(M(1), 'private', 'reject')]
    const h = hierarchy(rules, ['private'])
    expect(h[1].cells.private.shade).toEqual({ action: 'accept', by: rules[0].id })
    expect(h[0].catchall).toBe(true)
  })

  it('lets a catch-all without an interface shade every column', () => {
    const rules = [rule('', '', 'reject'), rule(M(1), 'guests'), rule(M(2), 'private')]
    const h = hierarchy(rules, ['guests', 'private'])
    expect(shades(h, 'guests')).toEqual([null, 'reject', 'reject'])
    expect(shades(h, 'private')).toEqual([null, 'reject', 'reject'])
    expect(h.map(r => r.unreachable)).toEqual([false, true, true])
  })

  it('marks a MAC rule shadowed by an earlier rule of the same MAC without shading the column', () => {
    const rules = [rule(M(1), 'private'), rule(M(1), 'private', 'reject'), rule(M(2), 'private')]
    const h = hierarchy(rules, ['private'])
    expect(states(h, 'private')).toEqual(['accept', 'unreachable', 'accept'])
    expect(shades(h, 'private')).toEqual([null, null, null])
    expect(h.map(r => r.unreachable)).toEqual([false, true, false])
  })

  it('keeps a rule without an interface reachable on other interfaces', () => {
    const rules = [rule('', 'private', 'reject'), rule(M(1), '')]
    const h = hierarchy(rules, ['private'])
    expect(h[1].cells.private.state).toBe('unreachable')
    expect(h[1].unreachable).toBe(false)
  })

  it('does not mark a rule unreachable because only some columns are decided', () => {
    const rules = [rule('', 'private', 'reject'), rule(M(1), '')]
    expect(hierarchy(rules, ['guests', 'private'])[1].unreachable).toBe(false)
  })

  it('treats a catch-all that is unreachable everywhere as no catch-all', () => {
    const rules = [rule('', 'private', 'reject'), rule('', 'private', 'accept')]
    const h = hierarchy(rules, ['private'])
    expect(h.map(r => r.catchall)).toEqual([true, false])
    expect(h[1].unreachable).toBe(true)
  })

  it('does not mark a disabled rule below a catch-all unreachable', () => {
    const rules = [rule('', 'private', 'reject'), rule(M(1), 'private', 'accept', true)]
    const h = hierarchy(rules, ['private'])
    expect(h[1].cells.private.state).toBe('disabled')
    expect(h[1].unreachable).toBe(false)
  })

  it('names the deciding rule, not the first rule, on an unreachable cell', () => {
    const rules = [rule(M(1), 'private'), rule(M(2), 'private'), rule(M(2), 'private', 'reject')]
    expect(hierarchy(rules, ['private'])[2].cells.private.by).toBe(rules[1].id)
  })

  it('has no cells without columns', () => {
    expect(hierarchy([rule(M(1), '')], [])).toEqual([{ cells: {}, catchall: false, unreachable: false }])
  })
})

// shaped like the live lists: ~80 MAC rules over private/guests/IOT/any, one disabled
function sampleList(withGuestsCatchall) {
  const faces = ['private', 'guests', 'IOT', '']
  const list = []
  for (let n = 1; n <= 80; n++) {
    list.push(rule(M(n), faces[n % 4], n % 9 === 0 ? 'reject' : 'accept', n === 40))
    if (withGuestsCatchall && n === 50) list.push(rule('', 'guests', 'reject'))
  }
  list.push(rule('', 'private', 'reject'))
  return list
}

describe('hierarchy on sample-shaped lists', () => {
  it('shades private below its last catch-all only', () => {
    const rules = sampleList(false)
    const h = hierarchy(rules, interfaces(rules))
    const last = rules.length - 1
    expect(h.map(r => r.catchall).lastIndexOf(true)).toBe(last)
    expect(h.filter(r => r.catchall)).toHaveLength(1)
    expect(h.slice(0, last).every(r => r.cells.private.shade === null)).toBe(true)
    expect(h.slice(0, last).some(r => r.unreachable)).toBe(false)
  })

  it('shades guests from a catch-all in the middle and strikes the later guests rules only', () => {
    const rules = sampleList(true)
    const columns = interfaces(rules)
    const h = hierarchy(rules, columns)
    const at = rules.findIndex(r => r.mac === '' && r.interface === 'guests')
    expect(h[at].catchall).toBe(true)
    expect(shades(h, 'guests').slice(0, at + 1).every(s => s === null)).toBe(true)
    expect(shades(h, 'guests').slice(at + 1).every(s => s === 'reject')).toBe(true)
    expect(shades(h, 'IOT').every(s => s === null)).toBe(true)
    for (let i = at + 1; i < rules.length - 1; i++) {
      const r = rules[i]
      expect(h[i].cells.guests.state === 'unreachable', `row ${i}`).toBe(r.interface === 'guests' || (r.interface === '' && !r.disabled))
      expect(h[i].unreachable, `row ${i}`).toBe(r.interface === 'guests' && !r.disabled)
    }
  })
})

describe('hierarchy against evaluate', () => {
  function random(seed) {
    let s = seed
    return () => (s = (s * 1664525 + 1013904223) % 4294967296) / 4294967296
  }

  it('a strong cell is the winner of the whole list for that MAC and column, for seeded random lists', () => {
    for (let seed = 1; seed <= 20; seed++) {
      const rnd = random(seed)
      const pick = (xs) => xs[Math.floor(rnd() * xs.length)]
      const rules = Array.from({ length: 25 }, () => rule(pick(['', M(1), M(2), M(3)]), pick(['', 'a', 'b']), pick(['accept', 'reject']), rnd() < 0.2))
      const columns = interfaces(rules)
      const h = hierarchy(rules, columns)
      rules.forEach((r, i) => {
        for (const c of columns) {
          const strong = h[i].cells[c].state === 'accept' || h[i].cells[c].state === 'reject'
          const applies = r.interface === '' || r.interface === c
          expect(strong, `seed ${seed} row ${i} ${c}`).toBe(applies && !r.disabled && evaluate(rules, r.mac, c) === i)
        }
      })
    }
  })
})
