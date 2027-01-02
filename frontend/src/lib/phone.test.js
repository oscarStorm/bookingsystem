// Ticket 10 form-side phone rules — must mirror the server-side rules in
// backend/app/schemas/reservation.py (same numbering-plan data, JS port).
import { describe, expect, it } from 'vitest'

import { compactPhone, formatPhone, normalizePhone } from './phone.js'

describe('normalizePhone — Danish (region DK)', () => {
  it.each([
    ['12345678', '+4512345678'],
    ['12 34 56 78', '+4512345678'],
    ['+45 12 34 56 78', '+4512345678'], // prefix applied once
    ['+4512345678', '+4512345678'],
    ['(12) 34-56-78', '+4512345678'],
  ])('accepts %s -> %s', (raw, expected) => {
    expect(normalizePhone(raw, 'DK')).toBe(expected)
  })

  it.each(['1234567', '123456789', '+45 123 456 7', '+45 1234 5678 9', '12a34567', '12 34 abc 78', '++4512345678', '45+12345678', ''])(
    'rejects %s',
    (raw) => {
      expect(normalizePhone(raw, 'DK')).toBeNull()
    },
  )
})

describe('normalizePhone — international', () => {
  it('accepts a valid US number and returns E.164', () => {
    expect(normalizePhone('+1 415 555 2671', 'US')).toBe('+14155552671')
    expect(normalizePhone('(415) 555-2671', 'US')).toBe('+14155552671')
  })
  it('accepts a valid GB number', () => {
    expect(normalizePhone('+44 20 7946 0958', 'GB')).toBe('+442079460958')
  })
  it.each(['+1 123', '+999 123456', '+44 1'])('rejects invalid %s', (raw) => {
    expect(normalizePhone(raw, 'US')).toBeNull()
  })
  it('rejects a number valid in another country than the selected one', () => {
    // +44 … is valid for GB but not when the selected country is US
    expect(normalizePhone('+44 20 7946 0958', 'US')).toBeNull()
  })
})

describe('formatPhone (on blur)', () => {
  it('groups Danish digits in pairs', () => {
    expect(formatPhone('+45 12 34 56 78', 'DK')).toBe('12 34 56 78')
  })
  it('returns null for invalid input (field keeps user text)', () => {
    expect(formatPhone('123', 'DK')).toBeNull()
  })
})

describe('compactPhone', () => {
  it('strips spaces, dashes and parentheses only', () => {
    expect(compactPhone(' +45 (12) 34-56-78 ')).toBe('+4512345678')
  })
})
