/* Zero-dependency IndexedDB + Sync Boot Snapshot cache store for Inspiration Box (0ms instant paint, zero truncation). */
(function () {
  const DB_NAME = "sbox-idb-v1";
  const STORE = "kv";
  const BOOT_KEY = "sbox_boot_v2";
  const LEGACY_KEY = "sbox_cache_v1";
  const BOOT_MAX_ITEMS = 6;
  const MAX_DETAILS = 64;

  const mem = new Map();
  const timers = new Map();
  let dbPromise = null;

  function openDb() {
    if (dbPromise) return dbPromise;
    if (typeof indexedDB === "undefined") {
      dbPromise = Promise.resolve(null);
      return dbPromise;
    }
    dbPromise = new Promise((resolve) => {
      try {
        const req = indexedDB.open(DB_NAME, 1);
        req.onupgradeneeded = () => {
          const db = req.result;
          if (!db.objectStoreNames.contains(STORE)) db.createObjectStore(STORE);
        };
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => resolve(null);
      } catch (_) {
        resolve(null);
      }
    });
    return dbPromise;
  }

  async function idbGet(key) {
    if (mem.has(key)) return mem.get(key);
    const db = await openDb();
    if (!db) return null;
    return new Promise((resolve) => {
      try {
        const tx = db.transaction(STORE, "readonly");
        const req = tx.objectStore(STORE).get(key);
        req.onsuccess = () => {
          const val = req.result === undefined ? null : req.result;
          if (val !== null) mem.set(key, val);
          resolve(val);
        };
        req.onerror = () => resolve(null);
      } catch (_) {
        resolve(null);
      }
    });
  }

  async function idbSet(key, val) {
    mem.set(key, val);
    const db = await openDb();
    if (!db) return false;
    return new Promise((resolve) => {
      try {
        const tx = db.transaction(STORE, "readwrite");
        tx.objectStore(STORE).put(val, key);
        tx.oncomplete = () => resolve(true);
        tx.onerror = () => resolve(false);
      } catch (_) {
        resolve(false);
      }
    });
  }

  async function idbDel(key) {
    mem.delete(key);
    const db = await openDb();
    if (!db) return;
    return new Promise((resolve) => {
      try {
        const tx = db.transaction(STORE, "readwrite");
        tx.objectStore(STORE).delete(key);
        tx.oncomplete = () => resolve();
        tx.onerror = () => resolve();
      } catch (_) {
        resolve();
      }
    });
  }

  async function idbClear() {
    mem.clear();
    const db = await openDb();
    if (!db) return;
    return new Promise((resolve) => {
      try {
        const tx = db.transaction(STORE, "readwrite");
        tx.objectStore(STORE).clear();
        tx.oncomplete = () => resolve();
        tx.onerror = () => resolve();
      } catch (_) {
        resolve();
      }
    });
  }

  function scheduleWrite(tag, fn, delayMs) {
    const prev = timers.get(tag);
    if (prev) clearTimeout(prev);
    const run = () => {
      timers.delete(tag);
      try { fn(); } catch (_) {}
    };
    const ms = Number(delayMs) || 0;
    if (ms <= 0 && typeof requestIdleCallback === "function") {
      const id = setTimeout(() => {
        timers.delete(tag);
        requestIdleCallback(() => { try { fn(); } catch (_) {} }, { timeout: 600 });
      }, 0);
      timers.set(tag, id);
      return;
    }
    timers.set(tag, setTimeout(run, ms));
  }

  function stripItemForCache(it) {
    if (!it || typeof it !== "object") return it;
    const {
      markdown, sources, data_table, cost_note, slides, audio_clips, shorts,
      images, flow_media, canvas, flashcards, quiz, pptx, pdf,
      _detailLoaded, _detailPromise, _sourcesFullLoaded, _sourcesPromise,
      _searchHay, _searchTight, _guestMy, _guestCounts, ...rest
    } = it;
    return rest;
  }

  function buildCounts(items) {
    let pending = 0;
    let starred = 0;
    for (let i = 0; i < items.length; i++) {
      const r = (items[i].feedback && items[i].feedback.rating) || "";
      if (!r) pending++;
      else if (r === "spark" || r === "deep") starred++;
    }
    return { total: items.length, pending, starred };
  }

  function readBootSync() {
    try {
      const raw = localStorage.getItem(BOOT_KEY) || localStorage.getItem(LEGACY_KEY);
      if (!raw) return null;
      const d = JSON.parse(raw);
      return d && Array.isArray(d.items) && d.items.length ? d : null;
    } catch (_) {
      return null;
    }
  }

  function saveBox(data) {
    if (!data || !Array.isArray(data.items)) return;
    const sorted = data.items.slice().sort((a, b) => Number(b.run_number || 0) - Number(a.run_number || 0));
    const slimItems = sorted.map(stripItemForCache);
    const counts = buildCounts(slimItems);
    const fullRecord = {
      role: data.role || "owner",
      share_enabled: Boolean(data.share_enabled),
      rss_enabled: Boolean(data.rss_enabled),
      version: data.version || "",
      manifest_ver: data.manifest_ver || "",
      deep_jobs: data.deep_jobs || {},
      meta: data.meta || {},
      daily_preview: data.daily_preview || null,
      items: slimItems,
      total_count: counts.total,
      pending_count: counts.pending,
      starred_count: counts.starred,
      saved_at: Date.now(),
    };
    mem.set("box", fullRecord);
    scheduleWrite("box_idb", async () => {
      const idbOk = await idbSet("box", fullRecord);
      const visibleTop = [];
      for (let i = 0; i < slimItems.length && visibleTop.length < BOOT_MAX_ITEMS; i++) {
        const r = (slimItems[i].feedback && slimItems[i].feedback.rating) || "";
        if (r !== "dismiss") visibleTop.push(slimItems[i]);
      }
      const bootSnap = {
        role: fullRecord.role,
        share_enabled: fullRecord.share_enabled,
        rss_enabled: fullRecord.rss_enabled,
        version: fullRecord.version,
        manifest_ver: fullRecord.manifest_ver,
        idb_ok: Boolean(idbOk),
        meta: fullRecord.meta,
        daily_preview: fullRecord.daily_preview,
        items: visibleTop.length ? visibleTop : slimItems.slice(0, BOOT_MAX_ITEMS),
        _bootOnly: slimItems.length > BOOT_MAX_ITEMS,
        total_count: counts.total,
        pending_count: counts.pending,
        starred_count: counts.starred,
      };
      try {
        localStorage.setItem(BOOT_KEY, JSON.stringify(bootSnap));
        localStorage.removeItem(LEGACY_KEY);
      } catch (_) {}
    }, 120);
  }

  async function getBox() {
    const d = await idbGet("box");
    return d && Array.isArray(d.items) && d.items.length ? d : null;
  }

  async function getDetail(runNum, expectedVer) {
    const rec = await idbGet(`detail:${Number(runNum)}`);
    if (!rec || !rec.data) return null;
    if (expectedVer && rec.ver && rec.ver !== expectedVer) return null;
    return rec.data;
  }

  async function saveDetail(runNum, detail, ver) {
    const rn = Number(runNum);
    if (!rn || !detail) return;
    const key = `detail:${rn}`;
    const rec = { ver: String(ver || detail.detail_ver || ""), data: detail, ts: Date.now() };
    mem.set(key, rec);
    await idbSet(key, rec);
    scheduleWrite("detail_lru", async () => {
      const lru = (await idbGet("detail_lru")) || [];
      const next = [rn, ...lru.filter((x) => x !== rn)];
      if (next.length > MAX_DETAILS) {
        const drop = next.splice(MAX_DETAILS);
        for (const oldRn of drop) await idbDel(`detail:${oldRn}`);
      }
      await idbSet("detail_lru", next);
    }, 600);
  }

  function getSub(name) {
    return idbGet(`sub:${name}`);
  }

  function saveSub(name, val) {
    if (val === undefined) return Promise.resolve(false);
    mem.set(`sub:${name}`, val);
    return idbSet(`sub:${name}`, val);
  }

  function clearPrivate() {
    timers.forEach((t) => clearTimeout(t));
    timers.clear();
    try {
      localStorage.removeItem(BOOT_KEY);
      localStorage.removeItem(LEGACY_KEY);
      localStorage.removeItem("sbox_anth_v1");
      localStorage.removeItem("sbox_gpulab_v1");
      localStorage.removeItem("sbox_ask_meta_v1");
    } catch (_) {}
    idbClear().catch(() => {});
    try {
      if (navigator.serviceWorker && navigator.serviceWorker.controller) {
        navigator.serviceWorker.controller.postMessage({ type: "CLEAR_PRIVATE_CACHE" });
      }
    } catch (_) {}
  }

  window.SBoxCache = {
    get: idbGet,
    set: idbSet,
    del: idbDel,
    readBootSync,
    getBox,
    saveBox,
    getDetail,
    saveDetail,
    getSub,
    saveSub,
    scheduleWrite,
    clearPrivate,
  };
})();
