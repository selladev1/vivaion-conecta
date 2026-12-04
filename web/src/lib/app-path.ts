/** Prefix internal routes and static assets for an optional subpath deployment. */
export function appPath(path: string): string {
  if (!path.startsWith('/') || path.startsWith('//')) {
    throw new Error('appPath expects a root-relative internal path');
  }
  const basePath = import.meta.env.VITE_CONECTA_WEB_BASE_PATH ?? '';
  return `${basePath}${path}`;
}
