// The DA/EN string collections must stay in sync: every key present in both,
// and the ticket-10 phone error strings must be exactly as specified.
import { describe, expect, it } from 'vitest'

import { dictionaries, lang, tr } from './i18n.js'

function keys(node, prefix = '') {
  const out = []
  for (const [k, v] of Object.entries(node)) {
    const key = prefix ? `${prefix}.${k}` : k
    if (typeof v === 'object' && v !== null) out.push(...keys(v, key))
    else out.push(key)
  }
  return out.sort()
}

describe('i18n string collection', () => {
  it('da and en have exactly the same keys', () => {
    expect(keys(dictionaries.da)).toEqual(keys(dictionaries.en))
  })

  it('has the exact Danish and English phone error strings', () => {
    lang.set('da')
    expect(tr('phoneErrorDK')).toBe('Indtast et dansk telefonnummer på 8 cifre.')
    expect(tr('phoneErrorOther')).toBe('Indtast et gyldigt nummer for det valgte land.')
    lang.set('en')
    expect(tr('phoneErrorDK')).toBe('Enter an 8-digit Danish phone number.')
    expect(tr('phoneErrorOther')).toBe('Enter a valid number for the selected country.')
    lang.set('da')
  })
})
