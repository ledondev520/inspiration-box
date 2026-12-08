/* Per-episode Parallel Offline Cache, Async Video Resume, Zero-Reflow Edge Swipe Paging, Lazy Detail Hydrator & Detail Dock. */
(function () {
  const OFFLINE_CACHE = "sbox-offline-v1";
  const OFFLINE_META_KEY = "sbox_offline_runs_v1";
  const VIDEO_POS_KEY = "sbox_video_pos_v1";
  const LAST_RUN_KEY = "sbox_last_run_v1";
  const ICO = {
    download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/>',
    done: '<circle cx="12" cy="12" r="9"/><polyline points="8.5 12.2 11 14.7 15.8 9.6"/>',
    spin: '<path d="M21 12a9 9 0 1 1-2.64-6.36"/>',
  };
  const svg = (name, size, sw) => `<svg viewBox="0 0 24 24" width="${size || 17}" height="${size || 17}" fill="none" stroke="currentColor" stroke-width="${sw || 1.75}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICO[name] || ""}</svg>`;
  const readJson = (k, fb) => { try { return JSON.parse(localStorage.getItem(k) || "null") || fb; } catch (_) { return fb; } };
  const writeJson = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch (_) {} };
  const toAbsUrl = (rel) => new URL(rel, location.href).toString();
  const mediaRel = (f) => (window.SBoxHelpers && window.SBoxHelpers.mediaUrl) ? window.SBoxHelpers.mediaUrl(f) : `media/${encodeURIComponent(f)}`;

  let videoPosCache = null;
  function getVideoPosMap() {
    if (!videoPosCache) videoPosCache = readJson(VIDEO_POS_KEY, {});
    return videoPosCache;
  }

  /* 1. Recent Reading & Async Debounced Video Resume */
  function recordLastRun(runNum) {
    const n = Number(runNum) || 0;
    if (n <= 0) return;
    const write = () => { try { localStorage.setItem(LAST_RUN_KEY, String(n)); } catch (_) {} };
    if (window.SBoxCache) window.SBoxCache.scheduleWrite("last_run", write, 200);
    else write();
  }
  function getLastRun() { try { return Number(localStorage.getItem(LAST_RUN_KEY) || "0") || 0; } catch (_) { return 0; } }
  function saveVideoPos(runNum, sec) {
    const map = getVideoPosMap();
    const k = `r${runNum}`;
    if (!sec || sec <= 3) delete map[k];
    else map[k] = Math.floor(sec);
    const persist = () => writeJson(VIDEO_POS_KEY, map);
    if (window.SBoxCache) window.SBoxCache.scheduleWrite("video_pos", persist, 600);
    else persist();
  }
  function bindDetailVideo(videoEl, runNum) {
    if (!videoEl || !runNum) return;
    const k = `r${runNum}`;
    let restored = false;
    let lastTs = 0;
    videoEl.addEventListener("loadedmetadata", () => {
      if (restored) return;
      restored = true;
      const saved = Number(getVideoPosMap()[k]) || 0;
      if (saved > 5 && Number.isFinite(videoEl.duration) && saved < videoEl.duration - 10) {
        try { videoEl.currentTime = saved; } catch (_) {}
      }
    });
    videoEl.addEventListener("timeupdate", () => {
      const now = Date.now();
      if (now - lastTs >= 4000) { lastTs = now; saveVideoPos(runNum, videoEl.currentTime || 0); }
    });
    videoEl.addEventListener("pause", () => saveVideoPos(runNum, videoEl.currentTime || 0));
    videoEl.addEventListener("ended", () => saveVideoPos(runNum, 0));
  }

  /* 2. Per-Episode Parallel Offline Cache (reuses SW caches first) */
  function collectEpisodeUrls(it) {
    const urls = [];
    const add = (rel) => { if (!rel) return; const u = toAbsUrl(rel); if (!urls.includes(u)) urls.push(u); };
    add((window.SBoxPrefetch && window.SBoxPrefetch.detailUrl) ? window.SBoxPrefetch.detailUrl(it) : `api/item/${it.run_number}`);
    if (it.detail_ver) add(`api/item/${it.run_number}`);
    if (it.canvas && it.canvas.file) add(mediaRel(it.canvas.file));
    if (it.flashcards && it.flashcards.file) add(mediaRel(it.flashcards.file));
    if (it.quiz && it.quiz.file) add(mediaRel(it.quiz.file));
    if (it.cover_thumb) add(mediaRel(it.cover_thumb));
    if (it.cover) add(mediaRel(it.cover));
    if (it.video && it.video.poster) add(mediaRel(it.video.poster));
    if (it.audio && it.audio.file) add(mediaRel(it.audio.file));
    return urls;
  }
  const getOfflineMap = () => readJson(OFFLINE_META_KEY, {});
  const isRunOffline = (runNum) => Boolean(getOfflineMap()[String(runNum)]);

  async function verifyRunOffline(runNum) {
    const entry = getOfflineMap()[String(runNum)];
    if (!entry || !("caches" in window)) return false;
    try {
      const cache = await caches.open(OFFLINE_CACHE);
      const hit = await cache.match(new Request((entry.urls && entry.urls[0]) || toAbsUrl(`api/item/${runNum}`), { method: "GET" }));
      if (!hit) { const map = getOfflineMap(); delete map[String(runNum)]; writeJson(OFFLINE_META_KEY, map); return false; }
      return true;
    } catch (_) { return false; }
  }
  function clearOfflineMeta() {
    try { localStorage.removeItem(OFFLINE_META_KEY); } catch (_) {}
    if ("caches" in window) caches.delete(OFFLINE_CACHE).catch(() => {});
  }
  function syncOfflineBtn(btn, saved, loading) {
    if (!btn) return;
    btn.classList.toggle("saved", Boolean(saved));
    btn.classList.toggle("loading", Boolean(loading));
    btn.disabled = Boolean(loading);
    const lbl = loading ? "正在离线保存" : saved ? "已离线保存，点击移除" : "离线保存本期（播客与正文）";
    btn.innerHTML = loading ? svg("spin", 17, 1.9) : saved ? svg("done", 18, 2.25) : svg("download", 17, 1.75);
    btn.title = lbl;
    btn.setAttribute("aria-label", lbl);
  }
  async function fetchForOffline(u) {
    const isAudio = /\.(?:mp3|m4a)(?:$|\?)/i.test(u);
    try {
      const req = new Request(u, { method: "GET" });
      const existing = await caches.match(req);
      if (existing && existing.ok && existing.status === 200) {
        const blob = await existing.blob();
        if (blob && blob.size > 0) {
          const hdrs = new Headers({ "Content-Length": String(blob.size) });
          const ct = existing.headers.get("Content-Type") || blob.type;
          if (ct) hdrs.set("Content-Type", ct);
          if (isAudio) hdrs.set("Accept-Ranges", "bytes");
          return { response: new Response(blob, { status: 200, statusText: "OK", headers: hdrs }), size: blob.size };
        }
      }
    } catch (_) {}
    for (let attempt = 0; attempt < 2; attempt++) {
      const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
      const timer = ctrl ? setTimeout(() => ctrl.abort(), isAudio ? 30000 : 15000) : null;
      try {
        const res = await fetch(u, { credentials: "same-origin", headers: { "X-SBox-Offline-Fetch": "1" }, signal: ctrl ? ctrl.signal : undefined });
        if (!res || !res.ok || res.status !== 200) { if (timer) clearTimeout(timer); return null; }
        const blob = await res.blob();
        if (timer) clearTimeout(timer);
        if (!blob || blob.size === 0) continue;
        const hdrs = new Headers({ "Content-Length": String(blob.size) });
        const ct = res.headers.get("Content-Type") || blob.type;
        if (ct) hdrs.set("Content-Type", ct);
        if (isAudio) hdrs.set("Accept-Ranges", "bytes");
        return { response: new Response(blob, { status: 200, statusText: "OK", headers: hdrs }), size: blob.size };
      } catch (_) { if (timer) clearTimeout(timer); }
    }
    return null;
  }
  async function toggleRunOffline(item, btn, showToast, prefetchFn) {
    if (!("caches" in window)) { if (showToast) showToast("当前浏览器不支持离线缓存"); return; }
    const key = String(item.run_number);
    const map = getOfflineMap();
    if (map[key]) {
      syncOfflineBtn(btn, true, true);
      try {
        const cache = await caches.open(OFFLINE_CACHE);
        const urls = Array.isArray(map[key].urls) ? map[key].urls : collectEpisodeUrls(item);
        await Promise.all(urls.map((u) => cache.delete(new Request(u, { method: "GET" })).catch(() => {})));
        delete map[key]; writeJson(OFFLINE_META_KEY, map); syncOfflineBtn(btn, false, false);
        if (showToast) showToast(`已移除第 ${item.run_number} 期离线缓存`);
      } catch (_) { syncOfflineBtn(btn, true, false); if (showToast) showToast("移除失败，请重试"); }
      return;
    }
    syncOfflineBtn(btn, false, true);
    try {
      if (item.has_detail && !item._detailLoaded && prefetchFn) {
        try { await prefetchFn(item.run_number); } catch (_) {}
      }
      const cache = await caches.open(OFFLINE_CACHE);
      const urls = collectEpisodeUrls(item);
      const savedUrls = [];
      let totalBytes = 0;
      let cursor = 0;
      const worker = async () => {
        while (cursor < urls.length) {
          const u = urls[cursor++];
          const got = await fetchForOffline(u);
          if (got) {
            totalBytes += got.size;
            await cache.put(new Request(u, { method: "GET" }), got.response);
            savedUrls.push(u);
          }
        }
      };
      await Promise.all([worker(), worker(), worker()]);
      if (!savedUrls.length) throw new Error("empty_cache");
      map[key] = { urls: savedUrls, bytes: totalBytes, saved_at: Date.now() };
      writeJson(OFFLINE_META_KEY, map);
      syncOfflineBtn(btn, true, false);
      const mb = totalBytes > 0 ? `（约 ${(totalBytes / 1048576).toFixed(1)} MB）` : "";
      if (showToast) showToast(`第 ${item.run_number} 期已离线保存${mb}`);
    } catch (_) {
      syncOfflineBtn(btn, false, false);
      if (showToast) showToast("离线保存失败，请检查网络后重试");
    }
  }
  function bindOfflineButton(btn, item, showToast, prefetchFn) {
    if (!btn || !item) return;
    if (!("caches" in window)) { btn.classList.add("hidden"); return; }
    syncOfflineBtn(btn, isRunOffline(item.run_number), false);
    verifyRunOffline(item.run_number).then((ok) => {
      if (btn.isConnected && !btn.classList.contains("loading")) syncOfflineBtn(btn, ok, false);
    });
    btn.addEventListener("click", () => toggleRunOffline(item, btn, showToast, prefetchFn));
  }

  /* 3. Zero-Reflow Detail Horizontal Swipe Episode Paging */
  const SWIPE_BLOCK_SEL = "video,audio,input,textarea,select,button,a,iframe,pre,.prose table,.canvas-wrap,.canvas-stage,.canvas-outline,.canvas-modal,.slides-stage,.slides-track,.dt-wrap,.table-wrap,.lab-tbl-wrap,.proto-frame,.daily-grid,.ai-chip-row,.tab-strip,.clip-drawer-body";
  function clearDetailSwipe(detailView) {
    if (detailView && detailView._sboxSwipeClean) { detailView._sboxSwipeClean(); detailView._sboxSwipeClean = null; }
  }
  function bindDetailSwipe(detailView, opts) {
    clearDetailSwipe(detailView);
    if (!detailView || !opts) return;
    const { prevRun, nextRun, onJump } = opts;
    if (!prevRun && !nextRun) return;
    let sx = 0, sy = 0, tracking = false;
    const onStart = (ev) => {
      if (ev.touches.length !== 1) { tracking = false; return; }
      const target = ev.target;
      if (!target || target.closest(SWIPE_BLOCK_SEL)) { tracking = false; return; }
      sx = ev.touches[0].clientX; sy = ev.touches[0].clientY; tracking = true;
    };
    const onMove = (ev) => { if (tracking && ev.touches.length > 1) tracking = false; };
    const onCancel = () => { tracking = false; };
    const onEnd = (ev) => {
      if (!tracking) return;
      tracking = false;
      const t = ev.changedTouches && ev.changedTouches[0];
      if (!t) return;
      const dx = t.clientX - sx, dy = t.clientY - sy;
      if (Math.abs(dx) > 72 && Math.abs(dx) > Math.abs(dy) * 1.8 && Math.abs(dy) < 90) {
        if (dx > 0 && prevRun) onJump(prevRun);
        else if (dx < 0 && nextRun) onJump(nextRun);
      }
    };
    detailView.addEventListener("touchstart", onStart, { passive: true });
    detailView.addEventListener("touchmove", onMove, { passive: true });
    detailView.addEventListener("touchend", onEnd, { passive: true });
    detailView.addEventListener("touchcancel", onCancel, { passive: true });
    detailView._sboxSwipeClean = () => {
      detailView.removeEventListener("touchstart", onStart);
      detailView.removeEventListener("touchmove", onMove);
      detailView.removeEventListener("touchend", onEnd);
      detailView.removeEventListener("touchcancel", onCancel);
    };
  }

  /* 4. Owner & Guest Sticky Detail Dock */
  function renderGuestDetailDock(dockEl, it, sigData, ctx) {
    const { icon, canShareNow, openEpisodeShare, sendGuestSignal, showToast, openAsk } = ctx;
    const my = (sigData && sigData.my) || it._guestMy || { like: false, want_more: false };
    const cnt = (sigData && sigData.counts) || it._guestCounts || { likes: 0, want_more: 0 };
    it._guestMy = my; it._guestCounts = cnt;
    const canShare = canShareNow();
    dockEl.innerHTML = `<div class="dock-inner ${canShare ? "has-4" : "has-3"}">
      <button type="button" class="dock-btn ${my.like ? "active" : ""}" data-gdock="like">${icon("spark", 14)} 喜欢${cnt.likes > 0 ? `<span class="dock-cnt mono">${cnt.likes}</span>` : ""}</button>
      <button type="button" class="dock-btn ${my.want_more ? "active" : ""}" data-gdock="want_more">${icon("deep", 14)} 想看更多${cnt.want_more > 0 ? `<span class="dock-cnt mono">${cnt.want_more}</span>` : ""}</button>
      ${canShare ? `<button type="button" class="dock-btn" data-gdock="share">${icon("share", 14)} 分享</button>` : ""}
      <button type="button" class="dock-btn dock-ask-ico" data-gdock="ask" title="追问本期（不中断播客）" aria-label="追问本期">${icon("ask", 16)}</button>
    </div>`;
    dockEl.querySelectorAll("[data-gdock]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const act = btn.dataset.gdock;
        if (act === "ask") { openAsk(it); return; }
        if (act === "share") { openEpisodeShare(it, ""); return; }
        const evName = act === "like" ? (my.like ? "unlike" : "like") : (my.want_more ? "unwant_more" : "want_more");
        const nextRes = await sendGuestSignal(it.run_number, evName);
        if (nextRes && nextRes.ok) {
          renderGuestDetailDock(dockEl, it, nextRes, ctx);
          if (evName === "like") showToast("已记录喜欢");
          else if (evName === "want_more") showToast("已记下，后续优先多做这类话题");
        }
      });
    });
  }
  function renderDetailDock(dockEl, it, ctx) {
    if (ctx.isGuest) { renderGuestDetailDock(dockEl, it, ctx.sigData, ctx); return; }
    const { icon, openNoteSheet, openAsk, saveFeedback } = ctx;
    const fb = it.feedback || {}, r = fb.rating || "", hasNote = Boolean(fb.note);
    dockEl.innerHTML = `<div class="dock-inner has-5">
      <button type="button" class="dock-btn ${r === "spark" ? "active" : ""}" data-dock="spark">${icon("spark", 14)} 觉得好</button>
      <button type="button" class="dock-btn ${r === "deep" ? "active" : ""}" data-dock="deep">${icon("deep", 14)} 深挖</button>
      <button type="button" class="dock-btn ${r === "dismiss" ? "active" : ""}" data-dock="dismiss">${icon("trash", 14)} 移出</button>
      <button type="button" class="dock-btn ${hasNote ? "has-note" : ""}" data-dock="note">${icon("note", 14)} ${hasNote ? "已批注" : "批注"}</button>
      <button type="button" class="dock-btn dock-ask-ico" data-dock="ask" title="追问本期（不中断播客）" aria-label="追问本期">${icon("ask", 16)}</button>
    </div>`;
    dockEl.querySelectorAll("[data-dock]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const act = btn.dataset.dock;
        if (act === "note") { openNoteSheet(it); return; }
        if (act === "ask") { openAsk(it); return; }
        const cur = (it.feedback && it.feedback.rating) || "";
        const next = cur === act ? "" : act;
        saveFeedback(it, next);
        renderDetailDock(dockEl, it, ctx);
      });
    });
  }

  /* 5. Detail Media Mount & True Lazy Collapsed Hydration */
  async function mountDetailContent(detailView, it, ctx) {
    const {
      H, api, state, seq, needsDetail, prefetchDetail, ensureExtraBundle,
      canShare, showToast, openDetail, renderMarkdown, cleanArticleMarkdown,
      buildFlashcardsCard, buildQuizCard,
    } = ctx;
    const { icon, esc, fmtDur } = H;
    const mediaMount = detailView.querySelector("#media-mount");
    const moreBox = detailView.querySelector("#more-media-box");
    const moreBody = detailView.querySelector("#more-media-body");
    const fullBox = detailView.querySelector("#full-read-box");
    const fullReadBody = detailView.querySelector("#full-read-body");
    const appMount = detailView.querySelector("#appendix-mount");

    // A. Immediate visible media (video with faststart metadata preload + audio + prototype)
    if (it.video) {
      const dur = fmtDur(it.video.duration_sec);
      const sec = document.createElement("section");
      sec.className = "media-card";
      const posterSrc = it.video.poster ? mediaRel(it.video.poster) : "";
      const posterAttr = posterSrc ? ` poster="${posterSrc}"` : "";
      const vw = Number(it.video_w || it.video.width || 0);
      const vh = Number(it.video_h || it.video.height || 0);
      const isKnownPortrait = vh > 0 && vw > 0 && vh > vw;
      const rawDrive = String(it.video.drive_url || "").trim();
      const validDrive = rawDrive && !/example\.com\/box/i.test(rawDrive);
      const dlHtml = validDrive
        ? `<a class="ext-link" href="${esc(rawDrive)}" target="_blank" rel="noopener noreferrer">原画下载 ${icon("ext", 13)}</a>`
        : (it.video.file ? `<a class="ext-link" href="${mediaRel(it.video.file)}" download>下载视频 ${icon("ext", 13)}</a>` : "");
      sec.innerHTML = `<div class="media-head"><div class="media-label" data-vid-lbl>${icon("play", 15)} ${isKnownPortrait ? "竖屏精讲短片" : "精讲短片"}${dur ? " · " + dur : ""}</div>${dlHtml}</div>${it.video.file ? `<video class="video-el${isKnownPortrait ? " portrait" : ""}" controls playsinline preload="metadata"${posterAttr} src="${mediaRel(it.video.file)}"></video>` : ""}`;
      mediaMount.appendChild(sec);
      const vidEl = sec.querySelector("video.video-el");
      const lblEl = sec.querySelector("[data-vid-lbl]");
      if (vidEl && !isKnownPortrait) {
        const markPortrait = () => {
          vidEl.classList.add("portrait");
          if (lblEl) lblEl.innerHTML = `${icon("play", 15)} 竖屏精讲短片${dur ? " · " + dur : ""}`;
        };
        vidEl.addEventListener("loadedmetadata", () => {
          if (vidEl.videoHeight > vidEl.videoWidth) markPortrait();
        }, { once: true });
      }
      bindDetailVideo(vidEl, it.run_number);
    }
    if (it.audio && window.SBoxPlayer) mediaMount.appendChild(window.SBoxPlayer.mountDetailCard(it, { canShare }));
    if (window.SBoxGpuLab) window.SBoxGpuLab.stopAll();
    const clipsSlot = document.createElement("div"); mediaMount.appendChild(clipsSlot);
    const shortsSlot = document.createElement("div"); mediaMount.appendChild(shortsSlot);
    if (it.prototype) {
      const protoUrl = `api/prototype/${encodeURIComponent(it.prototype.file)}?theme=${state.theme}`;
      const sec = document.createElement("section");
      sec.className = "media-card frameless";
      sec.innerHTML = `<div class="media-head" style="padding:0 6px;"><div class="media-label">${icon("proto", 16)} 页内互动小工具</div><a class="ext-link" href="${protoUrl}" target="_blank" rel="noopener noreferrer">新窗口打开 ${icon("ext", 13)}</a></div><iframe id="proto-iframe" class="proto-frame" src="${protoUrl}" title="${esc(it.topic)}" sandbox="allow-scripts allow-same-origin allow-forms"></iframe>`;
      mediaMount.appendChild(sec);
    }

    // Delegated poster-facade playback for 9:16 vertical shorts inside detail view
    shortsSlot.addEventListener("click", (ev) => {
      const playBtn = ev.target.closest("[data-play-short]");
      if (!playBtn) return;
      if (window.SBoxGpuLab) window.SBoxGpuLab.stopAll();
      if (window.SBoxPlayer) window.SBoxPlayer.pause();
      detailView.querySelectorAll("video").forEach((v) => { if (!v.paused) { try { v.pause(); } catch (_) {} } });
      const vid = document.createElement("video");
      vid.className = "short-video"; vid.controls = true; vid.playsInline = true; vid.autoplay = true;
      if (playBtn.dataset.poster) vid.poster = playBtn.dataset.poster;
      vid.src = playBtn.dataset.playShort;
      playBtn.replaceWith(vid);
      vid.play().catch(() => {});
    });

    // B. Lazy hydration of #full-read-box (ONLY parses Markdown when opened; zero double parse!)
    const hydrateFullArticle = async () => {
      if (!fullBox || !fullReadBody || fullBox.dataset.rendered === "1") return;
      fullBox.dataset.rendered = "loading";
      fullReadBody.innerHTML = '<p class="fb-sub">正在加载完整正文...</p>';
      try {
        await Promise.all([
          (it.has_detail && !it._detailLoaded) ? (it._detailPromise || prefetchDetail(it.run_number)) : Promise.resolve(),
          window.SBoxStudy ? Promise.resolve() : ensureExtraBundle(),
        ]);
        if (seq !== state.detailSeq) return;
        fullReadBody.innerHTML = `<div class="prose">${renderMarkdown(cleanArticleMarkdown(it.markdown || ""))}</div>`;
        fullBox.dataset.rendered = "1";
      } catch (_) {
        if (seq !== state.detailSeq) return;
        fullBox.dataset.rendered = "";
        fullReadBody.innerHTML = '<p class="fb-sub">正文加载失败，请重试。</p>';
      }
    };
    if (fullBox) {
      const prewarmFull = () => {
        if (it.has_detail && !it._detailLoaded) prefetchDetail(it.run_number);
        if (!window.SBoxStudy) ensureExtraBundle();
      };
      const fSum = fullBox.querySelector("summary");
      if (fSum) {
        fSum.addEventListener("pointerenter", prewarmFull, { passive: true, once: true });
        fSum.addEventListener("touchstart", prewarmFull, { passive: true, once: true });
      }
      fullBox.addEventListener("toggle", () => { if (fullBox.open) hydrateFullArticle(); });
    }

    // C. Lazy hydration of #more-media-box (ONLY fetches canvas/quiz/flashcards & mounts slides when opened!)
    const hydrateMoreMedia = async () => {
      if (!moreBox || !moreBody || moreBox.dataset.rendered === "1" || moreBox.dataset.rendered === "loading") return;
      moreBox.dataset.rendered = "loading";
      moreBody.innerHTML = '<p class="fb-sub" style="padding:6px 4px;">正在加载导图、幻灯片与互动卡...</p>';
      try {
        await Promise.all([
          (it.has_detail && !it._detailLoaded) ? (it._detailPromise || prefetchDetail(it.run_number)) : Promise.resolve(),
          ensureExtraBundle(),
        ]);
        if (seq !== state.detailSeq) return;
        moreBody.innerHTML = "";
        const tasks = [];
        if (it.canvas && it.canvas.file) {
          const canvasSlot = document.createElement("section");
          canvasSlot.className = "media-card";
          canvasSlot.innerHTML = `<div class="media-head"><div class="media-label">${icon("map", 16)} 交互思维导图</div></div><div data-canvas-slot><p class="fb-sub">加载导图中...</p></div>`;
          moreBody.appendChild(canvasSlot);
          tasks.push(api(mediaRel(it.canvas.file)).then((r) => r.json()).then((j) => {
            if (seq === state.detailSeq && window.SBoxCanvas) window.SBoxCanvas.mount(canvasSlot.querySelector("[data-canvas-slot]"), j);
          }).catch(() => {
            if (seq === state.detailSeq) canvasSlot.querySelector("[data-canvas-slot]").innerHTML = '<p class="fb-sub">导图加载失败。</p>';
          }));
        }
        if (window.SBoxSlides && it.slides && Array.isArray(it.slides.pages) && it.slides.pages.length) {
          const sl = window.SBoxSlides.buildSlidesCard(it.slides);
          if (sl) moreBody.appendChild(sl);
        }
        const dtc = H.buildDataTableCard(it.data_table);
        if (dtc) moreBody.appendChild(dtc);
        if (it.flashcards && it.flashcards.file) {
          const fcSlot = document.createElement("div");
          moreBody.appendChild(fcSlot);
          tasks.push(api(mediaRel(it.flashcards.file)).then((r) => r.json()).then((j) => {
            if (seq === state.detailSeq) fcSlot.replaceWith(buildFlashcardsCard(j, it.run_number, it.topic));
          }).catch(() => {}));
        }
        if (it.quiz && it.quiz.file) {
          const quizSlot = document.createElement("div");
          moreBody.appendChild(quizSlot);
          tasks.push(api(mediaRel(it.quiz.file)).then((r) => r.json()).then((j) => {
            if (seq === state.detailSeq) quizSlot.replaceWith(buildQuizCard(j));
          }).catch(() => {}));
        }
        const ic = H.buildImagesCard(it);
        if (ic) moreBody.appendChild(ic);
        if (window.SBoxSlides && it.flow_media) {
          const fl = window.SBoxSlides.buildFlowMediaCard(it.flow_media);
          if (fl) moreBody.appendChild(fl);
        }
        const wfHtml = H.buildWorkflowHtml(it);
        if (wfHtml) { const wfWrap = document.createElement("div"); wfWrap.innerHTML = wfHtml; moreBody.appendChild(wfWrap); }
        if (window.SBoxSlides && state.role !== "guest") {
          const dj = (state.data && state.data.deep_jobs && state.data.deep_jobs[String(it.run_number)]) || null;
          moreBody.appendChild(window.SBoxSlides.buildDeepPipelineCard(it, dj, async (rn, target, btnEl) => {
            btnEl.disabled = true;
            try {
              const r = await api("api/deep-jobs", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ run_number: rn, action: "retry", targets: [target], note: (it.feedback && it.feedback.note) || "" }) });
              const j = await r.json();
              if (r.ok && j.job) {
                state.data.deep_jobs = state.data.deep_jobs || {};
                state.data.deep_jobs[String(rn)] = j.job;
                showToast(target === "jules" ? "已加入互动原型制作队列" : "已加入动态视觉制作队列");
                openDetail(rn, false);
              }
            } catch (err) { if (err.message !== "auth_required") showToast("派发失败，请重试"); }
            finally { btnEl.disabled = false; }
          }));
        }
        if (!moreBody.childElementCount) moreBody.innerHTML = '<p class="fb-sub" style="padding:6px 4px;">本期暂无更多导图或小测验。</p>';
        moreBox.dataset.rendered = "1";
        await Promise.all(tasks);
      } catch (_) {
        if (seq !== state.detailSeq) return;
        moreBox.dataset.rendered = "";
        moreBody.innerHTML = '<p class="fb-sub">扩展内容加载失败，请重试。</p>';
      }
    };
    if (moreBox) {
      const prewarmMore = () => {
        if (it.has_detail && !it._detailLoaded) prefetchDetail(it.run_number);
        ensureExtraBundle();
      };
      const mSum = moreBox.querySelector("summary");
      if (mSum) {
        mSum.addEventListener("pointerenter", prewarmMore, { passive: true, once: true });
        mSum.addEventListener("touchstart", prewarmMore, { passive: true, once: true });
      }
      moreBox.addEventListener("toggle", () => { if (moreBox.open) hydrateMoreMedia(); });
    }

    // D. Hydrate above-the-fold detail extras (clips, shorts, appendix stubs, full visual chart)
    const renderAboveFoldExtras = () => {
      if (seq !== state.detailSeq) return;
      if (Array.isArray(it.audio_clips) && it.audio_clips.length) {
        const mountClips = () => {
          if (seq !== state.detailSeq || !window.SBoxGpuLab) return;
          clipsSlot.innerHTML = "";
          clipsSlot.appendChild(window.SBoxGpuLab.buildClipsCard(it.audio_clips));
        };
        if (window.SBoxGpuLab) mountClips();
        else ensureExtraBundle().then(mountClips);
      }
      if (Array.isArray(it.shorts) && it.shorts.length) {
        shortsSlot.innerHTML = "";
        const sc = H.buildShortsCard(it.shorts);
        if (sc) shortsSlot.appendChild(sc);
      }
      const visPanel = detailView.querySelector("#detail-visual-slot");
      if (visPanel && !visPanel.dataset.rendered && window.SBoxCharts) {
        const vh = window.SBoxCharts.renderFull(it.visual || {});
        if (vh) { visPanel.innerHTML = `<section class="visual-panel">${vh}</section>`; visPanel.dataset.rendered = "1"; }
      }
      H.mountAppendix(appMount, it, api, renderMarkdown, ensureExtraBundle);
    };

    if (needsDetail) {
      try {
        await (it._detailPromise || prefetchDetail(it.run_number));
        renderAboveFoldExtras();
      } catch (_) {}
    } else {
      renderAboveFoldExtras();
    }
  }

  async function mountDetailPage(detailView, detailDock, it, ctx) {
    const { H, api, state, seq, prevRun, nextRun, prevIt, nextIt, PF, dockCtx, sendGuestSignal, openEpisodeShare, onBack, showToast, openDetail, prefetchDetail, ensureExtraBundle } = ctx;
    renderDetailDock(detailDock, it, dockCtx());
    recordLastRun(it.run_number);
    bindOfflineButton(detailView.querySelector("#detail-offline-btn"), it, showToast, prefetchDetail);
    bindDetailSwipe(detailView, { prevRun, nextRun, onJump: (rn) => openDetail(rn, true) });
    if (state.role === "guest") {
      sendGuestSignal(it.run_number, "view").then((res) => {
        if (res && res.ok && seq === state.detailSeq) renderGuestDetailDock(detailDock, it, res, dockCtx(res));
      });
    }
    const shareBtn = detailView.querySelector("#detail-share-btn");
    if (shareBtn) shareBtn.addEventListener("click", () => openEpisodeShare(it, ""));
    const mountChallenge = () => {
      if (seq !== state.detailSeq || !window.SBoxSpark) return;
      const cm = detailView.querySelector("#challenge-mount");
      if (cm && !cm.childElementCount) window.SBoxSpark.mountDetailChallenge(cm, it);
    };
    if (window.SBoxSpark) mountChallenge();
    else ensureExtraBundle().then(mountChallenge);
    const moreDetails = detailView.querySelector("#more-media-box");
    if (moreDetails) {
      moreDetails.addEventListener("toggle", () => {
        const h = moreDetails.querySelector("[data-more-hint]");
        if (h) h.textContent = moreDetails.open ? "收起" : "展开";
        if (!moreDetails.open && H.keepCollapsedDetailsInView) H.keepCollapsedDetailsInView(moreDetails);
      });
    }
    const fullDetails = detailView.querySelector("#full-read-box");
    if (fullDetails) {
      fullDetails.addEventListener("toggle", () => {
        const h = fullDetails.querySelector(".full-read-hint");
        if (h) h.textContent = fullDetails.open ? "收起" : "展开阅读";
        if (!fullDetails.open && H.keepCollapsedDetailsInView) H.keepCollapsedDetailsInView(fullDetails);
      });
    }
    const backBtn = detailView.querySelector("#back-btn");
    if (backBtn) backBtn.addEventListener("click", onBack);
    detailView.querySelectorAll("[data-jump]").forEach((btn) => btn.addEventListener("click", () => openDetail(Number(btn.dataset.jump))));
    if (PF) PF.prefetchAdjacent(prevIt, nextIt, api);
    await mountDetailContent(detailView, it, ctx);
  }

  window.SBoxOfflineDetail = {
    OFFLINE_CACHE, recordLastRun, getLastRun, bindDetailVideo,
    isRunOffline, verifyRunOffline, clearOfflineMeta, bindOfflineButton,
    bindDetailSwipe, clearDetailSwipe, renderDetailDock, renderGuestDetailDock, mountDetailContent, mountDetailPage,
  };
})();
