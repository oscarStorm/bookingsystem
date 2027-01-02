<script>
  // App shell: loads the live venue config once, then routes between the
  // poster/booking flow (same document) and the /cancel/{token} page.
  import { onMount } from 'svelte'

  import BookingFlow from './components/BookingFlow.svelte'
  import CancelPage from './components/CancelPage.svelte'
  import Poster from './components/Poster.svelte'
  import { flow } from './lib/flow.js'
  import { route } from './lib/router.js'
  import { loadVenue, venue } from './lib/venue.js'
  import { strings } from './lib/i18n.js'

  onMount(loadVenue)
</script>

{#if $venue.status === 'loading'}
  <p class="boot"><span class="busy" aria-hidden="true"></span></p>
{:else if $venue.status === 'error'}
  <p class="boot notice" role="alert">{$strings.venueLoadFailed}</p>
{:else if $route.name === 'cancel'}
  <CancelPage token={$route.token} />
{:else if $flow.screen === 'poster'}
  <Poster venue={$venue.data} />
{:else}
  <BookingFlow venue={$venue.data} />
{/if}

<style>
  .boot { display: flex; align-items: center; justify-content: center; min-height: 100vh; margin: 0; }
</style>
