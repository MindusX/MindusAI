/* Mindus Forge - service worker (v__PWA_VERSION__)
 * Volontairement minimal : on ne met JAMAIS en cache les pages, l'API, les sessions
 * ni les flux (chat, appels, médias). Il sert uniquement à :
 *   - rendre l'application installable,
 *   - afficher une page propre quand le réseau est coupé,
 *   - garder les icônes en cache.
 */
const CACHE = 'mf-pwa-v__PWA_VERSION__';
const PRECACHE = [
  '/offline',
  '/static/pwa/icon-192.png',
  '/static/pwa/icon-512.png'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE).then((c) => c.addAll(PRECACHE)).then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;

  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // Pages : toujours le réseau ; si hors connexion -> page /offline
  if (req.mode === 'navigate') {
    event.respondWith(
      fetch(req).catch(() => caches.match('/offline').then((r) => r || Response.error()))
    );
    return;
  }

  // Icônes de l'application : cache d'abord
  if (url.pathname.startsWith('/static/pwa/') && !url.pathname.endsWith('sw.js')) {
    event.respondWith(
      caches.match(req).then((hit) => hit || fetch(req).then((res) => {
        if (res && res.ok) {
          const copy = res.clone();
          caches.open(CACHE).then((c) => c.put(req, copy));
        }
        return res;
      }))
    );
  }
  // Tout le reste (API, auth, médias, flux, Range...) : géré normalement par le navigateur
});
