const CACHE_NAME = "bilingual-flashcards-v1";
const PRECACHE_ASSETS = [
  "./flashcards.html",
  "./manifest.json",
  "./cards.json",
  "./pic/pwa-icon-180.png",
  "./pic/pwa-icon-192.png",
  "./pic/pwa-icon-512.png"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(PRECACHE_ASSETS))
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((key) => key !== CACHE_NAME)
          .map((key) => caches.delete(key))
      )
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;

  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  const isDynamicData =
    url.pathname.endsWith("/cards.json") ||
    url.pathname.endsWith("/flashcards.html") ||
    url.pathname.endsWith("/manifest.json");

  if (isDynamicData) {
    // 網路優先，確保有網路時自動取得最新題庫；離線時立即回傳快取
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res && res.ok) {
            const copy = res.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(req, copy));
          }
          return res;
        })
        .catch(() => caches.match(req))
    );
    return;
  }

  // 圖示與 MP3 等靜態資源採快取優先
  event.respondWith(
    caches.match(req).then((cached) => {
      if (cached) return cached;
      return fetch(req).then((res) => {
        if (res && res.ok && res.status === 200) {
          const copy = res.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(req, copy));
        }
        return res;
      });
    })
  );
});
