// @vitest-environment jsdom
// Ticket 10 form regression tests: DK defaults in both languages, the
// exact localized error strings, and the number + country selection being
// preserved when the language changes.
import { cleanup, render } from '@testing-library/svelte'
import { afterEach, describe, expect, it } from 'vitest'

import { lang } from '../lib/i18n.js'
import PhoneField from './PhoneField.svelte'

const tick = () => new Promise((r) => setTimeout(r, 0))

afterEach(() => { cleanup(); lang.set('da') })

describe('PhoneField', () => {
  it('defaults to Denmark (+45) with the Danish hint and label', () => {
    lang.set('da')
    const { container, getByLabelText, getByText } = render(PhoneField, {
      props: { value: '', region: 'DK', error: '' },
    })
    expect(container.querySelector('.dial-select').value).toBe('DK')
    expect(container.querySelector('#phone-input').value).toBe('')
    expect(getByText('8 cifre, fx 12 34 56 78')).toBeTruthy()
  })

  it('preserves number and country selection when switching to English, with English strings and exact error', async () => {
    lang.set('da')
    const { container, getByLabelText, getByText, rerender } = render(PhoneField, {
      props: { value: '12 34 56 78', region: 'DK', error: '' },
    })
    lang.set('en')
    await tick()
    expect(container.querySelector('.dial-select').value).toBe('DK') // selection preserved
    expect(container.querySelector('#phone-input').value).toBe('12 34 56 78') // number preserved
    expect(getByLabelText('Phone')).toBeTruthy()
    expect(getByText('8 digits, e.g. 12 34 56 78')).toBeTruthy()
    await rerender({ value: '12 34 56 78', region: 'DK', error: '1' })
    await tick()
    expect(getByText('Enter an 8-digit Danish phone number.')).toBeTruthy()
    lang.set('da')
    await tick()
    await rerender({ value: '12 34 56 78', region: 'DK', error: '1' })
    await tick()
    expect(getByText('Indtast et dansk telefonnummer på 8 cifre.')).toBeTruthy()
    lang.set('da')
  })

  it('shows the international hint and error for non-DK selections', async () => {
    lang.set('en')
    const { container, getByText, rerender } = render(PhoneField, {
      props: { value: 'abc', region: 'US', error: '' },
    })
    expect(container.querySelector('.dial-select').value).toBe('US')
    expect(getByText('Enter the number for the selected country.')).toBeTruthy()
    await rerender({ value: 'abc', region: 'US', error: '1' })
    await tick()
    expect(getByText('Enter a valid number for the selected country.')).toBeTruthy()
    lang.set('da')
  })
})
