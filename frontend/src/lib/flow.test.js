// Ticket 10: draft preservation across a 409 conflict (the form draft —
// including the phone country selection — must survive recovering from a
// taken slot with alternative slots).
import { get } from 'svelte/store'
import { describe, expect, it } from 'vitest'

import { createFlow } from './flow.js'

describe('applyConflict (409 recovery)', () => {
  it('keeps the whole draft and swaps the grid to the alternative slots', () => {
    const flow = createFlow()
    flow.update((s) => {
      s.screen = 'details'
      s.slot = '2027-01-05T16:30:00.000Z'
      s.draft = { name: 'Test Person', region: 'DE', phone: '30 123456', email: 't@example.com', note: 'window' }
    })
    flow.applyConflict('17:30', ['2027-01-05T16:45:00.000Z', '2027-01-05T17:00:00.000Z'])
    const s = get(flow)
    expect(s.screen).toBe('choose')
    expect(s.slot).toBeNull()
    expect(s.notice).toEqual({ kind: 'taken', time: '17:30' })
    expect(s.slots).toEqual(['2027-01-05T16:45:00.000Z', '2027-01-05T17:00:00.000Z'])
    expect(s.slotsStatus).toBe('ready')
    expect(s.needsRefetch).toBe(false)
    // draft fully preserved, including the non-DK country selection
    expect(s.draft).toEqual({ name: 'Test Person', region: 'DE', phone: '30 123456', email: 't@example.com', note: 'window' })
  })

  it('drops the stale grid (taken slot must not stay clickable) and asks for a refetch when alternatives are missing', () => {
    const flow = createFlow()
    flow.update((s) => {
      s.slots = ['2027-01-05T16:30:00.000Z']
      s.slot = '2027-01-05T16:30:00.000Z'
    })
    flow.applyConflict('17:30', [])
    const s = get(flow)
    expect(s.slots).toEqual([])
    expect(s.needsRefetch).toBe(true)
  })
})
