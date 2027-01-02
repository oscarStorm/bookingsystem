<script>
  // Field / Tel (Figma 02 + ticket 10): labelled country-code selector
  // (default 🇩🇰 +45 in both languages) + number input. Validation mirrors the
  // server: DK = exactly 8 national digits (optionally +45 once); other
  // countries validated with libphonenumber-js against the selected country.
  // The canonical E.164 string is what gets submitted as a single `phone`.
  import { getCountryCallingCode } from 'libphonenumber-js'

  import { countryOptions, flagOf, formatPhone } from '../lib/phone.js'
  import { lang, strings } from '../lib/i18n.js'

  let { value = $bindable(), region = $bindable(), error = $bindable(), readonly = false } = $props()

  let callingCode = $derived(getCountryCallingCode(region))

  let options = $derived(countryOptions($lang === 'da' ? 'da' : 'en'))
  let hint = $derived(
    region === 'DK' ? $strings.phoneHintDK : $strings.phoneHintOther,
  )
  let errorText = $derived(
    error ? (region === 'DK' ? $strings.phoneErrorDK : $strings.phoneErrorOther) : '',
  )

  function onBlur() {
    const formatted = formatPhone(value, region)
    if (formatted) value = formatted
  }
</script>

<div class="field tel-field">
  <label for="phone-input">{$strings.phone}</label>
  <div class="phone-row">
    <div class="dial">
      <span class="dial-text" aria-hidden="true">{flagOf(region)} +{callingCode} ▾</span>
      <select
        class="dial-select"
        aria-label={$strings.countryCode}
        disabled={readonly}
        bind:value={region}
        onchange={() => { error = '' }}
      >
        {#each options as opt}
          <option value={opt.code}>{opt.name} ({opt.callingCode})</option>
        {/each}
      </select>
    </div>
    <input
      id="phone-input"
      type="tel"
      inputmode="tel"
      autocomplete="tel-national"
      required
      readonly={readonly}
      aria-describedby="phone-hint phone-error"
      aria-invalid={error ? 'true' : undefined}
      bind:value
      oninput={() => { error = '' }}
      onblur={onBlur}
    />
  </div>
  <small class="hint" id="phone-hint">{hint}</small>
  <span class="error-text" id="phone-error" aria-live="polite">{errorText}</span>
</div>

<style>
  .phone-row { display: flex; gap: 8px; }
  .dial { position: relative; width: 112px; flex: 0 0 112px; }
  .dial-text {
    position: absolute; inset: 0;
    display: flex; align-items: center; justify-content: center;
    pointer-events: none;
    font-size: 15px;
    white-space: nowrap;
  }
  .dial-select {
    width: 100%; min-height: 52px;
    opacity: 0; /* native select is the accessible control; the label shows flag + code */
    cursor: pointer;
  }
  .tel-field input { flex: 1; min-width: 0; }
  @media (max-width: 359px) {
    .dial { width: 99px; flex-basis: 99px; }
  }
</style>
