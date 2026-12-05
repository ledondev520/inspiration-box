/* Per-episode Offline Cache (sbox-offline-v1), Video Resume, Edge Swipe Paging, Detail Media/Extras & Detail Dock. */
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

  /* 1. Recent Reading & Video Resume */
  function recordLastRun(runNum) { const n = Number(runNum) || 0; if (n > 0) { try { localStorage.setItem(LAST_RUN_KEY, String(n)); } catch (_) {} } }
  function getLastRun() { try { return Number(localStorage.getItem(LAST_RUN_KEY) || "0") || 0; } catch (_) { return 0; } }
  function saveVideoPos(runNum, sec) {
    const map = readJson(VIDEO_POS_KEY, {}), k = `r${runNum}`;
    if (!sec || sec <= 3) delete map[k]; else map[k] = Math.floor(sec);
    writeJson(VIDEO_POS_KEY, map);
  }
  function bindDetailVideo(videoEl, runNum) {
    if (!videoEl || !runNum) return;
    const k = `r${runNum}`;
    let restored = false, lastTs = 0;
    videoEl.addEventListener("loadedmetadata", () => {
      if (restored) return;
      restored = true;
      const saved = Number(readJson(VIDEO_POS_KEY, {})[k]) || 0;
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

  /* 2. Per-Episode Offline Cache (CacheStorage sbox-offline-v1) */
  function collectEpisodeUrls(it) {
    const urls = [];
    const add = (rel) => { if (!rel) return; const u = toAbsUrl(rel); if (!urls.includes(u)) urls.push(u); };
    add(`api/item/${it.run_number}`);
    if (it.canvas && it.canvas.file) add(`media/${encodeURIComponent(it.canvas.file)}`);
    if (it.flashcards && it.flashcards.file) add(`media/${encodeURIComponent(it.flashcards.file)}`);
    if (it.quiz && it.quiz.file) add(`media/${encodeURIComponent(it.quiz.file)}`);
    if (it.cover) add(`media/${encodeURIComponent(it.cover)}`);
    if (it.video && it.video.poster) add(`media/${encodeURIComponent(it.video.poster)}`);
    if (it.audio && it.audio.file) add(`media/${encodeURIComponent(it.audio.file)}`);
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
  async function toggleRunOffline(item, btn, showToast) {
    if (!("caches" in window)) { if (showToast) showToast("当前浏览器不支持离线缓存"); return; }
    const key = String(item.run_number), map = getOfflineMap();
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
      const cache = await caches.open(OFFLINE_CACHE), savedUrls = [];
      let totalBytes = 0;
      for (const u of collectEpisodeUrls(item)) {
        const got = await fetchForOffline(u);
        if (got) { totalBytes += got.size; await cache.put(new Request(u, { method: "GET" }), got.response); savedUrls.push(u); }
      }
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
  function bindOfflineButton(btn, item, showToast) {
    if (!btn || !item) return;
    if (!("caches" in window)) { btn.classList.add("hidden"); return; }
    syncOfflineBtn(btn, isRunOffline(item.run_number), false);
    verifyRunOffline(item.run_number).then((ok) => {
      if (btn.isConnected && !btn.classList.contains("loading")) syncOfflineBtn(btn, ok, false);
    });
    btn.addEventListener("click", () => toggleRunOffline(item, btn, showToast));
  }

  /* 3. Detail Page Safe Horizontal Swipe Episode Paging */
  const SWIPE_BLOCK_SEL = "video,audio,input,textarea,select,button,a,iframe,.canvas-wrap,.canvas-stage,.canvas-outline,.canvas-modal,.slides-stage,.slides-track,.dt-wrap,.table-wrap,.proto-frame,.daily-grid,.ai-chip-row,.tab-strip";
  function insideHorizontalScroller(el, stopEl) {
    for (let cur = el; cur && cur !== stopEl && cur !== document.body; cur = cur.parentElement) {
      if (cur.scrollWidth > cur.clientWidth + 4) {
        const ox = getComputedStyle(cur).overflowX;
        if (ox === "auto" || ox === "scroll") return true;
      }
    }
    return false;
  }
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
      if (!target || target.closest(SWIPE_BLOCK_SEL) || insideHorizontalScroller(target, detailView)) { tracking = false; return; }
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
        saveFeedback(it, cur === act ? "" : act).then(() => renderDetailDock(dockEl, it, ctx));
      });
    });
  }

  /* 5. Detail Media Mount & Async Extras Hydration */
  async function mountDetailContent(detailView, it, ctx) {
    const { H, api, state, seq, needsDetail, prefetchDetail, workflowHtml, canShare, showToast, openDetail, renderMarkdown, cleanArticleMarkdown, buildFlashcardsCard, buildQuizCard } = ctx;
    const { icon, esc, fmtDur } = H;
    const mediaMount = detailView.querySelector("#media-mount");
    const moreBody = detailView.querySelector("#more-media-body");
    if (it.video) {
      const dur = fmtDur(it.video.duration_sec);
      const sec = document.createElement("section");
      sec.className = "media-card";
      const posterSrc = it.video.poster ? `media/${encodeURIComponent(it.video.poster)}` : "";
      const posterAttr = posterSrc ? ` poster="${posterSrc}"` : "";
      const rawDrive = String(it.video.drive_url || "").trim();
      const validDrive = rawDrive && !/example\.com\/box/i.test(rawDrive);
      const dlHtml = validDrive
        ? `<a class="ext-link" href="${esc(rawDrive)}" target="_blank" rel="noopener noreferrer">原画下载 ${icon("ext", 13)}</a>`
        : (it.video.file ? `<a class="ext-link" href="media/${encodeURIComponent(it.video.file)}" download>下载视频 ${icon("ext", 13)}</a>` : "");
      sec.innerHTML = `<div class="media-head"><div class="media-label" data-vid-lbl>${icon("play", 15)} 精讲短片${dur ? " · " + dur : ""}</div>${dlHtml}</div>${it.video.file ? `<video class="video-el" controls playsinline preload="none"${posterAttr} src="media/${encodeURIComponent(it.video.file)}"></video>` : ""}`;
      mediaMount.appendChild(sec);
      const vidEl = sec.querySelector("video.video-el");
      const lblEl = sec.querySelector("[data-vid-lbl]");
      const markPortrait = () => {
        if (vidEl) vidEl.classList.add("portrait");
        if (lblEl) lblEl.innerHTML = `${icon("play", 15)} 竖屏精讲短片${dur ? " · " + dur : ""}`;
      };
      if (vidEl) {
        vidEl.addEventListener("loadedmetadata", () => {
          if (vidEl.videoHeight > vidEl.videoWidth) markPortrait();
        });
        if (posterSrc) {
          const probe = new Image();
          probe.onload = () => { if (probe.naturalHeight > probe.naturalWidth) markPortrait(); };
          probe.src = posterSrc;
        }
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

    const canvasSlot = it.canvas ? document.createElement("section") : null;
    if (canvasSlot) {
      canvasSlot.className = "media-card";
      canvasSlot.innerHTML = `<div class="media-head"><div class="media-label">${icon("map", 16)} 交互思维导图</div></div><div data-canvas-slot></div>`;
      moreBody.appendChild(canvasSlot);
    }
    const slidesSlot = document.createElement("div"); moreBody.appendChild(slidesSlot);
    const dtSlot = document.createElement("div"); moreBody.appendChild(dtSlot);
    const fcSlot = it.flashcards ? document.createElement("div") : null; if (fcSlot) moreBody.appendChild(fcSlot);
    const quizSlot = it.quiz ? document.createElement("div") : null; if (quizSlot) moreBody.appendChild(quizSlot);
    const imagesSlot = document.createElement("div"); moreBody.appendChild(imagesSlot);
    const flowSlot = document.createElement("div"); moreBody.appendChild(flowSlot);
    if (workflowHtml) { const wfWrap = document.createElement("div"); wfWrap.innerHTML = workflowHtml; moreBody.appendChild(wfWrap); }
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

    const appMount = detailView.querySelector("#appendix-mount");
    const fullReadBody = detailView.querySelector("#full-read-body");
    const renderDetailExtras = () => {
      if (seq !== state.detailSeq) return;
      clipsSlot.innerHTML = "";
      if (window.SBoxGpuLab && Array.isArray(it.audio_clips) && it.audio_clips.length) clipsSlot.appendChild(window.SBoxGpuLab.buildClipsCard(it.audio_clips));
      shortsSlot.innerHTML = "";
      const sc = H.buildShortsCard(it.shorts); if (sc) shortsSlot.appendChild(sc);
      flowSlot.innerHTML = "";
      if (window.SBoxSlides && it.flow_media) { const fc = window.SBoxSlides.buildFlowMediaCard(it.flow_media); if (fc) flowSlot.appendChild(fc); }
      slidesSlot.innerHTML = "";
      if (window.SBoxSlides && it.slides && Array.isArray(it.slides.pages) && it.slides.pages.length) { const sl = window.SBoxSlides.buildSlidesCard(it.slides); if (sl) slidesSlot.appendChild(sl); }
      imagesSlot.innerHTML = "";
      const ic = H.buildImagesCard(it); if (ic) imagesSlot.appendChild(ic);
      fullReadBody.innerHTML = `<div class="prose">${renderMarkdown(cleanArticleMarkdown(it.markdown || ""))}</div>`;
      dtSlot.innerHTML = "";
      const dtc = H.buildDataTableCard(it.data_table); if (dtc) dtSlot.appendChild(dtc);
      H.mountAppendix(appMount, it, api, renderMarkdown);
    };

    const tasks = [];
    if (canvasSlot) tasks.push(api(`media/${encodeURIComponent(it.canvas.file)}`).then((r) => r.json()).then((j) => { if (seq === state.detailSeq) window.SBoxCanvas.mount(canvasSlot.querySelector("[data-canvas-slot]"), j); }).catch(() => { if (seq === state.detailSeq) canvasSlot.querySelector("[data-canvas-slot]").innerHTML = '<p class="fb-sub">导图加载失败。</p>'; }));
    if (fcSlot) tasks.push(api(`media/${encodeURIComponent(it.flashcards.file)}`).then((r) => r.json()).then((j) => { if (seq === state.detailSeq) fcSlot.replaceWith(buildFlashcardsCard(j, it.run_number, it.topic)); }).catch(() => {}));
    if (quizSlot) tasks.push(api(`media/${encodeURIComponent(it.quiz.file)}`).then((r) => r.json()).then((j) => { if (seq === state.detailSeq) quizSlot.replaceWith(buildQuizCard(j)); }).catch(() => {}));
    if (needsDetail) tasks.push((it._detailPromise || prefetchDetail(it.run_number)).then(renderDetailExtras).catch(() => { if (seq === state.detailSeq) fullReadBody.innerHTML = '<p class="fb-sub">正文加载失败，请返回重试。</p>'; }));
    else renderDetailExtras();
    await Promise.all(tasks);
  }

  window.SBoxOfflineDetail = {
    OFFLINE_CACHE, recordLastRun, getLastRun, bindDetailVideo,
    isRunOffline, verifyRunOffline, clearOfflineMeta, bindOfflineButton,
    bindDetailSwipe, clearDetailSwipe, renderDetailDock, renderGuestDetailDock, mountDetailContent,
  };
})();
