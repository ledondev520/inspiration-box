/* Inspiration Box PWA Service Worker: instant cache-first app shell + bounded media/detail cache + per-episode offline audio Range 206 support. */
const SHELL_CACHE = "sbox-shell-__SHELL_VER__";
const DATA_CACHE = "sbox-data-v1";
const MEDIA_CACHE = "sbox-media-v1";
const OFFLINE_CACHE = "sbox-offline-v1";
const MAX_MEDIA_ITEMS = 180;

const SHELL_URLS = [
  "./",
  "bundle.css?v=__CSS_VER__",
  "bundle-extra.css?v=__CSS_EXTRA_VER__",
  "bundle.js?v=__JS_VER__",
  "bundle-extra.js?v=__JS_EXTRA_VER__",
  "manifest.webmanifest",
  "icon-192.png",
  "icon.svg",
];

const CACHEABLE_MEDIA_RE = /\.(?:webp|jpg|jpeg|png|svg|canvas|json)$/i;
const AUDIO_MEDIA_RE = /\.(?:mp3|m4a)$/i;

self.addEventListener("install", (ev) => {
  ev.waitUntil(
    caches.open(SHELL_CACHE).then((c) => c.addAll(SHELL_URLS)).catch(() => {}).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (ev) => {
  ev.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k.startsWith("sbox-shell-") && k !== SHELL_CACHE).map((k) => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

async function purgePrivate() {
  await Promise.all([
    caches.delete(DATA_CACHE),
    caches.delete(MEDIA_CACHE),
    caches.delete(OFFLINE_CACHE),
    caches.delete("sbox-starmap-v1"),
  ]);
}

self.addEventListener("message", (ev) => {
  if (ev.data && ev.data.type === "CLEAR_PRIVATE_CACHE") {
    ev.waitUntil(purgePrivate());
  }
});

async function trimCache(cacheName, maxEntries) {
  const cache = await caches.open(cacheName);
  const keys = await cache.keys();
  if (keys.length > maxEntries) {
    await Promise.all(keys.slice(0, keys.length - maxEntries).map((k) => cache.delete(k)));
  }
}

function parseByteRange(rangeHeader, total) {
  const m = String(rangeHeader || "").trim().match(/^bytes=(\d*)-(\d*)$/i);
  if (!m || total <= 0) return null;
  let start, end;
  if (m[1] === "" && m[2] === "") return null;
  if (m[1] === "") {
    const suffix = parseInt(m[2], 10);
    if (!Number.isFinite(suffix) || suffix <= 0) return null;
    start = Math.max(0, total - suffix);
    end = total - 1;
  } else {
    start = parseInt(m[1], 10);
    end = m[2] === "" ? total - 1 : Math.min(total - 1, parseInt(m[2], 10));
  }
  if (!Number.isFinite(start) || !Number.isFinite(end) || start < 0 || start > end || start >= total) {
    return null;
  }
  return { start, end };
}

async function serveOfflineAudio(req) {
  const cache = await caches.open(OFFLINE_CACHE);
  const key = new Request(req.url, { method: "GET" });
  const hit = await cache.match(key);
  if (!hit) return fetch(req);

  const rangeHdr = req.headers.get("Range");
  const ctype = hit.headers.get("Content-Type") || (/\.m4a$/i.test(req.url) ? "audio/mp4" : "audio/mpeg");
  if (!rangeHdr) {
    const headers = new Headers(hit.headers);
    if (!headers.has("Accept-Ranges")) headers.set("Accept-Ranges", "bytes");
    if (!headers.has("Content-Type")) headers.set("Content-Type", ctype);
    return new Response(hit.body, { status: 200, statusText: "OK", headers });
  }

  const buf = await hit.arrayBuffer();
  const total = buf.byteLength;
  const parsed = parseByteRange(rangeHdr, total);
  if (!parsed) {
    return new Response(null, {
      status: 416,
      statusText: "Range Not Satisfiable",
      headers: { "Content-Range": `bytes */${total}`, "Accept-Ranges": "bytes" },
    });
  }
  const chunk = buf.slice(parsed.start, parsed.end + 1);
  return new Response(chunk, {
    status: 206,
    statusText: "Partial Content",
    headers: {
      "Content-Type": ctype,
      "Content-Range": `bytes ${parsed.start}-${parsed.end}/${total}`,
      "Accept-Ranges": "bytes",
      "Content-Length": String(chunk.byteLength),
      "Cache-Control": "private, no-store",
    },
  });
}

async function matchWithOffline(req, cacheName) {
  const cache = await caches.open(cacheName);
  const hit = await cache.match(req);
  if (hit) return { cache, cached: hit };
  if (cacheName === DATA_CACHE || cacheName === MEDIA_CACHE) {
    const offCache = await caches.open(OFFLINE_CACHE);
    const offHit = await offCache.match(req);
    if (offHit) return { cache, cached: offHit };
  }
  return { cache, cached: null };
}

async function cacheFirstRefresh(req, cacheName, opts) {
  const { cache, cached } = await matchWithOffline(req, cacheName);
  const fetchPromise = fetch(req)
    .then(async (res) => {
      if (res && res.status === 401) {
        await purgePrivate();
        return res;
      }
      if (res && res.ok && res.status === 200) {
        cache.put(req, res.clone()).catch(() => {});
        if (opts && opts.maxEntries) trimCache(cacheName, opts.maxEntries).catch(() => {});
      }
      return res;
    })
    .catch(() => cached || Response.error());

  if (cached) {
    if (opts && opts.refresh) fetchPromise.catch(() => {});
    return cached;
  }
  return fetchPromise;
}

self.addEventListener("fetch", (ev) => {
  const req = ev.request;
  if (req.method !== "GET" || req.headers.has("X-SBox-Offline-Fetch")) return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  const p = url.pathname;

  // 0. Per-episode offline cached audio (supports iOS Safari Range 206); uncached passes straight to network
  if (p.includes("/media/") && AUDIO_MEDIA_RE.test(p) && !p.includes("/rss/")) {
    ev.respondWith(serveOfflineAudio(req));
    return;
  }

  // Never intercept other Range media streams, RSS, auth endpoints, or write/search APIs
  if (req.headers.has("Range") || p.includes("/rss/") || p.includes("/s/") || p.endsWith("/sw.js")) return;
  if (p.includes("/api/login") || p.includes("/api/logout") || p.includes("/api/feedback") ||
      p.includes("/api/deep-jobs") || p.includes("/api/rss-link") || p.includes("/api/share-link") ||
      p.includes("/api/search") || p.includes("/api/health") || p.includes("/api/me") ||
      p.includes("/api/ask-vault") || p.includes("/api/gpu-lab") || p.includes("/api/starmap") ||
      p.includes("/api/spark") || p.includes("/api/shortcut") || p.includes("/api/anthology") ||
      p.endsWith("/ask.html") || p.endsWith("/gpu-lab.html") || p.endsWith("/starmap.html") || p.endsWith("/anthology.html")) return;

  // 1. App Shell navigation (/box/ or /box/index.html): instant cache-first + silent background update
  if (req.mode === "navigate" && (p === "/box/" || p === "/box/index.html" || p === "/" || p === "/index.html")) {
    ev.respondWith(
      caches.open(SHELL_CACHE).then(async (cache) => {
        const key = new Request(new URL("./", self.location.href).toString());
        const hit = await cache.match(key);
        const net = fetch(req).then((res) => {
          if (res && res.ok) cache.put(key, res.clone()).catch(() => {});
          return res;
        }).catch(() => hit);
        return hit || net;
      })
    );
    return;
  }

  // 2. Versioned immutable CSS/JS bundles & static icons: cache-first
  if ((p.endsWith("/bundle.css") || p.endsWith("/bundle.js") || p.endsWith("/bundle-extra.css") || p.endsWith("/bundle-extra.js")) && url.searchParams.has("v")) {
    ev.respondWith(cacheFirstRefresh(req, SHELL_CACHE, { refresh: false }));
    return;
  }
  if (p.endsWith("/manifest.webmanifest") || p.endsWith("/icon.svg") || /\/icon-\d+\.png$/.test(p)) {
    ev.respondWith(cacheFirstRefresh(req, SHELL_CACHE, { refresh: true }));
    return;
  }

  // 3. Episode detail JSON (/api/item/N and /sources): instant cache-first + background revalidate
  if (/\/api\/item\/\d+(?:\/sources)?$/.test(p)) {
    ev.respondWith(cacheFirstRefresh(req, DATA_CACHE, { refresh: true, maxEntries: 80 }));
    return;
  }

  // 4. Lightweight media (WebP posters, slides, infographics, mindmaps, quizzes, flashcards): cache-first LRU
  if (p.includes("/media/") && CACHEABLE_MEDIA_RE.test(p)) {
    ev.respondWith(cacheFirstRefresh(req, MEDIA_CACHE, { refresh: false, maxEntries: MAX_MEDIA_ITEMS }));
    return;
  }
});
