<script>
  // Self-cancel page (Figma 03: 08 Cancel / 09 Cancelled / 10 Already
  // cancelled / 11 Invalid). Reached via the manage-token link
  // /cancel/{token}. Opening the link is read-only (GET); cancelling happens
  // only on explicit confirmation (POST) and repeated requests are handled.
  import { onMount } from 'svelte'

  import { apiGet, apiPost } from '../lib/api.js'
  import { flow } from '../lib/flow.js'
  import { strings } from '../lib/i18n.js'
  import { navigate } from '../lib/router.js'
  import { venue as venueStore, loadVenue } from '../lib/venue.js'
  import LangButton from './LangButton.svelte'
  import Summary from './Summary.svelte'
  import VenueCard from './VenueCard.svelte'

  let { token } = $props()

  // state: loading | ask | cancelled | already | invalid | error
  let state = $state('loading')
  let reservation = $state(null)
  let venue = $derived($venueStore.data)

  onMount(async () => {
    if (!venue) await loadVenue()
    const res = await apiGet(`/api/reservations/cancel/${token}`)
    if (res.offline) { state = 'error'; return }
    if (res.status === 404) { state = 'invalid'; return }
    if (!res.ok) { state = 'error'; return }
    reservation = res.body
    state = reservation.status === 'cancelled' ? 'already' : 'ask'
  })

  function goHome(e) {
    e.preventDefault()
    flow.reset()
    navigate('/')
  }

  async function confirmCancel() {
    const res = await apiPost(`/api/reservations/cancel/${token}`, {})
    if (res.offline || !res.ok) { state = 'error'; return }
    reservation = res.body
    state = 'cancelled'
  }
</script>

<div class="page">
  <div class="top-row">
    <LangButton />
  </div>
  {#if venue}
    <header class="site-header"><VenueCard {venue} /></header>
  {/if}

  <article class="card" tabindex="-1">
    {#if state === 'loading'}
      <h3><span class="busy" aria-hidden="true"></span>{$strings.loadingReservation}</h3>
    {:else if state === 'ask' && reservation && venue}
      <h3>{$strings.cancelHeading}</h3>
      <Summary {venue} dateKey={formatDayKey(reservation.starts_at, venue.timezone)} slotIso={reservation.starts_at} party={reservation.party_size} />
      <p>{$strings.cancelExplanation}</p>
      <button type="button" class="btn btn-danger" onclick={confirmCancel}>{$strings.yesCancel}</button>
      <a class="btn btn-secondary" href="/" onclick={goHome}>{$strings.keepBooking}</a>
    {:else if state === 'cancelled' && reservation && venue}
      <h3>{$strings.cancelledHeading}</h3>
      <Summary {venue} dateKey={formatDayKey(reservation.starts_at, venue.timezone)} slotIso={reservation.starts_at} party={reservation.party_size} />
      <a class="btn btn-secondary" href="/" onclick={goHome}>{$strings.returnHome(venue.name)}</a>
    {:else if state === 'already' && reservation && venue}
      <h3>{$strings.alreadyCancelledHeading}</h3>
      <Summary {venue} dateKey={formatDayKey(reservation.starts_at, venue.timezone)} slotIso={reservation.starts_at} party={reservation.party_size} />
      <a class="btn btn-secondary" href="/" onclick={goHome}>{$strings.returnHome(venue.name)}</a>
    {:else if state === 'invalid'}
      <h3>{$strings.invalidLinkHeading}</h3>
      <p>{$strings.invalidLinkGuidance}</p>
      <a class="btn btn-secondary" href="/" onclick={goHome}>{$strings.returnHome(venue?.name ?? '—')}</a>
    {:else}
      <h3>{$strings.submitFailed}</h3>
      <a class="btn btn-secondary" href="/" onclick={goHome}>{$strings.returnHome(venue?.name ?? '—')}</a>
    {/if}
  </article>
</div>

<script module>
  // Restaurant-local calendar date of a UTC ISO instant, as YYYY-MM-DD.
  function formatDayKey(isoUtc, tz) {
    const parts = new Intl.DateTimeFormat('en-CA', {
      timeZone: tz, year: 'numeric', month: '2-digit', day: '2-digit',
    }).formatToParts(new Date(isoUtc))
    const get = (t) => parts.find((p) => p.type === t).value
    return `${get('year')}-${get('month')}-${get('day')}`
  }
</script>

<style>
  .page { min-height: 100vh; display: flex; flex-direction: column; }
  .top-row { display: flex; justify-content: flex-end; align-items: center; height: 84px; padding: 0 16px; }
  .site-header { padding: 0 16px; display: flex; justify-content: center; }
  .card {
    margin: 16px auto 32px;
    width: min(358px, calc(100vw - 32px));
    background: var(--white);
    border: 1px solid var(--line);
    border-radius: 18px;
    padding: 22px 18px 20px;
    display: flex; flex-direction: column; gap: 18px;
    outline: none;
  }
  h3 { font-size: 32px; line-height: 37px; letter-spacing: -4%; }
  @media (min-width: 900px) { .card { width: 430px; } }
  @media (max-width: 359px) { .card { width: min(288px, calc(100vw - 32px)); padding: 14px; } }
</style>
