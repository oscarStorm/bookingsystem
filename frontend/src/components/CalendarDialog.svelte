<script>
  // Calendar overlay (Figma 03: 03 Calendar): Monday-first month grid, 44px day
  // circles. Dates before today, beyond the booking horizon, and closed
  // weekdays (no opening-hours row) are disabled; month navigation is bounded
  // the same way. Accessible label on each day = the full date.
  import { addDays, formatDay, monthLabel, todayKey, weekdayOf } from '../lib/format.js'
  import { lang, strings } from '../lib/i18n.js'

  let { venue, selected = $bindable(), onPick } = $props()

  let dialog
  let viewYear = $state(0)
  let viewMonth = $state(0) // 0-based

  let today = $derived(todayKey(venue.timezone))
  let last = $derived(addDays(today, venue.booking_horizon_days))
  let closedDays = $derived(new Set([0, 1, 2, 3, 4, 5, 6].filter((d) => !venue.opening_hours.some((h) => h.day_of_week === d))))

  let locale = $derived($lang === 'da' ? 'da-DK' : 'en-GB')

  let cells = $derived.by(() => {
    const firstKey = `${viewYear}-${String(viewMonth + 1).padStart(2, '0')}-01`
    const offset = weekdayOf(firstKey) // Monday-first grid
    const daysInMonth = new Date(Date.UTC(viewYear, viewMonth + 1, 0)).getUTCDate()
    const out = []
    for (let i = 0; i < offset; i++) out.push(null)
    for (let d = 1; d <= daysInMonth; d++) {
      out.push(`${viewYear}-${String(viewMonth + 1).padStart(2, '0')}-${String(d).padStart(2, '0')}`)
    }
    return out
  })

  let monthText = $derived(monthLabel(`${viewYear}-${String(viewMonth + 1).padStart(2, '0')}-01`, locale))
  let canPrev = $derived(`${viewYear}-${String(viewMonth + 1).padStart(2, '0')}` > today.slice(0, 7))
  let lastMonthKey = $derived(last.slice(0, 7))
  let canNext = $derived(`${viewYear}-${String(viewMonth + 1).padStart(2, '0')}` < lastMonthKey)

  export function open() {
    const [y, m] = (selected || today).split('-').map(Number)
    viewYear = y
    viewMonth = m - 1
    dialog.showModal()
    // focus the selected day, else the first enabled day
    const el = dialog.querySelector('[aria-pressed="true"]') || dialog.querySelector('.days button:not([disabled])')
    el?.focus()
  }

  function pick(key) {
    selected = key
    dialog.close()
    onPick?.(key)
  }

  function shift(delta) {
    let m = viewMonth + delta
    let y = viewYear
    while (m < 0) { m += 12; y -= 1 }
    while (m > 11) { m -= 12; y += 1 }
    viewYear = y
    viewMonth = m
  }
</script>

<dialog bind:this={dialog} aria-labelledby="cal-heading" onclose={() => {}}>
  <div class="month">
    <button type="button" aria-label={$strings.prevMonth} disabled={!canPrev} onclick={() => shift(-1)}>←</button>
    <h3 id="cal-heading">{monthText}</h3>
    <button type="button" aria-label={$strings.nextMonth} disabled={!canNext} onclick={() => shift(1)}>→</button>
  </div>
  <div class="weekdays">
    {#each $strings.weekdays as w}<small>{w}</small>{/each}
  </div>
  <div class="days">
    {#each cells as key}
      {#if key === null}
        <i></i>
      {:else}
        <button
          type="button"
          aria-label={formatDay(key, locale, venue.timezone)}
          aria-pressed={key === selected ? 'true' : 'false'}
          disabled={key < today || key > last || closedDays.has(weekdayOf(key))}
          onclick={() => pick(key)}
        >{Number(key.slice(8, 10))}</button>
      {/if}
    {/each}
  </div>
  <button type="button" class="close" aria-label={$strings.close} onclick={() => dialog.close()}>
    <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M5 5l14 14M19 5 5 19" /></svg>
  </button>
</dialog>

<style>
  dialog {
    border: none;
    border-radius: 20px;
    padding: 16px;
    width: min(352px, calc(100vw - 32px));
    color: var(--ink);
  }
  dialog::backdrop { background: rgba(6, 31, 27, 0.69); }
  .month { display: flex; align-items: center; justify-content: space-between; height: 44px; gap: 10px; }
  .month h3 { font-size: 20px; }
  .month button { width: 44px; height: 44px; border: 1px solid var(--line); background: var(--white); border-radius: 10px; font-size: 18px; }
  .month button:disabled { opacity: 0.42; cursor: default; }
  .weekdays { display: grid; grid-template-columns: repeat(7, 44px); height: 30px; margin-top: 10px; }
  .weekdays small { display: flex; align-items: center; justify-content: center; font-size: 12px; opacity: 0.7; }
  .days { display: grid; grid-template-columns: repeat(7, 44px); gap: 0; margin: 10px 0; justify-content: center; }
  .days button {
    width: 44px; height: 44px; border-radius: 50%;
    border: none; background: transparent;
    font-size: 16px; line-height: 20px; color: var(--ink);
  }
  .days button:hover:not(:disabled) { background: var(--sage); }
  .days button[aria-pressed='true'] {
    background: var(--ink); color: var(--white);
    box-shadow: 0 0 0 2px var(--white), 0 0 0 4px var(--ink);
  }
  .days button:disabled { opacity: 0.42; cursor: default; }
  .close {
    width: 48px; height: 48px; border-radius: 50%;
    border: 1.5px solid var(--ink); background: var(--white);
    display: inline-flex; align-items: center; justify-content: center;
    margin-top: 10px;
  }
  .close svg { width: 25px; height: 25px; }
  @media (max-width: 359px) {
    dialog { width: min(320px, calc(100vw - 32px)); }
    .weekdays, .days { grid-template-columns: repeat(7, minmax(0, 1fr)); width: 100%; }
  }
</style>
