import { describe, it, expect, afterEach } from 'vitest'
import { names } from '@/networks'
import { BADGES, STATE_TEXT, describe as describeRule, formatTime, lastUsedText, originText, shortStateText, stateBadge, stateText } from '@/describeRule'

afterEach(() => { Object.keys(names).forEach(k => delete names[k]) })

describe('describeRule', () => {
  const RULE = { mac: 'AA:AA', interface: 'private', action: 'accept', comment: 'phone', disabled: false }

  it('puts the comment first and the details in brackets', () => {
    expect(describeRule(RULE)).toBe('phone (AA:AA, private, accept)')
  })

  it('names the MAC once when there is no comment', () => {
    expect(describeRule({ ...RULE, comment: '' })).toBe('AA:AA, private, accept')
  })

  it('spells out a missing MAC and interface, and a disabled rule', () => {
    expect(describeRule({ ...RULE, mac: '', interface: '', comment: '', disabled: true })).toBe('any MAC, any interface, accept, disabled')
  })

  it('names the network of a token rule', () => {
    names['@3'] = 'Guests'
    expect(describeRule({ ...RULE, interface: '@3' })).toBe('phone (AA:AA, Guests, accept)')
    expect(describeRule({ ...RULE, interface: '@4' })).toBe('phone (AA:AA, unknown network, accept)')
  })

  it('formats a time for the reader instead of showing the ISO text', () => {
    expect(formatTime('2025-11-03T03:04:05+01:00')).toBe(new Date('2025-11-03T03:04:05+01:00').toLocaleString())
  })
})

describe('originText', () => {
  const ORIGIN = { created_at: '2026-10-02 10:00:00', kind: 'manual', device: null, interface: null, rejected_at: null, sources: null, approx: false }

  it.each([
    ['manual', 'Added 2026-10-02 10:00:00, added by hand.'],
    ['rollback', 'Added 2026-10-02 10:00:00, restored by a rollback.'],
    ['candidate_allow', 'Added 2026-10-02 10:00:00, allowed from the candidate list.'],
    ['candidate_reject', 'Added 2026-10-02 10:00:00, rejected from the candidate list.'],
    ['fix_adopt', 'Added 2026-10-02 10:00:00, adopted from a router.'],
  ])('%s without a device', (kind, expected) => {
    expect(originText({ ...ORIGIN, kind })).toBe(expected)
  })

  it('names the router the rejection was seen on, the interface and the time', () => {
    const origin = { ...ORIGIN, kind: 'candidate_reject', device: 'ccr', interface: 'wifi-2g.1', rejected_at: '2026-10-02 09:59:00' }
    expect(originText(origin)).toBe('Added 2026-10-02 10:00:00, rejected from the candidate list; seen rejected on ccr at wifi-2g.1 2026-10-02 09:59:00.')
  })

  it('names the router an adopted rule came from', () => {
    expect(originText({ ...ORIGIN, kind: 'fix_adopt', device: 'ax3', interface: 'guests' })).toBe('Added 2026-10-02 10:00:00, adopted from router ax3.')
  })

  it('says where an import came from, or that the date is approximate', () => {
    expect(originText({ ...ORIGIN, kind: 'import', sources: ['ccr', 'ax3'] })).toBe('Imported 2026-10-02 10:00:00 from ccr, ax3.')
    expect(originText({ ...ORIGIN, kind: 'import', sources: [] })).toBe('Imported 2026-10-02 10:00:00.')
    expect(originText({ ...ORIGIN, kind: 'import', approx: true })).toBe('Existed before 2026-10-02 10:00:00 (imported); the date is approximate.')
    expect(originText({ ...ORIGIN, kind: 'import', approx: true, sources: ['ccr'] })).toBe('Existed before 2026-10-02 10:00:00 (imported from ccr); the date is approximate.')
  })
})

describe('BADGES', () => {
  it('colours every per-device state', () => {
    expect(BADGES).toEqual({
      in_sync: 'bg-success', missing: 'bg-danger', differs: 'bg-warning text-dark', duplicate: 'bg-warning text-dark', unknown: 'bg-secondary',
      no_network: 'bg-secondary', twin: 'bg-warning text-dark',
    })
  })

  it('says in words that a router lacks the network', () => {
    expect(STATE_TEXT).toEqual({
      no_network: 'network not on this router',
    })
  })
})

describe('twin states', () => {
  const other = { number: 3, rule: { mac: '02:00:00:00:00:01', interface: 'guests', action: 'reject', comment: 'raw', disabled: true } }
  const name = '#3 raw (02:00:00:00:00:01, guests, reject, disabled)'
  const twin = (disagrees, router_disabled = true) => ({ state: 'twin', of: 'm', disagrees, router_disabled })

  it('is a warning that names the other rule when the two agree', () => {
    expect(stateBadge(twin(false))).toBe('bg-warning text-dark')
    expect(stateText(twin(false), other)).toBe(`same router rule as ${name}; link them on the Networks page`)
  })

  it.each([[true, 'it disabled'], [false, 'it enabled'], [null, 'no such rule']])('is a danger that says what the router has (disabled: %s)', (router, has) => {
    expect(stateBadge(twin(true, router))).toBe('bg-danger')
    expect(stateText(twin(true, router), other)).toBe(`disagrees with ${name}, the same router rule: the router has ${has}; enable or disable one of them so that they agree, then link them on the Networks page`)
  })

  it('is short in the table: the number, and for a disagreeing one what the router has', () => {
    expect(shortStateText(twin(false), 3)).toBe('twin of #3')
    expect([true, false, null].map(router => shortStateText(twin(true, router), 3))).toEqual([
      'disagrees with #3, router: disabled', 'disagrees with #3, router: enabled', 'disagrees with #3, router: no rule',
    ])
    expect(shortStateText({ state: 'no_network' })).toBe('network not on this router')
  })

  it('leaves the other states as they were', () => {
    expect(stateBadge({ state: 'missing' })).toBe('bg-danger')
    expect(stateText({ state: 'missing' })).toBe('missing')
    expect(stateText({ state: 'no_network' })).toBe('network not on this router')
  })
})

describe('lastUsedText', () => {
  it('names the time, or says the router log has not shown the rule', () => {
    expect(lastUsedText({ last_used: '2026-10-18 11:13:45', last_used_since: 'S' }, true)).toBe('Last used 2026-10-18 11:13:45')
    expect(lastUsedText({ last_used: null, last_used_since: null })).toBe('Not seen in the router log')
    expect(lastUsedText({ last_used: null, last_used_since: '2026-10-18 09:00:00' })).toBe('Not seen in the router log')
  })

  it('adds the first observation only where asked and known', () => {
    expect(lastUsedText({ last_used: null, last_used_since: '2026-10-18 09:00:00' }, true)).toBe('Not seen in the router log since 2026-10-18 09:00:00')
    expect(lastUsedText({ last_used: null, last_used_since: null }, true)).toBe('Not seen in the router log')
  })
})
