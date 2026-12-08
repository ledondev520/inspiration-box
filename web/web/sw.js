/* Inspiration Box PWA Service Worker: true zero-network immutable cache + waitUntil SWR + split cover/media LRU + zero-copy audio Range 206 + subpage shell caching. */
const SHELL_CACHE = "sbox-shell-__SHELL_VER__";
const DATA_CACHE = "sbox-data-v2";
const COVERS_CACHE = "sbox-covers-v1";
const MEDIA_CACHE = "sbox-media-v2";
const PAGES_CACHE = "sbox-pages-v1";
const OFFLINE_CACHE = "sbox-offline-v1";
const MAX_COVER_ITEMS = 240;
const MAX_MEDIA_ITEMS = 220;
const MAX_DATA_ITEMS = 120;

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
const COVER_HINT_RE = /(?:\/thumbs\/|cover|poster|flow-img)/i;
const AUDIO_MEDIA_RE = /\.(?:mp3|m4a)$/i;
const SUBPAGE_RE = /\/(?:ask|gpu-lab|anthology)(?:\.html|\/)?$/i;
const VERSIONED_ASSET_RE = /\.(?:css|js)$/i;

const writeCounters = Object.create(null);

self.addEventListener("install", (ev) => {
  ev.waitUntil(
    caches.open(SHELL_CACHE).then((c) => c.addAll(SHELL_URLS)).catch(() => {}).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (ev) => {
  const obsolete = new Set(["sbox-data-v1", "sbox-media-v1"]);
  ev.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((k) => (k.startsWith("sbox-shell-") && k !== SHELL_CACHE) || obsolete.has(k))
          .map((k) => caches.delete(k))
      )
    ).then(() => self.clients.claim())
  );
});

