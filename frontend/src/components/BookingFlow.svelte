<script>
  // 02 Choose → 04 Review → 05 Details → 06 Sending → 07 Confirmed.
  // All data is live: venue config from GET /api/venue, slots from
  // GET /api/availability, booking via POST /api/reservations. The draft
  // (contact details + country selection) is preserved across language
  // switches, slot changes and 409 recovery.
  import { apiGet, apiPost } from '../lib/api.js'
  import { flow } from '../lib/flow.js'
  import { formatDay, formatTime, todayKey, weekdayOf } from '../lib/format.js'
  import { lang, strings } from '../lib/i18n.js'
  import { normalizePhone } from '../lib/phone.js'
  import { internalLink, navigate } from '../lib/router.js'
  import CalendarDialog from './CalendarDialog.svelte'
  import LangButton from './LangButton.svelte'
  import PhoneField from './PhoneField.svelte'
  import ReviewDialog from './ReviewDialog.svelte'
  import Summary from './Summary.svelte'
  import VenueCard from './VenueCard.svelte'

  let { venue } = $props()

  let calendar
  let review
  let articleEl
  let requestSeq = 0
  let firstInvalidEl = null

  let locale = $derived($lang === 'da' ? 'da-DK' : 'en-GB')
  let closedDays = $derived(
    new Set([0, 1, 2, 3, 4, 5, 6].filter((d) => !venue.opening_hours.some((h) => h.day_of_week === d))),
  )
  let isClosed = $derived(closedDays.has(weekdayOf($flow.dateKey)))
  let tooLarge = $derived($flow.party > venue.max_online_party_size)
  let dateText = $derived(formatDay($flow.dateKey, locale, venue.timezone))
  let partyOptions = $derived(
    [...Array(venue.max_online_party_size).keys()].map((i) => i + 1).concat([venue.max_online_party_size + 1]),
  )
  let durationHours = $derived(venue.reservation_duration_minutes / 60)

  function loadSlots() {
    const dateKey = $flow.dateKey
    const party = $flow.party
    if (isClosed || tooLarge) {
      flow.update((s) => { s.slots = []; s.slotsStatus = 'ready'; s.slot = null })
      return
    }
    const seq = ++requestSeq
    flow.update((s) => { s.slotsStatus = 'loading'; s.slot = null })
    apiGet(`/api/availability?date=${dateKey}&party_size=${party}`).then((res) => {
      if (seq !== requestSeq) return // a newer request superseded this one
      flow.update((s) => {
        if (res.offline) { s.slotsStatus = 'offline'; return }
        s.slots = res.ok ? res.body.slots : []
        s.slotsStatus = 'ready'
      })
    })
  }

  // Load slots whenever date or party changes; stale responses are ignored.
  $effect(() => {
    $flow.dateKey
    $flow.party
    if ($flow.screen === 'poster') return
    loadSlots()
  })

  // Move focus into the screen when it changes (accessibility).
  $effect(() => {
    $flow.screen
    queueMicrotask(() => articleEl?.focus({ preventScroll: true }))
  })

  function pickSlot(iso) {
    flow.update((s) => { s.slot = iso; s.notice = null })
    review.open()
  }

  function validateDraft() {
    const errors = {}
    if (!$flow.draft.name.trim()) errors.name = true
    if (!normalizePhone($flow.draft.phone, $flow.draft.region)) errors.phone = true
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test($flow.draft.email.trim())) errors.email = true
    flow.update((s) => { s.fieldErrors = errors })
    return Object.keys(errors).length === 0
  }

  async function submit(event) {
    event.preventDefault()
    if ($flow.sending) return // ignore repeat submissions
    if (!validateDraft()) {
      // scroll to and focus the first invalid field
      queueMicrotask(() => {
        const el = articleEl.querySelector('[aria-invalid="true"]')
        el?.focus()
        el?.scrollIntoView({ block: 'center' })
      })
      return
    }
    flow.update((s) => { s.sending = true; s.fieldErrors = {} })
    const phone = normalizePhone($flow.draft.phone, $flow.draft.region)
    const res = await apiPost('/api/reservations', {
      name: $flow.draft.name.trim(),
      email: $flow.draft.email.trim(),
      phone, // single E.164 string, e.g. +4512345678
      party_size: $flow.party,
      starts_at: $flow.slot,
      customer_note: $flow.draft.note.trim() || null,
    })
    flow.update((s) => { s.sending = false })
    if (res.offline) {
      flow.update((s) => { s.fieldErrors = { form: 'offline' } })
      return
    }
    if (res.status === 201) {
      flow.update((s) => { s.result = res.body; s.screen = 'confirmed' })
      return
    }
    if (res.status === 409) {
      // slot taken: show alternative slots, keep the draft, back to the grid
      const alternatives = res.body?.alternative_slots ?? []
      flow.update((s) => {
        s.screen = 'choose'
        s.slot = null
        s.notice = { kind: 'taken', time: formatTime($flow.slot, venue.timezone) }
        if (alternatives.length) {
          s.slots = alternatives
          s.slotsStatus = 'ready'
        } else {
          s.slotsStatus = 'ready' // empty replacement list = fully booked
        }
      })
      return
    }
    if (res.status === 400) {
      // field-level errors from the API (e.g. browser validation bypassed)
      const errors = {}
      for (const e of res.body?.detail ?? []) {
        const field = Array.isArray(e.loc) ? e.loc[e.loc.length - 1] : null
        if (field === 'phone') errors.phone = true
        else if (field === 'name') errors.name = true
        else if (field === 'email') errors.email = true
        else if (field === 'customer_note') errors.note = true
        else errors.form = true
      }
      flow.update((s) => { s.fieldErrors = errors })
      return
    }
    flow.update((s) => { s.fieldErrors = { form: 'failed' } })
  }

  function backToPoster() {
    flow.reset()
    navigate('/')
  }
