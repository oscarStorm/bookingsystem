// Minimal history-API router. Customer routes live in the same document
// (Figma: "In the application keep the same document"); /cancel/{token} is a
// deep-linkable client route served by the FastAPI SPA fallback on refresh.
import { writable } from 'svelte/store'

function parse(pathname) {
  const m = /^\/cancel\/([0-9a-fA-F-]{36})\/?$/.exec(pathname)
  if (m) return { name: 'cancel', token: m[1] }
  return { name: 'home' }
}

export const route = writable(parse(window.location.pathname))

window.addEventListener('popstate', () => route.set(parse(window.location.pathname)))

export function navigate(path) {
  window.history.pushState({}, '', path)
  route.set(parse(path))
}

// Svelte action: turn same-origin app links into client-side navigations.
export function internalLink(node) {
  const onClick = (event) => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    const href = node.getAttribute('href')
    if (!href || !href.startsWith('/')) return
    event.preventDefault()
    navigate(href)
  }
  node.addEventListener('click', onClick)
  return { destroy: () => node.removeEventListener('click', onClick) }
}
