/**
 * Keep post-authentication navigation on a local page, including malformed URLs.
 * @param {string | null} value
 * @param {string} [fallback]
 * @returns {string}
 */
export function safeNextPath(value, fallback = '/conta/painel') {
  if (!value || !value.startsWith('/') || value.startsWith('//') || /[\\\u0000-\u0020]/.test(value)) return fallback;
  try {
    const target = new URL(value, 'https://conecta.invalid');
    if (target.origin !== 'https://conecta.invalid' || target.pathname === '/conta') return fallback;
    return target.pathname + target.search + target.hash;
  } catch {
    return fallback;
  }
}
