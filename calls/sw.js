// Call Questions offline support. Everything is saved on first visit and served from the phone,
// so the app opens instantly with or without signal. A new build has a new cache name and replaces the old one.
const CACHE = 'calls-69f9deaedb';
const SHELL = ["./", "./index.html", "./manifest.webmanifest", "./icon-192.png", "./icon-180.png", "./icon-512.png", "./fonts/atkinson-hyperlegible-400.woff2", "./fonts/atkinson-hyperlegible-700.woff2", "./fonts/barlow-condensed-600.woff2", "./fonts/barlow-condensed-700.woff2", "./hb.bin"];
const STAMP = "14 Dec 2026 21:23";
// 2026-12-13: the site's cache can keep handing out the last build for some minutes after a new one is published.
// So each file is asked for under an address no cache has seen yet (?v=this build), and the page has to be this
// build's page (it carries the stamp). If it is not, the install fails and is tried again at the next check,
// instead of keeping the old app under the new name.
self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => Promise.all(SHELL.map(u => fetch(u + '?v=' + CACHE, { cache: 'reload' }).then(async r => {
    if (!r.ok) throw new Error('fetch ' + u);
    if (u === './' || u === './index.html') { const t = await r.clone().text(); if (t.indexOf(STAMP) < 0) throw new Error('old page ' + u); }
    return c.put(u, r);
  })))).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k.startsWith('calls-') && k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET' || new URL(req.url).origin !== location.origin) return;
  e.respondWith((async () => {
    const cache = await caches.open(CACHE);
    const hit = await cache.match(req, { ignoreSearch: true });
    if (hit) return hit;
    try {
      const res = await fetch(req);
      if (res && res.ok) cache.put(req, res.clone());
      return res;
    } catch (err) {
      if (req.mode === 'navigate') { const idx = await cache.match('./index.html'); if (idx) return idx; }
      throw err;
    }
  })());
});
