// DA/EN string collection (Figma 01 Foundations: the language toggle swaps
// strings and date formatting without losing any selection — all flow state
// lives in stores, never in the strings).
import { derived, writable } from 'svelte/store'

export const lang = writable('da') // 'da' | 'en'

if (typeof document !== 'undefined') {
  lang.subscribe((l) => { document.documentElement.lang = l })
}

export const dictionaries = {
  da: {
    location: (city) => `RESTAURANT · ${city.toUpperCase()}`,
    book: 'Book bord',
    hoursLabel: 'Åbningstider',
    chooseAnotherDate: 'Vælg en anden dato',
    loadingSlots: 'Henter ledige tider…',
    offline: 'Ingen forbindelse. Kontrollér dit netværk.',
    retry: 'Prøv igen',
    closedDay: 'Vi holder lukket denne dag.',
    fullDay: 'Alt er booket denne dag.',
    largeParty: (max) => `Vi tager imod op til ${max} gæster online. Kontakt os for et større bord.`,
    largePartyPrompt: (max) => `Er I flere end ${max}?`,
    callUs: 'Ring til os',
    emailUs: 'Skriv til os',
    guests: 'Antal gæster',
    guest: (n) => (n === 1 ? '1 gæst' : `${n} gæster`),
    moreThanMax: (max) => `${max}+`,
    date: 'Dato',
    time: 'Tidspunkt',
    close: 'Luk',
    prevMonth: 'Forrige måned',
    nextMonth: 'Næste måned',
    weekdays: ['Ma', 'Ti', 'On', 'To', 'Fr', 'Lø', 'Sø'],
    reviewHeading: 'Dit bord',
    reviewMessage: (hours) =>
      `Bordet er jeres i ${hours}. Fortæl os gerne om allergier på næste side.`,
    anotherTime: 'Anden tid',
    continue: 'Fortsæt',
    changeTime: 'Skift tid',
    name: 'Navn',
    nameError: 'Skriv dit navn.',
    phone: 'Telefon',
    countryCode: 'Landekode',
    phoneHintDK: '8 cifre, fx 12 34 56 78',
    phoneHintOther: 'Indtast nummeret for det valgte land.',
    phoneErrorDK: 'Indtast et dansk telefonnummer på 8 cifre.',
    phoneErrorOther: 'Indtast et gyldigt nummer for det valgte land.',
    email: 'E-mail',
    emailError: 'Skriv en gyldig e-mailadresse.',
    note: 'Besked (valgfri)',
    confirm: 'Bekræft reservation',
    sending: 'Bekræfter…',
    confirmedHeading: 'Bordet er dit',
    welcome: 'Vi glæder os til at se dig.',
    cancelLink: 'Annullér reservation',
    returnHome: (name) => `Tilbage til ${name}`,
    takenNotice: (time) =>
      `${time} er lige blevet booket. Vi har gemt dine oplysninger. Vælg en anden tid.`,
    submitFailed: 'Noget gik galt. Prøv igen.',
    cancelHeading: 'Annullér reservation?',
    cancelExplanation: 'Bordet bliver frigivet, når du bekræfter.',
    yesCancel: 'Ja, annullér',
    keepBooking: 'Behold reservation',
    cancelledHeading: 'Reservation annulleret',
    alreadyCancelledHeading: 'Allerede annulleret',
    invalidLinkHeading: 'Linket er ugyldigt',
    invalidLinkGuidance: 'Åbn det seneste link i din mail, eller kontakt os ovenfor.',
    loadingReservation: 'Henter reservation…',
    summaryCaption: (city) => `Lokal tid i ${city}`,
    venueLoadFailed: 'Vi kunne ikke hente restaurantens oplysninger. Prøv igen senere.',
    guestsShort: (n) => (n === 1 ? 'gæst' : 'gæster'),
    guestsShortEn: (n) => (n === 1 ? 'guest' : 'guests'),
  },
  en: {
    location: (city) => `RESTAURANT · ${city.toUpperCase()}`,
    book: 'Book a table',
    hoursLabel: 'Opening hours',
    chooseAnotherDate: 'Choose another date',
    loadingSlots: 'Finding tables…',
    offline: 'Connection lost. Check your network.',
    retry: 'Retry',
    closedDay: 'We are closed on this date.',
    fullDay: 'Fully booked on this date.',
    largeParty: (max) => `Online bookings are for up to ${max} guests. Contact us for a larger table.`,
    largePartyPrompt: (max) => `More than ${max} guests?`,
    callUs: 'Call us',
    emailUs: 'Email us',
    guests: 'Party size',
    guest: (n) => (n === 1 ? '1 guest' : `${n} guests`),
    moreThanMax: (max) => `${max}+`,
    date: 'Date',
    time: 'Time',
    close: 'Close',
    prevMonth: 'Previous month',
    nextMonth: 'Next month',
    weekdays: ['Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su'],
    reviewHeading: 'Your table',
    reviewMessage: (hours) =>
      `Your table is yours for ${hours}. Tell us about any allergies on the next page.`,
    anotherTime: 'Another time',
    continue: 'Continue',
    changeTime: 'Change time',
    name: 'Name',
    nameError: 'Enter your name.',
    phone: 'Phone',
    countryCode: 'Country code',
    phoneHintDK: '8 digits, e.g. 12 34 56 78',
    phoneHintOther: 'Enter the number for the selected country.',
    phoneErrorDK: 'Enter an 8-digit Danish phone number.',
    phoneErrorOther: 'Enter a valid number for the selected country.',
    email: 'Email',
    emailError: 'Enter a valid email address.',
    note: 'Note (optional)',
    confirm: 'Confirm booking',
    sending: 'Confirming…',
    confirmedHeading: 'Your table is booked',
    welcome: 'We look forward to seeing you.',
    cancelLink: 'Cancel booking',
    returnHome: (name) => `Return to ${name}`,
    takenNotice: (time) =>
      `${time} was just taken. Your details are saved. Choose another time.`,
    submitFailed: 'Something went wrong. Try again.',
    cancelHeading: 'Cancel booking?',
    cancelExplanation: 'Confirming will release your table.',
    yesCancel: 'Yes, cancel',
    keepBooking: 'Keep booking',
    cancelledHeading: 'Booking cancelled',
    alreadyCancelledHeading: 'Already cancelled',
    invalidLinkHeading: 'Invalid link',
    invalidLinkGuidance: 'Open the latest link in your email or contact us above.',
    loadingReservation: 'Loading reservation…',
    summaryCaption: (city) => `Local time in ${city}`,
    venueLoadFailed: 'We could not load the restaurant details. Please try again later.',
    guestsShort: (n) => (n === 1 ? 'guest' : 'guests'),
    guestsShortEn: (n) => (n === 1 ? 'guest' : 'guests'),
  },
}

export const strings = derived(lang, (l) => dictionaries[l])

// Convenience for non-reactive contexts (tests, plain JS helpers).
export function tr(key, ...args) {
  let l = 'da'
  const unsub = lang.subscribe((v) => { l = v })
  unsub()
  const entry = dictionaries[l][key]
  return typeof entry === 'function' ? entry(...args) : entry
}
