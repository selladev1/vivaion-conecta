/** @typedef {'disabled' | 'available' | 'linked' | 'signed-out' | 'unavailable'} VivaionIdentityStatus */

/**
 * @param {typeof fetch} request
 * @returns {Promise<VivaionIdentityStatus>}
 */
export async function readVivaionIdentity(request = fetch) {
  try {
    const response = await request('/api/v1/auth/me', { credentials: 'same-origin', cache: 'no-store' });
    if (response.status === 401) return 'signed-out';
    if (!response.ok) return 'unavailable';
    const identity = (await response.json())?.vivaion_identity;
    if (typeof identity?.enabled !== 'boolean' || typeof identity.linked !== 'boolean') return 'unavailable';
    if (!identity.enabled) return 'disabled';
    return identity.linked ? 'linked' : 'available';
  } catch {
    return 'unavailable';
  }
}

/**
 * Resolve the handoff issued by the authenticated, same-origin logout API.
 * @param {Response} response
 * @param {string} fallback
 * @returns {Promise<string>}
 */
export async function vivaionLogoutDestination(response, fallback) {
  const result = await response.json().catch(() => null);
  if (typeof result?.logout_url !== 'string') return fallback;
  let destination;
  try {
    destination = new URL(result.logout_url);
  } catch {
    return fallback;
  }
  if (destination.username || destination.password || !destination.pathname.endsWith('/logout')) return fallback;
  const loopback = ['localhost', '127.0.0.1', '[::1]'].includes(destination.hostname);
  if (destination.protocol === 'https:' || (destination.protocol === 'http:' && loopback)) return destination.href;
  return fallback;
}
