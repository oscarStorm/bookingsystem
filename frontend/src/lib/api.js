// Thin fetch wrappers. HTTP error statuses are returned, not thrown, so the
// flow can branch on them (400 field errors, 409 alternative slots, 404);
// only network failures come back as { offline: true }.

async function request(method, path, payload) {
  let response
  try {
    response = await fetch(path, {
      method,
      headers: payload !== undefined ? { 'Content-Type': 'application/json', Accept: 'application/json' } : { Accept: 'application/json' },
      body: payload !== undefined ? JSON.stringify(payload) : undefined,
      credentials: 'same-origin',
    })
  } catch {
    return { offline: true, ok: false, status: 0, body: null }
  }
  let body = null
  try { body = await response.json() } catch { /* non-JSON body */ }
  return { offline: false, ok: response.ok, status: response.status, body }
}

export const apiGet = (path) => request('GET', path)
export const apiPost = (path, payload) => request('POST', path, payload)
