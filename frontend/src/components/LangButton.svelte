<script>
  import { lang } from '../lib/i18n.js'
</script>

<!-- Language toggle (44x44 minimum hit area); swaps strings and date formatting
     without losing any selection — flow state lives in stores. -->
<button type="button" class="lang" aria-label={$lang === 'da' ? 'English' : 'Dansk'} onclick={() => lang.set($lang === 'da' ? 'en' : 'da')}>
  {$lang === 'da' ? 'EN' : 'DA'}
</button>

<style>
  .lang {
    width: 44px;
    height: 44px;
    border: none;
    background: transparent;
    color: inherit;
    font-weight: 700;
    font-size: 13px;
    line-height: 18px;
    text-decoration: underline;
    border-radius: 50%;
  }
</style>
