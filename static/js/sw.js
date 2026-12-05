// Service Worker for offline support
const cacheName = "dmenu-cache-v1";
const assets = [
    "/", "/menu", "/static/main.js", "/static/styles.css",
    "/manifest.json", "/static/icons/icon-192.png", "/static/icons/icon-512.png"
];

self.addEventListener("install", evt => {
    evt.waitUntil(
        caches.open(cacheName).then(cache => cache.addAll(assets))
    );
});

self.addEventListener("fetch", evt => {
    evt.respondWith(
        caches.match(evt.request).then(res => res || fetch(evt.request))
    );
});