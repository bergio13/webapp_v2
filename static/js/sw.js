/** Kineto service worker. Cache the offline page and public assets. */

const CACHE_NAME_STATIC = "kineto-static-v1.0.5";
const CACHE_NAME_IMAGES = "kineto-images-v1.0.1";
const OFFLINE_URL = new URL("/offline", self.location.origin).href;

const PRECACHE_ASSETS = [
  "/manifest.json",
  "/static/css/style.css?v=5.19",
  "/static/css/partials/_tokens.css?v=5.8",
  "/static/css/partials/_base.css?v=5.15",
  "/static/css/partials/_nav.css?v=5.14",
  "/static/css/partials/_components.css?v=5.17",
  "/static/css/partials/_pages.css?v=5.9",
  "/static/css/partials/_analytics.css?v=5.15",
  "/static/css/partials/_themes.css",
  "/static/icons/icon-192x192.png",
  "/static/icons/icon-512x512.png",
  "/static/icons/apple-touch-icon.png",
  "/static/icons/favicon-32x32.png",
  "/static/icons/favicon-16x16.png",
  "/static/js/movie_drawer.js?v=10",
  "/static/js/site_menu.js?v=1",
  "/static/js/whats_new.js?v=2",
  "/static/js/theme.js?v=6",
  "/static/icona1.png?v=2"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME_STATIC).then((cache) =>
      cache.addAll([
        ...PRECACHE_ASSETS,
        new Request(OFFLINE_URL, { credentials: "omit" })
      ])
    ).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  const activeCaches = new Set([CACHE_NAME_STATIC, CACHE_NAME_IMAGES]);
  event.waitUntil(
    caches.keys().then((names) =>
      Promise.all(names.filter((name) =>
        /^kineto-(static|runtime|images)-/.test(name) && !activeCaches.has(name)
      ).map((name) => caches.delete(name)))
    ).then(() => self.clients.claim())
  );
});

async function fetchPublicAsset(request, cacheName) {
  const cache = await caches.open(cacheName);
  try {
    const response = await fetch(request);
    const cacheControl = response.headers.get("Cache-Control") || "";
    if (response.ok && !response.redirected && !/private|no-store/i.test(cacheControl)) {
      await cache.put(request, response.clone()).catch(() => {});
    }
    return response;
  } catch {
    return (await cache.match(request)) || Response.error();
  }
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  const url = new URL(request.url);

  if (request.method !== "GET") return;

  if (request.mode === "navigate") {
    event.respondWith(fetch(request).catch(async () =>
      (await (await caches.open(CACHE_NAME_STATIC)).match(OFFLINE_URL)) ||
      new Response("Offline - Signal Lost", {
        status: 503,
        headers: { "Content-Type": "text/plain" }
      })
    ));
  } else if (url.origin === self.location.origin && url.pathname.startsWith("/static/")) {
    event.respondWith(fetchPublicAsset(request, CACHE_NAME_STATIC));
  } else if (url.origin === "https://image.tmdb.org" && request.destination === "image") {
    event.respondWith(fetchPublicAsset(request, CACHE_NAME_IMAGES));
  }
});
