// Phone validation for the customer form (ticket 10) — mirrors the server-side
// rules in backend/app/schemas/reservation.py (libphonenumber-js is the JS
// port of the same Google numbering-plan data):
//  - Denmark (default): exactly eight national digits, optionally prefixed
//    +45 once. Accepts 12345678, 12 34 56 78, +45 12 34 56 78.
//  - Other selected countries: parsed with that country as default and must be
//    a valid number for it.
// normalizePhone returns the canonical E.164 string (+4512345678) or null.
import { getCountries, getCountryCallingCode, parsePhoneNumberFromString } from 'libphonenumber-js'

export function compactPhone(raw) {
  return raw.trim().replace(/[()\s-]/g, '')
}

export function normalizePhone(raw, region) {
  const compact = compactPhone(raw)
  if (!/^\+?[0-9]+$/.test(compact)) return null
  if (region === 'DK') {
    return /^(?:\+45)?[0-9]{8}$/.test(compact) ? '+45' + compact.replace(/^\+45/, '') : null
  }
  const parsed = parsePhoneNumberFromString(compact, { defaultCountry: region, extract: false })
  return parsed && parsed.country === region && parsed.isValid() ? parsed.number : null
}

// On blur: Danish numbers are grouped in pairs (12 34 56 78); other countries
// use their national format. Only applied when the value is valid.
export function formatPhone(raw, region) {
  const full = normalizePhone(raw, region)
  if (!full) return null
  if (region === 'DK') return full.slice(3).match(/../g).join(' ')
  return parsePhoneNumberFromString(full).formatNational()
}

export function countryOptions(locale) {
  const names = new Intl.DisplayNames([locale], { type: 'region' })
  return getCountries()
    .map((code) => ({ code, callingCode: '+' + getCountryCallingCode(code), name: names.of(code) }))
    .sort((a, b) => a.name.localeCompare(b.name, locale))
}

export function flagOf(region) {
  return Array.from(region, (c) => String.fromCodePoint(127397 + c.charCodeAt(0))).join('')
}
