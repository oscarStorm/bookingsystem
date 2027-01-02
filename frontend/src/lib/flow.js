// Booking-flow state (ticket 10). One store holds the whole customer flow so
// that switching language, changing slots or recovering from a 409 never loses
// the draft (Figma 03: "Preserve the form draft in memory").
import { writable } from 'svelte/store'

import { addDays, todayKey } from './format'

export function createFlow() {
  const initial = () => ({
    screen: 'poster', // poster | choose | details | confirmed
    party: 2,
    dateKey: null, // restaurant-local YYYY-MM-DD; set on first open
    slots: [], // UTC ISO strings currently shown
    slotsStatus: 'idle', // idle | loading | ready | offline
    slot: null, // selected UTC ISO string
    notice: null, // { kind: 'taken' | 'closed' | 'full' | 'offline', time? }
    draft: { name: '', region: 'DK', phone: '', email: '', note: '' },
    fieldErrors: {}, // { name?, phone?, email?, note? } — inline form errors
    sending: false,
    result: null, // 201 reservation response (confirmation screen)
  })

  const store = writable(initial())

  return {
    subscribe: store.subscribe,
    start(venueData) {
      const s = initial()
      s.screen = 'choose'
      s.dateKey = todayKey(venueData.timezone) // first visit defaults to today
      store.set(s)
    },
    reset() {
      store.set(initial())
    },
    update(fn) {
      store.update((s) => {
        fn(s)
        return s
      })
    },
  }
}

export const flow = createFlow()
