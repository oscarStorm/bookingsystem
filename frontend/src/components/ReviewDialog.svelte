<script>
  // Dialog / Review (Figma 03: 04 Review): summary + duration message over
  // the unchanged slot grid. Focus moves into the dialog while open and is
  // restored to the invoker on close; Escape closes the topmost dialog.
  import Summary from './Summary.svelte'
  import { strings } from '../lib/i18n.js'

  let { venue, dateKey, slotIso, party, onContinue, onClose } = $props()

  let dialog
  let hours = $derived(venue.reservation_duration_minutes / 60)

  export function open() {
    dialog.showModal()
    dialog.querySelector('.btn-primary')?.focus()
  }

  function close() {
    dialog.close()
    onClose?.()
  }

  function continueBooking() {
    dialog.close()
    onContinue?.()
  }
</script>

<dialog bind:this={dialog} aria-labelledby="review-heading" oncancel={(e) => { e.preventDefault(); close() }}>
  <h3 id="review-heading">{$strings.reviewHeading}</h3>
  <Summary {venue} {dateKey} slotIso={slotIso} {party} />
  <p>{$strings.reviewMessage(hours)}</p>
  <div class="actions">
    <button type="button" class="btn btn-secondary" onclick={close}>{$strings.anotherTime}</button>
    <button type="button" class="btn btn-primary" onclick={continueBooking}>{$strings.continue}</button>
  </div>
</dialog>

<style>
  dialog {
    border: none;
    border-radius: 20px;
    padding: 22px;
    width: min(358px, calc(100vw - 32px));
    max-height: 92vh;
    overflow: auto;
    color: var(--ink);
  }
  dialog::backdrop { background: rgba(6, 31, 27, 0.69); }
  h3 { font-size: 32px; line-height: 37px; letter-spacing: -4%; margin-bottom: 16px; }
  p { margin: 18px 0 16px; }
  .actions { display: flex; flex-direction: column; gap: 8px; }
</style>
