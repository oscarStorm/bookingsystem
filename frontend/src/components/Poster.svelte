<script>
  // 01 Poster: full-bleed photo, identity, opening hours, contact links and the
  // booking action. All content is live venue data (GET /api/venue).
  import LangButton from './LangButton.svelte'
  import { flow } from '../lib/flow.js'
  import { cityOf, hoursLines } from '../lib/format.js'
  import { lang, strings } from '../lib/i18n.js'

  let { venue } = $props()

  const arrow = 'M3 12h18m-7-7 7 7-7 7'
  let city = $derived(cityOf(venue.timezone, $lang))
  let lines = $derived(hoursLines(venue.opening_hours, venue.timezone, $lang))
</script>

<section class="poster" aria-label={venue.name}>
  <img class="photo" src="/forrest.webp" alt="" aria-hidden="true" />
  <div class="shade" aria-hidden="true"></div>
  <div class="lang-slot"><LangButton /></div>

  <div class="book-col">
    <button type="button" class="btn btn-primary btn-book" onclick={() => { flow.start(venue); flow.load(venue) }}>
      {$strings.book}
      <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d={arrow} /></svg>
    </button>
  </div>

  <div class="hero">
    <div class="location">{$strings.location(city)}</div>
    <h1 class="identity">{venue.name}</h1>
    <div class="hours">
      {#each lines as line}
        <div>{line.daysFull} · {line.times}</div>
      {/each}
    </div>
  </div>

  <div class="contacts">
    {#if venue.contact.address}
      <a target="_blank" rel="noopener" href="https://maps.google.com/?q={encodeURIComponent(venue.contact.address)}">{venue.contact.address}</a>
    {/if}
    {#if venue.contact.phone}
      <a href="tel:{venue.contact.phone.replace(/\s/g, '')}">{venue.contact.phone}</a>
    {/if}
    {#if venue.contact.email}
      <a href="mailto:{venue.contact.email}">{venue.contact.email}</a>
    {/if}
  </div>
</section>

<style>
  .poster {
    position: relative;
    min-height: 100vh;
    min-height: 100dvh;
    color: var(--white);
    overflow: hidden;
    display: flex;
    flex-direction: column;
  }
  .photo {
    position: absolute; inset: 0;
    width: 100%; height: 100%;
    object-fit: cover;
    object-position: 52% 50%;
  }
  /* vertical gradient: white 27% at top, transparent mid, deep ink at bottom */
  .shade {
    position: absolute; inset: 0;
    background: linear-gradient(
      to bottom,
      rgba(255, 255, 255, 0.27) 0%,
      rgba(255, 255, 255, 0) 55%,
      rgba(0, 31, 25, 0.67) 80%,
      rgba(0, 30, 25, 0.9) 100%
    );
  }
  .lang-slot { position: absolute; top: 16px; right: 16px; z-index: 2; color: var(--white); }
  .hero {
    position: relative;
    z-index: 1;
    order: 1;
    margin-top: 110px;
    display: flex;
    flex-direction: column;
    align-items: center;
    text-align: center;
    padding: 0 16px;
    gap: 24px;
  }
  .book-col {
    position: relative;
    z-index: 1;
    order: 2;
    display: flex;
    justify-content: center;
    margin-top: 29px;
  }
  .location {
    font-weight: 700; font-size: 11px; line-height: 14px;
    letter-spacing: 3.4px; text-transform: uppercase;
  }
  .identity {
    font-size: 101px; line-height: 128px; letter-spacing: -7%;
  }
  .hours { font-weight: 700; font-size: 16px; line-height: 25px; }
  .contacts {
    position: relative;
    z-index: 1;
    order: 3;
    margin-top: auto;
    display: flex;
    flex-direction: column;
    align-items: center;
    padding: 29px 0 51px;
    font-size: 15px; line-height: 20px;
  }
  .contacts a { color: var(--white); text-decoration: none; }
  .contacts a + a { border-top: 1px solid rgba(255, 255, 255, 0.31); }

  /* S 320: compact identity, tighter stack, keep the action visible */
  @media (max-width: 359px) {
    .hero { margin-top: 81px; }
    /* 83/105 per the design, clamped so a long restaurant name still fits 320px */
    .identity { font-size: min(83px, 17.5vw); line-height: 105px; overflow-wrap: anywhere; }
    .contacts { padding-bottom: 43px; }
  }

  /* D 1440: three-column row, light gradient, ink contact links */
  @media (min-width: 900px) {
    .poster {
      flex-direction: row;
      align-items: center;
      justify-content: center;
      gap: 0;
      padding: 86px;
      color: var(--ink);
    }
    .photo { object-position: 50% 50%; }
    .shade {
      background: linear-gradient(
        to bottom,
        rgba(251, 252, 249, 0.31) 0%,
        rgba(237, 243, 237, 0.72) 45%,
        rgba(224, 236, 227, 0.63) 60%,
        rgba(224, 236, 227, 0) 84%
      );
    }
    .lang-slot { top: 26px; right: 32px; color: var(--ink); }
    .book-col { order: 1; flex: 0 0 403px; margin-top: 0; justify-content: flex-start; }
    .hero { order: 2; margin-top: 0; flex: 0 0 462px; align-items: center; }
    .identity { font-size: 130px; line-height: 164px; }
    .contacts { order: 3; margin-top: 0; flex: 0 0 403px; align-items: flex-start; padding: 0; }
    .contacts a { color: var(--ink); font-weight: 700; }
    .contacts a + a { border-top: 1px solid rgba(16, 56, 45, 0.31); }
  }
</style>
