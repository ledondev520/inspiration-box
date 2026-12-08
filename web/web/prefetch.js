/* Smart Prefetch Engine: Viewport + Adjacent Batch Detail Prefetch, Image Decode Prewarm, O(1) Hover Dedupe. */
(function () {
  const decodedUrls = new Set();
  const MAX_DECODED = 260;
  let feedIO = null;
  let batchSupported = true;

  function mediaUrl(rel) {
    const clean = String(rel || "").trim().replace(/^\/+/, "").replace(/^media\//, "");
    if (!clean) return "";
    return "media/" + clean.split("/").filter(Boolean).map(encodeURIComponent).join("/");
  }

  function isConstrainedNetwork() {
    if (typeof navigator === "undefined") return false;
    if (navigator.onLine === false) return true;
    const c = navigator.connection;
    if (!c) return false;
    return Boolean(c.saveData || c.effectiveType === "2g" || c.effectiveType === "slow-2g");
  }

  function detailUrl(it) {
    const v = it && it.detail_ver ? `?v=${encodeURIComponent(it.detail_ver)}` : "";
    return `api/item/${it.run_number}${v}`;
  }

  function sourcesUrl(it) {
    const v = it && it.detail_ver ? `?v=${encodeURIComponent(it.detail_ver)}` : "";
    return `api/item/${it.run_number}/sources${v}`;
  }

  function mergeDetailIntoItem(it, detail) {
    if (!it || !detail) return it;
    it.markdown = detail.markdown || "";
    it.sources = detail.sources || [];
    if (detail.sources_count !== undefined) it.sources_count = detail.sources_count;
    it.data_table = detail.data_table || null;
    it.slides = detail.slides || null;
    it.audio_clips = detail.audio_clips || [];
    it.shorts = detail.shorts || it.shorts || [];
    it.images = detail.images || [];
    it.flow_media = detail.flow_media || null;
    if (detail.canvas !== undefined) it.canvas = detail.canvas;
    if (detail.flashcards !== undefined) it.flashcards = detail.flashcards;
    if (detail.quiz !== undefined) it.quiz = detail.quiz;
    if (detail.pptx !== undefined) it.pptx = detail.pptx;
    if (detail.pdf !== undefined) it.pdf = detail.pdf;
    if (detail.visual) it.visual = detail.visual;
    if (detail.reusable_workflow !== undefined) it.reusable_workflow = detail.reusable_workflow;
    if (detail.docs_url !== undefined) it.docs_url = detail.docs_url;
    if (detail.notebook !== undefined) it.notebook = detail.notebook;
    if (detail.detail_ver) it.detail_ver = detail.detail_ver;
    if (detail.video_w) it.video_w = detail.video_w;
    if (detail.video_h) it.video_h = detail.video_h;
    it.cost_note = detail.cost_note || "";
    it._detailLoaded = true;
    return it;
  }

  function prefetchDetail(it, apiFn) {
    if (!it || !it.has_detail) return Promise.resolve(it);
    if (it._detailLoaded || it.markdown !== undefined) return Promise.resolve(it);
    if (it._detailPromise) return it._detailPromise;

    const p = (async () => {
      if (window.SBoxCache) {
        const cached = await window.SBoxCache.getDetail(it.run_number, it.detail_ver || "");
        if (cached) return mergeDetailIntoItem(it, cached);
      }
      const res = await apiFn(detailUrl(it));
      if (!res || !res.ok) throw new Error(`HTTP ${res ? res.status : 0}`);
      const detail = await res.json();
      mergeDetailIntoItem(it, detail);
      if (window.SBoxCache) window.SBoxCache.saveDetail(it.run_number, detail, detail.detail_ver || it.detail_ver || "");
      return it;
    })().catch((err) => {
      it._detailPromise = null;
      throw err;
    });
    it._detailPromise = p;
    return p;
  }

  async function prefetchBatch(items, apiFn) {
    if (!Array.isArray(items) || !items.length || !apiFn) return;
    const candidates = [];
    const seen = new Set();
    for (const it of items) {
      if (!it || !it.has_detail || it._detailLoaded || it._detailPromise || it.markdown !== undefined) continue;
      const rn = Number(it.run_number);
      if (!rn || seen.has(rn)) continue;
      seen.add(rn);
      candidates.push(it);
    }
    if (!candidates.length) return;

    // 1. Hydrate any IDB hits first with zero network
    const needNet = [];
    if (window.SBoxCache) {
      await Promise.all(candidates.map(async (it) => {
        const cached = await window.SBoxCache.getDetail(it.run_number, it.detail_ver || "");
        if (cached) mergeDetailIntoItem(it, cached);
        else needNet.push(it);
      }));
    } else {
      needNet.push(...candidates);
    }
    if (!needNet.length || navigator.onLine === false) return;

    // 2. Fetch uncached slice via single /api/items/batch?runs=... call
    const slice = needNet.slice(0, 10);
    if (batchSupported && slice.length > 1) {
      const resolvers = new Map();
      const rejecters = new Map();
      for (const it of slice) {
        if (it._detailPromise) continue;
        it._detailPromise = new Promise((res, rej) => {
          resolvers.set(Number(it.run_number), res);
          rejecters.set(Number(it.run_number), rej);
        });
      }
      const runsParam = slice.map((x) => Number(x.run_number)).join(",");
      try {
        const r = await apiFn(`api/items/batch?runs=${encodeURIComponent(runsParam)}`);
        if (r && r.ok) {
          const j = await r.json();
          const map = (j && j.items && typeof j.items === "object") ? j.items : null;
          if (map) {
            for (const it of slice) {
              const rn = Number(it.run_number);
              const detail = map[String(rn)] || map[rn];
              if (detail) {
                mergeDetailIntoItem(it, detail);
                if (window.SBoxCache) window.SBoxCache.saveDetail(rn, detail, detail.detail_ver || it.detail_ver || "");
                const ok = resolvers.get(rn);
                if (ok) ok(it);
              } else {
                it._detailPromise = null;
                const fail = rejecters.get(rn);
                if (fail) fail(new Error("missing_in_batch"));
              }
            }
            return;
          }
        } else if (r && r.status === 404) {
          batchSupported = false;
        }
      } catch (_) {}
      // Clear pending placeholders before fallback
      for (const it of slice) {
        if (!it._detailLoaded) {
          it._detailPromise = null;
          const fail = rejecters.get(Number(it.run_number));
          if (fail) fail(new Error("batch_fallback"));
        }
      }
    }

    // 3. Fallback: bounded concurrency-2 single item fetches
    let idx = 0;
    const worker = async () => {
      while (idx < slice.length) {
        const cur = slice[idx++];
        if (!cur || cur._detailLoaded || cur._detailPromise) continue;
        try { await prefetchDetail(cur, apiFn); } catch (_) {}
      }
    };
    await Promise.all([worker(), worker()]);
  }

  function decodeImage(url) {
    if (!url || decodedUrls.has(url) || isConstrainedNetwork()) return;
    if (decodedUrls.size >= MAX_DECODED) {
      const first = decodedUrls.values().next().value;
      if (first) decodedUrls.delete(first);
    }
    decodedUrls.add(url);
    try {
      const img = new Image();
      img.decoding = "async";
      img.src = url;
      if (typeof img.decode === "function") img.decode().catch(() => {});
    } catch (_) {}
  }

  function coverPreloadUrl(it) {
    if (!it) return "";
    if (it.cover_thumb) return mediaUrl(it.cover_thumb);
    if (it.cover) return mediaUrl(it.cover);
    if (it.video && it.video.poster) return mediaUrl(it.video.poster);
    return "";
  }

  function observeFeed(gridEl, itemByRun, apiFn) {
    if (feedIO) { feedIO.disconnect(); feedIO = null; }
    if (!gridEl || typeof IntersectionObserver === "undefined") return;
    const queuedRuns = new Set();
    let flushTimer = null;

    const flush = () => {
      flushTimer = null;
      if (!queuedRuns.size || isConstrainedNetwork()) { queuedRuns.clear(); return; }
      const batch = [];
      queuedRuns.forEach((rn) => {
        const it = itemByRun.get(rn);
        if (!it) return;
        const imgUrl = coverPreloadUrl(it);
        if (imgUrl) decodeImage(imgUrl);
        if (it.has_detail && !it._detailLoaded && !it._detailPromise) batch.push(it);
      });
      queuedRuns.clear();
      if (batch.length) prefetchBatch(batch, apiFn).catch(() => {});
    };

    feedIO = new IntersectionObserver((entries) => {
      let added = false;
      for (let i = 0; i < entries.length; i++) {
        const e = entries[i];
        if (!e.isIntersecting) continue;
        const rn = Number(e.target.dataset.run || 0);
        if (rn) {
          queuedRuns.add(rn);
          added = true;
        }
        feedIO.unobserve(e.target);
      }
      if (added && !flushTimer) flushTimer = setTimeout(flush, 120);
    }, { rootMargin: "560px 0px" });

    gridEl.querySelectorAll(".vcard[data-run]").forEach((el) => feedIO.observe(el));
  }

  function observeNewCards(nodes) {
    if (!feedIO || !nodes) return;
    for (let i = 0; i < nodes.length; i++) {
      const el = nodes[i];
      if (el && el.dataset && el.dataset.run) feedIO.observe(el);
    }
  }

  function prefetchAdjacent(prevIt, nextIt, apiFn) {
    if (isConstrainedNetwork()) return;
    const targets = [nextIt, prevIt].filter(Boolean);
    if (!targets.length) return;
    const run = () => {
      for (const it of targets) {
        const cov = it.cover ? mediaUrl(it.cover) : (it.video && it.video.poster ? mediaUrl(it.video.poster) : "");
        if (cov) decodeImage(cov);
      }
      prefetchBatch(targets, apiFn).catch(() => {});
    };
    if (typeof requestIdleCallback === "function") requestIdleCallback(run, { timeout: 900 });
    else setTimeout(run, 180);
  }

  function bindHoverPrefetch(rootEl, itemByRun, onPrefetch) {
    if (!rootEl) return;
    let lastRun = 0;
    const trigger = (ev) => {
      const card = ev.target && ev.target.closest ? ev.target.closest("[data-run]") : null;
      if (!card) { lastRun = 0; return; }
      const rn = Number(card.dataset.run || 0);
      if (!rn || rn === lastRun) return;
      lastRun = rn;
      const it = itemByRun.get(rn);
      if (it && onPrefetch) onPrefetch(it);
    };
    rootEl.addEventListener("pointerover", trigger, { passive: true });
    rootEl.addEventListener("pointerleave", () => { lastRun = 0; }, { passive: true });
    rootEl.addEventListener("touchstart", trigger, { passive: true });
  }

  window.SBoxPrefetch = {
    mediaUrl,
    detailUrl,
    sourcesUrl,
    isConstrainedNetwork,
    mergeDetailIntoItem,
    prefetchDetail,
    prefetchBatch,
    decodeImage,
    observeFeed,
    observeNewCards,
    prefetchAdjacent,
    bindHoverPrefetch,
  };
})();
