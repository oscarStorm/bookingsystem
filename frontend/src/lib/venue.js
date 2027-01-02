// Venue store: GET /api/venue — the live restaurant configuration (name,
// timezone, booking horizon, online party-size limit, duration, opening hours,
// contact). Loaded once at app start; the customer flow never uses sample data.
import { writable } from 'svelte/store'

import { apiGet } from './api'

export const venue = writable({ status: 'loading', data: null })

export async function loadVenue() {
  venue.set({ status: 'loading', data: null })
  const res = await apiGet('/api/venue')
  if (res.offline || !res.ok) {
    venue.set({ status: 'error', data: null })
    return
  }
  venue.set({ status: 'ready', data: res.body })
}
