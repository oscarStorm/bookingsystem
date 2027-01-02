import { describe, expect, it } from 'vitest'

import { addDays, cityOf, formatDay, formatTime, hoursLines, todayKey, weekdayOf } from './format.js'

const TZ = 'Europe/Copenhagen'

describe('date keys', () => {
  it('addDays crosses month and year boundaries', () => {
    expect(addDays('2027-01-31', 1)).toBe('2027-02-01')
    expect(addDays('2026-12-31', 1)).toBe('2027-01-01')
    expect(addDays('2027-03-01', -1)).toBe('2027-02-28')
  })
  it('weekdayOf is Monday=0 … Sunday=6', () => {
    expect(weekdayOf('2027-01-04')).toBe(0) // Monday
    expect(weekdayOf('2027-01-10')).toBe(6) // Sunday
  })
})

describe('timezone-aware formatting', () => {
  it('formats a UTC instant in the venue timezone (winter: UTC+1)', () => {
    expect(formatTime('2027-01-05T16:30:00Z', TZ)).toBe('17:30')
  })
  it('formats a UTC instant in summer time (UTC+2)', () => {
    expect(formatTime('2027-07-05T15:30:00Z', TZ)).toBe('17:30')
  })
  it('todayKey returns a YYYY-MM-DD in the venue timezone', () => {
    expect(todayKey(TZ)).toMatch(/^\d{4}-\d{2}-\d{2}$/)
  })
  it('formatDay localizes', () => {
    expect(formatDay('2027-01-05', 'en-GB', TZ)).toContain('January')
    expect(formatDay('2027-01-05', 'da-DK', TZ)).toContain('januar')
  })
  it('cityOf maps Europe/Copenhagen to København in Danish', () => {
    expect(cityOf(TZ, 'da')).toBe('København')
    expect(cityOf(TZ, 'en')).toBe('Copenhagen')
  })
})

describe('hoursLines', () => {
  const openingHours = [1, 2, 3, 4, 5, 6].map((d) => ({
    day_of_week: d,
    open_time: '17:30:00',
    kitchen_close_time: '21:00:00',
    close_time: '00:00:00',
  }))
  it('groups consecutive equal days (Tue–Sun, Monday closed)', () => {
    const lines = hoursLines(openingHours, TZ, 'en')
    expect(lines).toEqual([
      { days: 'Tue – Sun', daysFull: 'Tuesday – Sunday', times: '17:30 – 00:00' },
    ])
  })
  it('localizes day names in Danish', () => {
    const lines = hoursLines(openingHours, TZ, 'da')
    expect(lines[0].daysFull).toBe('tirsdag – søndag')
  })
})
