const CACHE_NAME = "bilingual-flashcards-v10";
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

  // 所有網頁與腳本（.html / .js / .css / .json / 根路徑）一律 Network-First（繞過舊快取），
  // 確保 Firefox 與 iPhone Safari 每次有網路都拿到最新版，離線時再退回快取
  const isFreshAsset =
    url.pathname.endsWith("/") ||
    /\.(html|js|css|json|xml)$/i.test(url.pathname);

  if (isFreshAsset) {
    const cleanKey = new Request(url.origin + url.pathname);
    event.respondWith(
      fetch(req.url, { cache: "no-store", credentials: "same-origin" })
        .then((res) => {
          if (res && res.ok) {
            const copy = res.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(cleanKey, copy));
          }
          return res;
        })
        .catch(() => caches.match(req).then((m) => m || caches.match(cleanKey)))
    );
    return;
  }

  // 圖示與 MP3 等大型靜態資源採快取優先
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
