// Date/time helpers. The service date is a restaurant-local calendar date
// (YYYY-MM-DD); instants from the API are UTC ISO strings and are displayed
// in the restaurant's timezone (from GET /api/venue).

export function todayKey(tz) {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: tz, year: 'numeric', month: '2-digit', day: '2-digit',
  }).formatToParts(new Date())
  const get = (t) => parts.find((p) => p.type === t).value
  return `${get('year')}-${get('month')}-${get('day')}`
}

export function addDays(key, days) {
  const [y, m, d] = key.split('-').map(Number)
  const dt = new Date(Date.UTC(y, m - 1, d + days))
  return `${dt.getUTCFullYear()}-${String(dt.getUTCMonth() + 1).padStart(2, '0')}-${String(dt.getUTCDate()).padStart(2, '0')}`
}

// 0 = Monday … 6 = Sunday, matching the backend's day_of_week
export function weekdayOf(key) {
  const [y, m, d] = key.split('-').map(Number)
  return (new Date(Date.UTC(y, m - 1, d)).getUTCDay() + 6) % 7
}

export function monthLabel(key, locale) {
  const [y, m] = key.split('-').map(Number)
  const s = new Date(Date.UTC(y, m - 1, 1)).toLocaleDateString(locale, {
    timeZone: 'UTC', month: 'long', year: 'numeric',
  })
  return s[0].toUpperCase() + s.slice(1)
}

export function formatDay(key, locale, tz, opts = {}) {
  const [y, m, d] = key.split('-').map(Number)
  const s = new Date(Date.UTC(y, m - 1, d, 12)).toLocaleDateString(locale, {
    timeZone: tz, weekday: 'long', day: 'numeric', month: 'long', year: 'numeric', ...opts,
  })
  return s[0].toUpperCase() + s.slice(1)
}

export function formatTime(isoUtc, tz) {
  return new Intl.DateTimeFormat('en-GB', {
    timeZone: tz, hour: '2-digit', minute: '2-digit', hour12: false,
  }).format(new Date(isoUtc))
}

// Short weekday name for calendar headers etc.
export function shortWeekday(weekdayIndex, labels) {
  return labels[weekdayIndex]
}

export function cityOf(tz, lang) {
  const region = tz.split('/').pop().replace(/_/g, ' ')
  if (lang === 'da' && region === 'Copenhagen') return 'København'
  return region
}

// Group opening hours into consecutive weekday ranges with equal times,
// e.g. [{ days: 'Tirsdag – søndag', times: '17:30 – 00:00' }]
export function hoursLines(openingHours, tz, lang) {
  const dayNames = {
    da: ['mandag', 'tirsdag', 'onsdag', 'torsdag', 'fredag', 'lørdag', 'søndag'],
    en: ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'],
  }[lang]
  const short = {
    da: ['man', 'tir', 'ons', 'tor', 'fre', 'lør', 'søn'],
    en: ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'],
  }[lang]
  const fmt = (t) => t.slice(0, 5)
  const sorted = [...openingHours].sort((a, b) => a.day_of_week - b.day_of_week)
  const lines = []
  let run = null
  for (const h of sorted) {
    const times = `${fmt(h.open_time)} – ${fmt(h.close_time)}`
    if (run && run.times === times && h.day_of_week === run.end + 1) {
      run.end = h.day_of_week
    } else {
      run = { start: h.day_of_week, end: h.day_of_week, times }
      lines.push(run)
    }
  }
  return lines.map((r) => ({
    days: r.start === r.end ? dayNames[r.start] : `${short[r.start]} – ${short[r.end]}`,
    daysFull: r.start === r.end ? dayNames[r.start] : `${dayNames[r.start]} – ${dayNames[r.end]}`,
    times: r.times,
  }))
}
