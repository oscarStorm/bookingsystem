// Booking-flow state (ticket 10). One store holds the whole customer flow so
// that switching language, changing slots or recovering from a 409 never loses
// the draft (Figma 03: "Preserve the form draft in memory").
//
// Slot loading is triggered explicitly via load(venue) from event handlers
// (not from an $effect) — writing the store from an effect that reads the
// same store would loop (effect_update_depth_exceeded).
import { get, writable } from 'svelte/store'

import { apiGet } from './api.js'
import { addDays, todayKey, weekdayOf } from './format.js'

export function createFlow() {
  const initial = () => ({
    screen: 'poster', // poster | choose | details | confirmed
    party: 2,
    dateKey: null, // restaurant-local YYYY-MM-DD; set on first open
    slots: [], // UTC ISO strings currently shown
    slotsStatus: 'idle', // idle | loading | ready | offline
    slot: null, // selected UTC ISO string
    notice: null, // { kind: 'taken' | 'closed' | 'full' | 'offline', time? }
    needsRefetch: false, // set after a 409 without alternatives; cleared by load()
    draft: { name: '', region: 'DK', phone: '', email: '', note: '' },
    fieldErrors: {}, // { name?, phone?, email?, note? } — inline form errors
    sending: false,
    result: null, // 201 reservation response (confirmation screen)
  })

  const store = writable(initial())
  let requestSeq = 0
  // Capture the raw store methods before attaching ours (Object.assign would
  // otherwise make our update() call itself recursively).
  const rawSet = store.set
  const rawUpdate = store.update

  // The flow must be a real store (Svelte's bind:/store_mutate call .set/.update
  // on it directly), with the flow operations attached as extra methods. The
  // custom update() always returns the state object — a bare `update(s => {...})`
  // without return would set the store to undefined.
  return Object.assign(store, {
    start(venueData) {
      const s = initial()
      s.screen = 'choose'
      s.dateKey = todayKey(venueData.timezone) // first visit defaults to today
      rawSet(s)
    },
    reset() {
      rawSet(initial())
    },
    update(fn) {
      rawUpdate((s) => {
        fn(s)
        return s
      })
    },
    // Load availability for the current date/party. Stale responses are
    // ignored via a sequence counter. Closed days (no opening-hours row) and
    // parties above the online maximum never hit the API.
    async load(venue) {
      const s = get(store)
      if (s.screen === 'poster') return
      const closedDays = new Set(
        [0, 1, 2, 3, 4, 5, 6].filter((d) => !venue.opening_hours.some((h) => h.day_of_week === d)),
      )
      const closed = closedDays.has(weekdayOf(s.dateKey))
      const tooLarge = s.party > venue.max_online_party_size
      if (closed || tooLarge) {
        rawUpdate((x) => {
          x.slots = []
          x.slotsStatus = 'ready'
          x.slot = null
          x.needsRefetch = false
          return x
        })
        return
      }
      const seq = ++requestSeq
      const dateKey = s.dateKey
      const party = s.party
      rawUpdate((x) => {
        x.slotsStatus = 'loading'
        x.slot = null
        x.needsRefetch = false
        return x
      })
      const res = await apiGet(`/api/availability?date=${dateKey}&party_size=${party}`)
      if (seq !== requestSeq) return // a newer request superseded this one
      rawUpdate((x) => {
        if (res.offline) {
          x.slotsStatus = 'offline'
          return x
        }
        x.slots = res.ok ? res.body.slots : []
        x.slotsStatus = 'ready'
        return x
      })
    },
    // 409 conflict: the slot was just taken. Keep the whole draft (contact
    // details + country selection), go back to the grid, show the taken
    // notice, and replace the slot list with the server's alternatives — when
    // the response carries none, the caller refetches via load() (an empty
    // refetched list means fully booked, shown by the grid itself).
    applyConflict(takenTime, alternativeSlots) {
      rawUpdate((s) => {
        s.screen = 'choose'
        s.slot = null
        s.notice = { kind: 'taken', time: takenTime }
        if (alternativeSlots && alternativeSlots.length) {
          s.slots = alternativeSlots
          s.slotsStatus = 'ready'
          s.needsRefetch = false
        } else {
          s.slots = [] // the taken slot must not stay clickable
          s.slotsStatus = 'ready'
          s.needsRefetch = true
        }
        return s
      })
    },
  })
}

export const flow = createFlow()
