const CACHE_NAME = "bilingual-flashcards-v3";
const PRECACHE_ASSETS = [
  "./flashcards.html",
  "./flashcards_a1.html",
  "./manifest.json",
  "./manifest_a1.json",
  "./cards.json",
  "./cards_a1.json",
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
    url.pathname.endsWith("/cards_a1.json") ||
    url.pathname.endsWith("/flashcards.html") ||
    url.pathname.endsWith("/flashcards_a1.html") ||
    url.pathname.endsWith("/manifest.json") ||
    url.pathname.endsWith("/manifest_a1.json");

  if (isDynamicData) {
    // Network-First：有網路時強制向伺服器抓最新題庫（繞過瀏覽器舊 HTTP 快取），離線時立即回傳快取
    event.respondWith(
      fetch(new Request(req, { cache: "no-store" }))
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