async function purgePrivate() {
  await Promise.all([
    caches.delete(DATA_CACHE),
    caches.delete(COVERS_CACHE),
    caches.delete(MEDIA_CACHE),
    caches.delete(PAGES_CACHE),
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
  if (!maxEntries) return;
  writeCounters[cacheName] = (writeCounters[cacheName] || 0) + 1;
  if (writeCounters[cacheName] % 10 !== 0) return;
  const cache = await caches.open(cacheName);
  const keys = await cache.keys();
  if (keys.length > maxEntries) {
    await Promise.all(keys.slice(0, keys.length - maxEntries).map((k) => cache.delete(k)));
  }
}

function parseByteRange(rangeHeader, total) {
  const m = String(rangeHeader || "").trim().match(/^bytes=(\d*)-(\d*)$/i);
  if (!m || total <= 0) return null;
  let start;
  let end;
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

  // Zero-copy Blob slicing avoids reading 20-30MB audio into RAM on every Range chunk
  const blob = await hit.blob();
  const total = blob.size;
  const parsed = parseByteRange(rangeHdr, total);
  if (!parsed) {
    return new Response(null, {
      status: 416,
      statusText: "Range Not Satisfiable",
      headers: { "Content-Range": `bytes */${total}`, "Accept-Ranges": "bytes" },
    });
  }
  const chunk = blob.slice(parsed.start, parsed.end + 1, ctype);
  return new Response(chunk, {
    status: 206,
    statusText: "Partial Content",
    headers: {
      "Content-Type": ctype,
      "Content-Range": `bytes ${parsed.start}-${parsed.end}/${total}`,
      "Accept-Ranges": "bytes",
      "Content-Length": String(chunk.size),
      "Cache-Control": "private, no-store",
    },
  });
}

async function matchWithOffline(req, cacheName) {
  const cache = await caches.open(cacheName);
  const hit = await cache.match(req);
  if (hit) return { cache, cached: hit };
  if (cacheName === DATA_CACHE || cacheName === COVERS_CACHE || cacheName === MEDIA_CACHE) {
    const offCache = await caches.open(OFFLINE_CACHE);
    const offHit = await offCache.match(req);
    if (offHit) return { cache, cached: offHit };
  }
  return { cache, cached: null };
}

function isCacheableResponse(res) {
  if (!res || !res.ok || res.status !== 200) return false;
  const cc = (res.headers.get("Cache-Control") || "").toLowerCase();
  return !cc.includes("no-store");
}

async function cacheFirstImmutable(ev, req, cacheName, opts) {
  const { cache, cached } = await matchWithOffline(req, cacheName);
  if (cached) return cached;
  try {
    const res = await fetch(req);
    if (res && res.status === 401) {
      ev.waitUntil(purgePrivate());
      return res;
    }
    if (isCacheableResponse(res)) {
      const putP = cache.put(req, res.clone()).then(() => trimCache(cacheName, opts && opts.maxEntries)).catch(() => {});
      ev.waitUntil(putP);
    }
    return res;
  } catch (_) {
    return Response.error();
  }
}

async function staleWhileRevalidate(ev, req, cacheName, opts) {
  const key = (opts && opts.cacheKey) ? opts.cacheKey : req;
  const { cache, cached } = await matchWithOffline(key, cacheName);
  const netP = fetch(req)
    .then(async (res) => {
      if (res && (res.status === 401 || (opts && opts.purgeOn403 && res.status === 403))) {
        await purgePrivate();
        return res;
      }
      if (isCacheableResponse(res)) {
        await cache.put(key, res.clone()).catch(() => {});
        await trimCache(cacheName, opts && opts.maxEntries).catch(() => {});
      }
      return res;
    })
    .catch(() => cached || Response.error());

  if (cached) {
    ev.waitUntil(netP.catch(() => {}));
    return cached;
  }
  return netP;
}

async function networkFirstOffline(ev, req, cacheName, opts) {
  const cache = await caches.open(cacheName);
  try {
    const res = await fetch(req);
    if (res && res.status === 401) {
      ev.waitUntil(purgePrivate());
      return res;
    }
    if (isCacheableResponse(res)) {
      const putP = cache.put(req, res.clone()).then(() => trimCache(cacheName, opts && opts.maxEntries)).catch(() => {});
      ev.waitUntil(putP);
    }
    return res;
  } catch (_) {
    const hit = await cache.match(req);
    if (hit) return hit;
    const off = await caches.open(OFFLINE_CACHE);
    const offHit = await off.match(req);
    return offHit || Response.error();
  }
}

self.addEventListener("fetch", (ev) => {
  const req = ev.request;
  if (req.method !== "GET" || req.headers.has("X-SBox-Offline-Fetch")) return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  const p = url.pathname;

  // 0. Per-episode offline cached audio with zero-copy Range 206
  if (p.includes("/media/") && AUDIO_MEDIA_RE.test(p) && !p.includes("/rss/")) {
    ev.respondWith(serveOfflineAudio(req));
    return;
  }

  // Never intercept other Range streams, RSS, share landing pages, sw.js, or write/dynamic-only APIs
  if (req.headers.has("Range") || p.includes("/rss/") || p.includes("/s/") || p.endsWith("/sw.js")) return;
  if (
    p.includes("/api/login") || p.includes("/api/logout") || p.includes("/api/feedback") ||
    p.includes("/api/deep-jobs") || p.includes("/api/rss-link") || p.includes("/api/share-link") ||
    p.includes("/api/search") || p.includes("/api/health") || p.includes("/api/me") ||
    p.includes("/api/shortcut") || p.includes("/api/items/batch") || p.includes("/api/spark/collide") ||
    p.includes("/api/spark/inbox") || p.includes("/api/spark/clip") || p.includes("/api/starmap") ||
    p.endsWith("/starmap.html")
  ) return;

  // 1. App Shell navigation (/box/ or /box/index.html): instant cache-first + waitUntil background update
  if (req.mode === "navigate" && (p === "/box/" || p === "/box/index.html" || p === "/" || p === "/index.html")) {
    const shellKey = new Request(new URL("./", self.location.href).toString());
    ev.respondWith(staleWhileRevalidate(ev, req, SHELL_CACHE, { cacheKey: shellKey }));
    return;
  }

  // 2. Authenticated subpage shells (ask.html / gpu-lab.html / anthology.html): SWR, never caches auth-gate no-store HTML
  if (req.mode === "navigate" && SUBPAGE_RE.test(p)) {
    ev.respondWith(staleWhileRevalidate(ev, req, PAGES_CACHE, { purgeOn403: true }));
    return;
  }

  // 3. Versioned immutable CSS/JS bundles and subpage assets (?v=...): TRUE cache-first (zero network on hit)
  if (VERSIONED_ASSET_RE.test(p) && url.searchParams.has("v")) {
    ev.respondWith(cacheFirstImmutable(ev, req, SHELL_CACHE));
    return;
  }
  if (p.endsWith("/manifest.webmanifest") || p.endsWith("/icon.svg") || /\/icon-\d+\.png$/.test(p) || p.endsWith("/podcast-cover.webp")) {
    ev.respondWith(staleWhileRevalidate(ev, req, SHELL_CACHE));
    return;
  }

  // 4. Episode detail JSON (/api/item/N and /sources): immutable when versioned (?v=detail_ver), SWR otherwise
  if (/\/api\/item\/\d+(?:\/sources)?$/.test(p)) {
    if (url.searchParams.has("v")) {
      ev.respondWith(cacheFirstImmutable(ev, req, DATA_CACHE, { maxEntries: MAX_DATA_ITEMS }));
    } else {
      ev.respondWith(staleWhileRevalidate(ev, req, DATA_CACHE, { maxEntries: MAX_DATA_ITEMS }));
    }
    return;
  }

  // 5. Read-only data APIs: network-first with offline cache fallback (IDB handles 0ms instant UI paint)
  if (
    (p.endsWith("/api/box") && !url.searchParams.has("since_ver") && url.searchParams.get("full") !== "1") ||
    p.endsWith("/api/anthology") || p.endsWith("/api/gpu-lab") ||
    p.endsWith("/api/ask-vault/meta") || p.endsWith("/api/radar/aihot") ||
    p.endsWith("/api/spark/daily") || p.endsWith("/api/spark/capsules")
  ) {
    ev.respondWith(networkFirstOffline(ev, req, DATA_CACHE, { maxEntries: MAX_DATA_ITEMS }));
    return;
  }

  // 6. Media: split COVERS_CACHE vs MEDIA_CACHE, TRUE cache-first (zero network on hit)
  if (p.includes("/media/") && CACHEABLE_MEDIA_RE.test(p)) {
    const isCover = COVER_HINT_RE.test(p);
    ev.respondWith(
      cacheFirstImmutable(ev, req, isCover ? COVERS_CACHE : MEDIA_CACHE, {
        maxEntries: isCover ? MAX_COVER_ITEMS : MAX_MEDIA_ITEMS,
      })
    );
  }
});
