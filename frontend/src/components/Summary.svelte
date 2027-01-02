<script>
  // Reservation / Summary (Figma 02): date, bold time + party, timezone caption.
  import { cityOf, formatDay, formatTime } from '../lib/format.js'
  import { lang, strings } from '../lib/i18n.js'

  let { venue, dateKey, slotIso, party } = $props()

  let dateText = $derived(formatDay(dateKey, $lang === 'da' ? 'da-DK' : 'en-GB', venue.timezone))
  let timeText = $derived(formatTime(slotIso, venue.timezone))
  let caption = $derived($strings.summaryCaption(cityOf(venue.timezone, $lang)))
</script>

<div class="summary">
  {dateText}<br />
  <b>{timeText} · {party} {$strings.guestsShort(party)}</b><br />
  <span class="caption">{caption}</span>
</div>
