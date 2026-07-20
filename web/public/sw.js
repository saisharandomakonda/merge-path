/* Mergepath PWA service worker. Dashboard HTML and API data are never cached. */
const CACHE_VERSION = "mergepath-static-2026-07-20-1";
const STATIC_CACHE = `${CACHE_VERSION}-assets`;
const OFFLINE_URL = "/offline.html";
const PRECACHE_URLS = [
  OFFLINE_URL,
  "/manifest.webmanifest",
  "/icons/icon-192.png",
  "/icons/icon-512.png",
  "/icons/maskable-192.png",
  "/icons/maskable-512.png",
  "/icons/apple-touch-icon.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(STATIC_CACHE).then(async (cache) => {
      await Promise.all(
        PRECACHE_URLS.map(async (url) => {
          try {
            const response = await fetch(url, { cache: "reload", credentials: "same-origin" });
            if (response.ok) await cache.put(url, response);
          } catch {
            // A later online launch can populate the runtime static cache.
          }
        }),
      );
    }),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    Promise.all([
      caches.keys().then((keys) =>
        Promise.all(keys.filter((key) => key.startsWith("mergepath-") && key !== STATIC_CACHE).map((key) => caches.delete(key))),
      ),
      self.clients.claim(),
    ]),
  );
});

self.addEventListener("message", (event) => {
  if (event.data?.type === "SKIP_WAITING") self.skipWaiting();
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  // Operational HTML is network-first and is never written to Cache Storage.
  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request).catch(async () =>
        (await caches.match(OFFLINE_URL)) ||
        new Response("Mergepath is offline.", {
          status: 503,
          headers: { "content-type": "text/plain; charset=utf-8" },
        }),
      ),
    );
    return;
  }

  // API, health, manifest, and worker checks always go directly to the network.
  if (
    url.pathname.startsWith("/api/") ||
    url.pathname === "/health" ||
    url.pathname === "/sw.js" ||
    url.pathname === "/manifest.webmanifest"
  ) {
    return;
  }

  const isStaticAsset =
    url.pathname.startsWith("/_next/static/") ||
    url.pathname.startsWith("/icons/") ||
    url.pathname === "/icon.svg" ||
    url.pathname === OFFLINE_URL;

  if (!isStaticAsset) return;

  // Use fresh production chunks whenever we are online.  Next.js fingerprints
  // production assets, but network-first also prevents a page and an older
  // runtime chunk from being mixed during an update. Cache remains an offline
  // fallback only.
  event.respondWith(
    fetch(request, { cache: "no-store" })
      .then(async (response) => {
      if (response.ok && response.type === "basic") {
        const cache = await caches.open(STATIC_CACHE);
        await cache.put(request, response.clone());
      }
      return response;
      })
      .catch(async () => {
        const cached = await caches.match(request);
        if (cached) return cached;
        return new Response("Mergepath static asset unavailable while offline.", {
          status: 503,
          headers: { "content-type": "text/plain; charset=utf-8" },
        });
      }),
  );
});
