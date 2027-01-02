<script>
  // Venue card (Figma 02: Venue) — shown at the top of the booking screens.
  let { venue } = $props()
</script>

<div class="venue-card">
  <div class="identity">{venue.name}</div>
  {#if venue.contact.address}
    <a class="row" target="_blank" rel="noopener" href="https://maps.google.com/?q={encodeURIComponent(venue.contact.address)}">{venue.contact.address}</a>
  {/if}
  {#if venue.contact.phone || venue.contact.email}
    <div class="row contact-row">
      {#if venue.contact.phone}
        <a href="tel:{venue.contact.phone.replace(/\s/g, '')}">{venue.contact.phone}</a>
      {/if}
      {#if venue.contact.email}
        <a href="mailto:{venue.contact.email}">{venue.contact.email}</a>
      {/if}
    </div>
  {/if}
</div>

<style>
  .venue-card {
    background: var(--sage);
    border-radius: 18px;
    padding: 14px 18px 8px;
  }
  .identity {
    font-family: var(--font-identity);
    font-size: 37px;
    line-height: 44px;
    letter-spacing: -7%;
    min-height: 44px;
  }
  .row { min-height: 44px; text-decoration: none; font-size: 15px; }
  .contact-row {
    display: flex;
    justify-content: space-between;
    gap: 12px;
    margin-bottom: -6px;
    flex-wrap: wrap;
  }
  @media (max-width: 359px) {
    .venue-card { padding: 14px; }
    .row { font-size: 12px; line-height: 18px; }
  }
</style>