</script>

<div class="top-row">
  <LangButton />
  <button type="button" class="close" aria-label={$strings.close} onclick={backToPoster}>
    <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M5 5l14 14M19 5 5 19" /></svg>
  </button>
</div>

<header class="site-header">
  <h2 class="card-identity">{venue.name}</h2>
  <VenueCard {venue} />
</header>

<article class="card" tabindex="-1" bind:this={articleEl}>
  {#if $flow.screen === 'choose'}
    <div class="field">
      <label for="guests">{$strings.guests}</label>
      <select id="guests" bind:value={$flow.party} onchange={() => flow.update((s) => { s.slot = null; s.notice = null })}>
        {#each partyOptions as n}
          <option value={n}>{n > venue.max_online_party_size ? $strings.moreThanMax(venue.max_online_party_size) : $strings.guest(n)}</option>
        {/each}
      </select>
    </div>

    <div class="field">
      <span class="field-label" id="date-label">{$strings.date}</span>
      <button type="button" class="date-btn" aria-labelledby="date-label" aria-haspopup="dialog" onclick={() => calendar.open()}>
        <span>{dateText}</span>
        <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M6 9l6 6 6-6" /></svg>
      </button>
    </div>

    <div id="times" aria-live="polite">
      {#if tooLarge}
        <div class="notice" role="alert">
          {$strings.largeParty(venue.max_online_party_size)}
          {#if venue.contact.phone}<br /><a href="tel:{venue.contact.phone.replace(/\s/g, '')}">{$strings.callUs}: {venue.contact.phone}</a>{/if}
          {#if venue.contact.email}<br /><a href="mailto:{venue.contact.email}">{$strings.emailUs}: {venue.contact.email}</a>{/if}
        </div>
      {:else if isClosed}
        <div class="notice" role="alert">
          {$strings.closedDay}
          <br /><button type="button" class="btn btn-secondary" onclick={() => calendar.open()}>{$strings.chooseAnotherDate}</button>
        </div>
      {:else if $flow.slotsStatus === 'loading'}
        <p><span class="busy" aria-hidden="true"></span>{$strings.loadingSlots}</p>
      {:else if $flow.slotsStatus === 'offline'}
        <div class="notice" role="alert">
          {$strings.offline}
          <br /><button type="button" class="btn btn-secondary" onclick={loadSlots}>{$strings.retry}</button>
        </div>
      {:else}
        {#if $flow.notice?.kind === 'taken'}
          <div class="notice" role="alert">{$strings.takenNotice($flow.notice.time)}</div>
        {/if}
        {#if $flow.slots.length === 0}
          <div class="notice" role="alert">
            {$strings.fullDay}
            <br /><button type="button" class="btn btn-secondary" onclick={() => calendar.open()}>{$strings.chooseAnotherDate}</button>
          </div>
        {:else}
          <span class="field-label">{$strings.time}</span>
          <div class="grid">
            {#each $flow.slots as iso}
              <button
                type="button"
                class="slot"
                aria-pressed={$flow.slot === iso ? 'true' : 'false'}
                onclick={() => pickSlot(iso)}
              >{formatTime(iso, venue.timezone)}</button>
            {/each}
          </div>
        {/if}
        <p class="help">
          {$strings.largePartyPrompt(venue.max_online_party_size)}<br />
          {#if venue.contact.phone}<a href="tel:{venue.contact.phone.replace(/\s/g, '')}">{$strings.callUs}: {venue.contact.phone}</a><br />{/if}
          {#if venue.contact.email}<a href="mailto:{venue.contact.email}">{$strings.emailUs}: {venue.contact.email}</a>{/if}
        </p>
      {/if}
    </div>

  {:else if $flow.screen === 'details' || $flow.sending}
    <button type="button" class="back" onclick={() => flow.update((s) => { s.screen = 'choose' })}>← {$strings.changeTime}</button>
    <Summary {venue} dateKey={$flow.dateKey} slotIso={$flow.slot} party={$flow.party} />
    <form novalidate onsubmit={submit}>
      <div class="field">
        <label for="f-name">{$strings.name}</label>
        <input id="f-name" type="text" autocomplete="name" required readonly={$flow.sending} aria-describedby="e-name" aria-invalid={$flow.fieldErrors.name ? 'true' : undefined} bind:value={$flow.draft.name} oninput={() => flow.update((s) => { delete s.fieldErrors.name })} />
        {#if $flow.fieldErrors.name}<span class="error-text" id="e-name" aria-live="polite">{$strings.nameError}</span>{/if}
      </div>
      <PhoneField bind:value={$flow.draft.phone} bind:region={$flow.draft.region} error={$flow.fieldErrors.phone ? '1' : ''} readonly={$flow.sending} />
      <div class="field">
        <label for="f-email">{$strings.email}</label>
        <input id="f-email" type="email" autocomplete="email" required readonly={$flow.sending} aria-describedby="e-email" aria-invalid={$flow.fieldErrors.email ? 'true' : undefined} bind:value={$flow.draft.email} oninput={() => flow.update((s) => { delete s.fieldErrors.email })} />
        {#if $flow.fieldErrors.email}<span class="error-text" id="e-email" aria-live="polite">{$strings.emailError}</span>{/if}
      </div>
      <div class="field">
        <label for="f-note">{$strings.note}</label>
        <textarea id="f-note" readonly={$flow.sending} bind:value={$flow.draft.note}></textarea>
      </div>
      {#if $flow.fieldErrors.form}<div class="notice" role="alert">{$strings.submitFailed}</div>{/if}
      <div role="status">
        {#if $flow.sending}<span class="busy" aria-hidden="true"></span>{$strings.sending}{/if}
      </div>
      <button type="submit" class="btn btn-primary submit" disabled={$flow.sending}>
        {$strings.confirm}
      </button>
    </form>

  {:else if $flow.screen === 'confirmed' && $flow.result}
    <h3 class="confirmed-heading">{$strings.confirmedHeading}</h3>
    <Summary {venue} dateKey={$flow.dateKey} slotIso={$flow.result.starts_at} party={$flow.result.party_size} />
    <p>{$strings.welcome}</p>
    {#if $flow.result.cancellation_link}
      <a class="btn btn-secondary cancel-link" href={$flow.result.cancellation_link} use:internalLink>
        {$strings.cancelLink}
      </a>
      <p class="link-text"><a href={$flow.result.cancellation_link} use:internalLink>{$flow.result.cancellation_link}</a></p>
    {/if}
    <a class="btn btn-secondary" href="/" onclick={(e) => { e.preventDefault(); backToPoster() }}>{$strings.returnHome(venue.name)}</a>
  {/if}
</article>

<CalendarDialog bind:this={calendar} {venue} bind:selected={$flow.dateKey} onPick={() => {}} />
<ReviewDialog
  bind:this={review}
  {venue}
  dateKey={$flow.dateKey}
  slotIso={$flow.slot}
  party={$flow.party}
  onContinue={() => flow.update((s) => { s.screen = 'details' })}
/>

<style>
  :host { display: block; }
  .top-row {
    display: flex; justify-content: space-between; align-items: center;
    height: 84px; padding: 0 16px;
  }
  .close {
    width: 48px; height: 48px; border-radius: 50%;
    border: 1.5px solid var(--ink); background: var(--white);
    display: flex; align-items: center; justify-content: center;
  }
  .close svg { width: 25px; height: 25px; }
  .site-header { padding: 0 16px; }
  .card-identity { display: none; }
  .card {
    margin: 16px auto 32px;
    width: min(358px, calc(100vw - 32px));
    background: var(--white);
    border: 1px solid var(--line);
    border-radius: 18px;
    padding: 22px 18px 20px;
    display: flex;
    flex-direction: column;
    gap: 22px;
    outline: none;
  }
  .field { display: flex; flex-direction: column; gap: 10px; }
  .field > label, .field-label { font-weight: 700; font-size: 15px; line-height: 20px; }
  .field input, .field select, .field textarea {
    min-height: 52px; padding: 12px; border-radius: 10px;
    border: 1px solid var(--input-line); background: var(--white);
    font: inherit; color: var(--ink); width: 100%;
  }
  .field textarea { min-height: 90px; resize: vertical; }
  .field [aria-invalid='true'] { border: 2px solid var(--error); }
  .error-text { color: var(--error); font-size: 14px; line-height: 20px; }
  .date-btn {
    display: flex; align-items: center; justify-content: space-between;
    min-height: 52px; padding: 12px; border-radius: 10px;
    border: 1px solid var(--input-line); background: var(--white);
    font: inherit; color: var(--ink); width: 100%;
  }
  .date-btn svg { width: 21px; height: 21px; }
  .grid {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 8px;
    margin-top: 10px;
  }
  .slot {
    height: 48px; border-radius: 10px;
    border: 1px solid var(--input-line); background: var(--white);
    font-weight: 700; font-size: 14px; line-height: 20px; color: var(--ink);
  }
  .slot:hover { background: var(--sage); }
  .slot[aria-pressed='true'] {
    background: var(--ink); color: var(--white);
    box-shadow: 0 0 0 2px var(--white), 0 0 0 4px var(--ink);
  }
  .help { font-size: 14px; line-height: 20px; border-top: 1px solid var(--line); padding-top: 18px; }
  .help a { text-decoration: none; font-weight: 700; }
  .back {
    align-self: flex-start; min-height: 44px;
    border: none; background: none; padding: 0;
    font-weight: 700; font-size: 15px; color: var(--ink);
  }
  form { display: flex; flex-direction: column; gap: 18px; }
  .submit { width: 100%; }
  .confirmed-heading { font-size: 32px; line-height: 37px; letter-spacing: -4%; }
  .cancel-link { width: 100%; }
  .link-text { font-size: 14px; word-break: break-all; }
  .link-text a { min-height: 0; }
  @media (min-width: 900px) {
    .card { width: 430px; }
    .site-header { display: flex; flex-direction: column; align-items: center; }
    .site-header .card-identity { display: block; font-size: 37px; letter-spacing: -7%; }
  }
  @media (max-width: 359px) {
    .card { width: min(288px, calc(100vw - 32px)); padding: 14px; }
    .grid { grid-template-columns: repeat(3, 1fr); }
  }
</style>
