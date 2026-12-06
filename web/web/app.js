/* Inspiration Box V3: Mobile-First Native App (Bottom Tab Bar + Single-Screen Swipe Triage + Sticky Detail Dock + Bottom Sheet). */
(function () {
  const H = window.SBoxHelpers;
  const { PILLAR_LABEL, SLOT_ACTION, icon, esc, fmtDur, copyText } = H;

  function cleanArticleMarkdown(md) { return window.SBoxStudy ? window.SBoxStudy.cleanArticleMarkdown(md) : String(md || ""); }
  function renderMarkdown(md) { return window.SBoxStudy ? window.SBoxStudy.renderMarkdown(md, esc) : `<pre>${esc(md || "")}</pre>`; }

  const CACHE_KEY = "sbox_cache_v1";
  const CACHE_MAX_ITEMS = 18;
  const state = {
    data: null,
    role: "owner",
    shareEnabled: false,
    shareTokenCache: "",
    nav: "gallery", // gallery | triage | starred
    filter: "ALL",
    query: "",
    remoteHits: null,
    searchSeq: 0,
    currentRun: null,
    detailSeq: 0,
    noteTargetItem: null,
    theme: document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light",
  };

  function readBoxCache() {
    try {
      const d = JSON.parse(localStorage.getItem(CACHE_KEY) || "null");
      return d && Array.isArray(d.items) && d.items.length ? d : null;
    } catch (_) { return null; }
  }
  function saveBoxCache(data) {
    try {
      if (!data || !Array.isArray(data.items)) return;
      const sorted = data.items.slice().sort((a, b) => Number(b.run_number || 0) - Number(a.run_number || 0));
      const pending = sorted.filter((it) => !((it.feedback && it.feedback.rating) || "")).length;
      const starred = sorted.filter((it) => ["spark", "deep"].includes((it.feedback && it.feedback.rating) || "")).length;
      const head = sorted.slice(0, CACHE_MAX_ITEMS).map(({ markdown, sources, data_table, cost_note, _detailLoaded, _detailPromise, ...rest }) => rest);
      const slim = {
        role: data.role || "owner",
        share_enabled: Boolean(data.share_enabled),
        rss_enabled: Boolean(data.rss_enabled),
        deep_jobs: data.deep_jobs || {},
        meta: data.meta,
        items: head,
        _partial: sorted.length > head.length,
        total_count: sorted.length,
        pending_count: pending,
        starred_count: starred,
      };
      localStorage.setItem(CACHE_KEY, JSON.stringify(slim));
    } catch (_) {}
  }
  function clearBoxCache() {
    try { localStorage.removeItem(CACHE_KEY); } catch (_) {}
    if (window.SBoxOfflineDetail) window.SBoxOfflineDetail.clearOfflineMeta();
    if (window.SBoxPlayer && window.SBoxPlayer.clearRssCache) window.SBoxPlayer.clearRssCache();
    try {
      if (navigator.serviceWorker && navigator.serviceWorker.controller) {
        navigator.serviceWorker.controller.postMessage({ type: "CLEAR_PRIVATE_CACHE" });
      }
    } catch (_) {}
  }

  const $ = (id) => document.getElementById(id);
  const els = {
    gate: $("gate-view"), gateForm: $("gate-form"), passInput: $("passcode-input"), gateError: $("gate-error"), gateSubmit: $("gate-submit"),
    shell: $("app-shell"), brandBtn: $("brand-btn"), topCount: $("top-count"), searchBtn: $("search-btn"), sparkAddBtn: $("spark-add-btn"), askBtn: $("ask-btn"),
    moreBtn: $("more-btn"), moreMenu: $("more-menu"), moreSep1: $("more-sep-1"), anthologyBtn: $("anthology-btn"), midtermBtn: $("midterm-btn"), masterNbBtn: $("master-nb-btn"), rssBtn: $("rss-btn"), shortcutBtn: $("shortcut-btn"),
    shareBtn: $("share-btn"), starmapBtn: $("starmap-btn"), gpulabBtn: $("gpulab-btn"), searchDrawer: $("search-drawer"),
    searchInput: $("search-input"), searchStat: $("search-stat"), searchClear: $("search-clear"), refreshBtn: $("refresh-btn"),
    themeBtn: $("theme-btn"), themeIco: $("theme-ico"), themeLbl: $("theme-lbl"), logoutBtn: $("logout-btn"), slotTabs: $("slot-tabs"),
    dailyStripSlot: $("daily-strip-slot"), heroSlot: $("hero-slot"), feedStream: $("feed-stream"),
    listView: $("list-view"), sparkView: $("spark-view"), triageView: $("triage-view"), detailView: $("detail-view"), bottomNav: $("bottom-nav"),
    sparkBadge: $("spark-badge"), triageBadge: $("triage-badge"), starredBadge: $("starred-badge"), detailDock: $("detail-dock"),
    sheetBackdrop: $("note-sheet-backdrop"), sheetTitle: $("sheet-title"), sheetClose: $("sheet-close"), sheetInput: $("sheet-note-input"), sheetSave: $("sheet-note-save"),
    toast: $("toast"), toastText: $("toast-text"), toastUndo: $("toast-undo"),
  };

  function syncThemeIcon() {
    if (els.themeIco) els.themeIco.innerHTML = icon(state.theme === "dark" ? "sun" : "moon", 16);
    if (els.themeLbl) els.themeLbl.textContent = state.theme === "dark" ? "切换日间模式" : "切换夜间模式";
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", state.theme === "dark" ? "#0e0e10" : "#f6f6f3");
  }

  if (els.askBtn) els.askBtn.innerHTML = icon("ask", 18);
  if (els.searchBtn) els.searchBtn.innerHTML = icon("search", 18);
  if (els.sparkAddBtn) els.sparkAddBtn.innerHTML = icon("plus", 18);
  if (els.moreBtn) els.moreBtn.innerHTML = icon("more", 18);
  if (els.searchClear) els.searchClear.innerHTML = icon("trash", 15);
  els.sheetClose.innerHTML = icon("trash", 17);
  document.querySelectorAll(".m-ico[data-mico]").forEach((el) => { el.innerHTML = icon(el.dataset.mico, 16); });
  document.querySelectorAll(".bnav-ico[data-ico]").forEach((el) => { el.innerHTML = icon(el.dataset.ico, 19); });
  syncThemeIcon();

  function syncTopbarHeight() {
    const tb = document.querySelector(".topbar");
    if (!tb) return;
    const h = Math.round(tb.getBoundingClientRect().height);
    if (h > 0) document.documentElement.style.setProperty("--topbar-h", `${h}px`);
  }
  syncTopbarHeight();
  if (typeof ResizeObserver !== "undefined") {
    const tb = document.querySelector(".topbar");
    if (tb) new ResizeObserver(syncTopbarHeight).observe(tb);
  }
  window.addEventListener("resize", syncTopbarHeight);

  function setMoreOpen(open) {
    if (!els.moreMenu || !els.moreBtn) return;
    els.moreMenu.classList.toggle("hidden", !open);
    els.moreBtn.classList.toggle("active", open);
    els.moreBtn.setAttribute("aria-expanded", open ? "true" : "false");
  }
  if (els.moreBtn) els.moreBtn.addEventListener("click", (ev) => { ev.stopPropagation(); setMoreOpen(els.moreMenu.classList.contains("hidden")); });
  if (els.moreMenu) els.moreMenu.addEventListener("click", () => setMoreOpen(false));
  document.addEventListener("click", (ev) => { if (els.moreMenu && !els.moreMenu.classList.contains("hidden") && !ev.target.closest(".more-wrap")) setMoreOpen(false); });
  if (els.sparkAddBtn) els.sparkAddBtn.addEventListener("click", () => { ensureExtraBundle().then(() => { if (window.SBoxSpark) window.SBoxSpark.openCaptureSheet(); }); });

  let toastTimer = null, undoHandler = null;
  function showToast(msg, onUndo) {
    els.toastText.textContent = msg;
    undoHandler = onUndo || null;
    els.toastUndo.classList.toggle("hidden", !undoHandler);
    els.toast.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { els.toast.classList.add("hidden"); undoHandler = null; }, onUndo ? 4200 : 2200);
  }
  els.toastUndo.addEventListener("click", () => {
    const fn = undoHandler; undoHandler = null; els.toast.classList.add("hidden");
    if (fn) fn();
  });

  function setScrollLock(locked) {
    document.documentElement.classList.toggle("triage-locked", locked);
    document.body.classList.toggle("triage-locked", locked);
  }

  async function api(path, opts) {
    const res = await fetch(path, Object.assign({ credentials: "same-origin" }, opts || {}));
    if (res.status === 401) { clearBoxCache(); showGate(); throw new Error("auth_required"); }
    return res;
  }

  function showGate() { setScrollLock(false); els.shell.classList.add("hidden"); els.gate.classList.remove("hidden"); els.passInput.focus(); }
  function showApp() { els.gate.classList.add("hidden"); els.shell.classList.remove("hidden"); }

  function updateBadges() {
    const all = (state.data && state.data.items) || [];
    const partial = Boolean(state.data && state.data._partial);
    const total = partial && Number.isFinite(state.data.total_count) ? state.data.total_count : all.length;
    const pending = partial && Number.isFinite(state.data.pending_count)
      ? state.data.pending_count
      : all.filter((it) => !((it.feedback && it.feedback.rating) || "")).length;
    const starred = partial && Number.isFinite(state.data.starred_count)
      ? state.data.starred_count
      : all.filter((it) => ["spark", "deep"].includes((it.feedback && it.feedback.rating) || "")).length;
    els.topCount.textContent = `${total} 期`;
    els.triageBadge.textContent = String(pending);
    els.triageBadge.classList.toggle("hidden", pending === 0);
    els.starredBadge.textContent = String(starred);
    els.starredBadge.classList.toggle("hidden", starred === 0);
  }

  async function saveFeedback(item, nextRating, nextNote, opts) {
    const prevRating = (item.feedback && item.feedback.rating) || "";
    const note = nextNote !== undefined ? nextNote : ((item.feedback && item.feedback.note) || "");
    item.feedback = { run_number: item.run_number, rating: nextRating, note, updated_at: "just_now" };
    updateBadges();
    try {
      const res = await api("api/feedback", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ run_number: item.run_number, rating: nextRating, note }),
      });
      const j = await res.json();
      if (j.ok) {
        item.feedback = j.feedback;
        if (j.deep_job && state.data) {
          state.data.deep_jobs = state.data.deep_jobs || {};
          state.data.deep_jobs[String(item.run_number)] = j.deep_job;
        }
        saveBoxCache(state.data);
      }
    } catch (err) {
      if (err.message !== "auth_required") showToast("保存失败，请重试");
    }
    if (opts && opts.silentToast) return;
    if (nextRating === "dismiss") {
      showToast(`已移出第 ${item.run_number} 期`, () => {
        saveFeedback(item, prevRating, note, { silentToast: true }).then(() => {
          if (state.currentRun === item.run_number) renderDetailDock(item);
          else { renderTabs(); renderFeed(); }
        });
      });
    } else if (nextRating === "spark") showToast("已标为喜欢");
    else if (nextRating === "deep") showToast("已记下要深挖");
    else if (prevRating === "dismiss") showToast(`已把第 ${item.run_number} 期放回画廊`);
    else if (nextNote !== undefined) showToast("想法已记下");
    else showToast("已取消标记");
  }

  function openNoteSheet(item) {
    state.noteTargetItem = item;
    els.sheetTitle.textContent = `给第 ${item.run_number} 期留一句想法`;
    els.sheetInput.value = (item.feedback && item.feedback.note) || "";
    els.sheetBackdrop.classList.remove("hidden");
    els.sheetBackdrop.setAttribute("aria-hidden", "false");
    setTimeout(() => els.sheetInput.focus(), 60);
  }
  function closeNoteSheet() {
    els.sheetBackdrop.classList.add("hidden");
    els.sheetBackdrop.setAttribute("aria-hidden", "true");
    state.noteTargetItem = null;
  }
  els.sheetClose.addEventListener("click", closeNoteSheet);
  els.sheetBackdrop.addEventListener("click", (ev) => { if (ev.target === els.sheetBackdrop) closeNoteSheet(); });
  els.sheetSave.addEventListener("click", async () => {
    const it = state.noteTargetItem;
    if (!it) return;
    const rating = (it.feedback && it.feedback.rating) || "";
    await saveFeedback(it, rating, els.sheetInput.value.trim());
    if (state.currentRun === it.run_number) renderDetailDock(it);
    closeNoteSheet();
  });

  function renderTabs() {
    const all = (state.data && state.data.items) || [];
    const dismissedCount = all.filter((x) => ((x.feedback && x.feedback.rating) || "") === "dismiss").length;

    if (state.nav === "starred") {
      const sparkCount = all.filter((x) => ((x.feedback && x.feedback.rating) || "") === "spark").length;
      const deepCount = all.filter((x) => ((x.feedback && x.feedback.rating) || "") === "deep").length;
      const tabs = [
        ["capsules", "场景胶囊"],
        ["starred", `全部精选 (${sparkCount + deepCount})`],
        ["spark", `喜欢 (${sparkCount})`],
        ["deep", `想深挖 (${deepCount})`],
        ["dismissed", `回收站 (${dismissedCount})`],
      ];
      els.slotTabs.innerHTML = tabs.map(([k, l]) => `<button type="button" class="tab-btn ${state.filter === k ? "active" : ""}" data-filter="${k}">${l}</button>`).join("");
      return;
    }

    const tabs = [
      ["ALL", "全部"],
      ["aihot", "今日热点"],
      ["capsules", "场景胶囊"],
      ["money", "副业收钱"],
      ["ai", "AI 省事"],
      ["decision", "先算账"],
      ["sport", "耐力运动"],
      ["media", "短片播客"],
    ];
    els.slotTabs.innerHTML = tabs.map(([k, l]) => `<button type="button" class="tab-btn ${state.filter === k ? "active" : ""}" data-filter="${k}">${l}</button>`).join("");
  }

  function matchFilter(it) {
    const f = state.filter;
    const r = (it.feedback && it.feedback.rating) || "";
    if (f === "dismissed") return r === "dismiss";
    if (r === "dismiss") return false;
    if (f === "starred") return r === "spark" || r === "deep";
    if (f === "spark") return r === "spark";
    if (f === "deep") return r === "deep";
    if (f === "ALL") return true;
    if (f === "media") return Boolean(it.video || it.audio);
    if (f === "interactive") return Boolean(it.prototype || it.canvas || it.quiz || it.flashcards);
    return ((it.visual && it.visual.pillar) || "ai") === f;
  }

  function renderHero(latest) {
    if (!latest || state.nav !== "gallery" || state.filter !== "ALL") { els.heroSlot.innerHTML = ""; return; }
    els.heroSlot.innerHTML = H.buildHeroHtml(latest, state);
  }

  function matchLocalQuery(it, q) { return H.matchLocalQuery(it, q); }

  function renderFeed() {
    const all = ((state.data && state.data.items) || []).slice().sort((a, b) => b.run_number - a.run_number);
    updateBadges();
    const q = state.query.trim();
    if (!q && state.filter === "aihot") {
      if (els.dailyStripSlot) els.dailyStripSlot.innerHTML = "";
      els.heroSlot.innerHTML = "";
      if (window.SBoxRadar) {
        window.SBoxRadar.mount(els.feedStream, { role: state.role });
      } else {
        els.feedStream.innerHTML = '<div class="skeleton-block"></div>';
        ensureExtraBundle().then(() => { if (state.filter === "aihot" && !state.query.trim()) renderFeed(); });
      }
      return;
    }
    if (!q && state.filter === "capsules") {
      if (els.dailyStripSlot) els.dailyStripSlot.innerHTML = "";
      els.heroSlot.innerHTML = "";
      if (window.SBoxSpark) {
        window.SBoxSpark.mountCapsules(els.feedStream);
      } else {
        els.feedStream.innerHTML = '<div class="skeleton-block"></div>';
        ensureExtraBundle().then(() => { if (state.filter === "capsules" && !state.query.trim()) renderFeed(); });
      }
      return;
    }
    if (window.SBoxSpark) window.SBoxSpark.stopClipAudio();
    const hitMap = new Map((state.remoteHits || []).map((h) => [Number(h.run_number), h]));
    let visible;
    if (q) {
      visible = all.filter((it) => {
        if (((it.feedback && it.feedback.rating) || "") === "dismiss" && state.filter !== "dismissed") return false;
        return hitMap.has(Number(it.run_number)) || matchLocalQuery(it, q);
      });
      if (hitMap.size) {
        visible.sort((a, b) => ((hitMap.get(b.run_number) && hitMap.get(b.run_number).score) || 0) - ((hitMap.get(a.run_number) && hitMap.get(a.run_number).score) || 0) || b.run_number - a.run_number);
      }
      if (els.searchStat) {
        els.searchStat.textContent = `${visible.length} 条`;
        els.searchStat.classList.remove("hidden");
      }
    } else {
      visible = all.filter(matchFilter);
      if (els.searchStat) els.searchStat.classList.add("hidden");
    }
    if (!visible.length) {
      els.heroSlot.innerHTML = "";
      const msg = q ? `未找到「${esc(q)}」相关内容。`
        : state.nav === "starred" && state.filter !== "dismissed"
          ? "还没有精选卡片，点底部「划卡」右滑挑几张吧。"
          : state.filter === "dismissed" ? "回收站是空的。" : "这个方向暂时还没有内容。";
      els.feedStream.innerHTML = `<div class="empty-box">${msg}</div>`;
      return;
    }

    const useHero = !q && state.nav === "gallery" && state.filter === "ALL";
    if (els.dailyStripSlot) {
      if (useHero && state.role !== "guest") {
        const mountDaily = () => {
          ensureExtraBundle().then(() => {
            if (window.SBoxSpark && state.nav === "gallery" && state.filter === "ALL" && !state.query.trim() && state.currentRun === null) {
              window.SBoxSpark.mountDailyStrip(els.dailyStripSlot, false);
            }
          });
        };
        if ("requestIdleCallback" in window) requestIdleCallback(mountDaily, { timeout: 1200 });
        else setTimeout(mountDaily, 220);
      } else {
        els.dailyStripSlot.innerHTML = "";
      }
    }
    renderHero(useHero ? visible[0] : null);
    const list = useHero ? visible.slice(1) : visible;
    renderFeedProgressive(list, q ? hitMap : null);
  }

  const FEED_BATCH = 18;
  let feedObserver = null;
  function renderFeedProgressive(list, hitMap) {
    if (feedObserver) { feedObserver.disconnect(); feedObserver = null; }
    let rendered = Math.min(FEED_BATCH, list.length);
    const cardHtml = (it) => H.buildFeedCardHtml(it, state, hitMap ? hitMap.get(Number(it.run_number)) : null);
    const hasMore = rendered < list.length;
    els.feedStream.innerHTML = `<div class="visual-grid" id="feed-grid">${list.slice(0, rendered).map(cardHtml).join("")}</div>${hasMore ? '<div id="feed-sentinel" style="height:1px"></div>' : ""}`;
    if (!hasMore) return;
    const grid = els.feedStream.querySelector("#feed-grid");
    const sentinel = els.feedStream.querySelector("#feed-sentinel");
    if (!grid || !sentinel) return;
    const appendMore = () => {
      if (rendered >= list.length) {
        if (feedObserver) { feedObserver.disconnect(); feedObserver = null; }
        sentinel.remove();
        return;
      }
      const nextEnd = Math.min(rendered + FEED_BATCH, list.length);
      grid.insertAdjacentHTML("beforeend", list.slice(rendered, nextEnd).map(cardHtml).join(""));
      rendered = nextEnd;
      if (rendered >= list.length) {
        if (feedObserver) { feedObserver.disconnect(); feedObserver = null; }
        sentinel.remove();
      }
    };
    if ("IntersectionObserver" in window) {
      feedObserver = new IntersectionObserver((entries) => {
        if (entries.some((e) => e.isIntersecting)) appendMore();
      }, { rootMargin: "650px 0px" });
      feedObserver.observe(sentinel);
    } else {
      while (rendered < list.length) appendMore();
    }
  }

  function setNav(nav, opts) {
    if (state.role === "guest" && nav !== "gallery" && nav !== "spark") nav = "gallery";
    state.nav = nav;
    state.currentRun = null;
    document.title = "灵感盒";
    const allItems = (state.data && state.data.items) || [];
    const hasStarred = allItems.some((it) => ["spark", "deep"].includes((it.feedback && it.feedback.rating) || ""));
    if (nav === "starred") state.filter = hasStarred ? "starred" : "capsules";
    else if (nav === "gallery" && ["starred", "spark", "deep", "dismissed", "capsules"].includes(state.filter)) state.filter = "ALL";

    document.querySelectorAll(".bnav-btn[data-nav]").forEach((b) => b.classList.toggle("active", b.dataset.nav === nav));
    document.body.classList.remove("in-detail-view");
    if (window.SBoxPlayer) window.SBoxPlayer.clearDetailBinding();
    if (window.SBoxOfflineDetail) window.SBoxOfflineDetail.clearDetailSwipe(els.detailView);
    els.detailView.classList.add("hidden");
    els.detailDock.classList.add("hidden");
    els.bottomNav.classList.remove("hidden");
    if (location.hash) history.pushState(null, "", location.pathname);

    if (nav === "triage") {
      setScrollLock(true);
      els.listView.classList.add("hidden");
      if (els.sparkView) els.sparkView.classList.add("hidden");
      els.triageView.classList.remove("hidden");
      if (state.data) {
        if (window.SBoxTriage) {
          window.SBoxTriage.mount(els.triageView, {
            items: state.data.items || [],
            onRate: (item, rating, o) => saveFeedback(item, rating, undefined, o),
            onOpenDetail: (runNum) => openDetail(runNum, true),
            onOpenNote: (item) => openNoteSheet(item),
            onShowStarred: () => setNav("starred"),
            onAiReview: () => ensureExtraBundle().then(() => window.SBoxAiAssist && window.SBoxAiAssist.openTriageReviewSheet({ api, showToast, icon, esc })),
            pillarLabel: (p) => PILLAR_LABEL[p] || "精选",
            slotLabel: (s) => (SLOT_ACTION[s] && SLOT_ACTION[s].label) || "读物",
          });
        } else {
          els.triageView.innerHTML = '<div class="skeleton-block"></div>';
          ensureExtraBundle().then(() => { if (state.nav === "triage" && state.currentRun === null) setNav("triage", opts); });
        }
      }
    } else if (nav === "spark" && els.sparkView) {
      setScrollLock(false);
      els.listView.classList.add("hidden");
      els.triageView.classList.add("hidden");
      els.sparkView.classList.remove("hidden");
      window.scrollTo({ top: 0, behavior: "instant" });
      if (window.SBoxSpark) {
        window.SBoxSpark.mountSparkView(els.sparkView, opts || {});
      } else {
        els.sparkView.innerHTML = '<div class="skeleton-block"></div>';
        ensureExtraBundle().then(() => { if (state.nav === "spark" && state.currentRun === null) setNav("spark", opts); });
      }
    } else {
      setScrollLock(false);
      els.triageView.classList.add("hidden");
      if (els.sparkView) els.sparkView.classList.add("hidden");
      els.listView.classList.remove("hidden");
      renderTabs();
      renderFeed();
    }
  }

  function getGuestShareToken() {
    try { return (sessionStorage.getItem("sbox_guest_share_tok") || "").trim(); } catch (_) { return ""; }
  }
  function canShareNow() {
    return state.role === "guest" ? Boolean(getGuestShareToken()) : Boolean(state.shareEnabled);
  }
  async function getShareToken() {
    if (state.role === "guest") return getGuestShareToken();
    if (state.shareTokenCache) return state.shareTokenCache;
    const r = await api("api/share-link");
    const j = await r.json();
    if (!r.ok || !j.enabled || !j.share_token) return "";
    state.shareTokenCache = j.share_token;
    return state.shareTokenCache;
  }
  async function sendGuestSignal(runNumber, eventName) {
    if (state.role !== "guest" || !runNumber) return null;
    try {
      const r = await fetch("api/guest/signal", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ run_number: Number(runNumber), event: eventName }),
      });
      if (!r.ok) return null;
      return await r.json();
    } catch (_) { return null; }
  }
  async function openEpisodeShare(it, focus) {
    if (!it) return;
    await ensureExtraBundle();
    if (!window.SBoxShare) return;
    if (it.has_detail && !it._detailLoaded) {
      try { await (it._detailPromise || prefetchDetail(it.run_number)); } catch (_) {}
    }
    if (state.role === "guest") sendGuestSignal(it.run_number, "share");
    await window.SBoxShare.openShareSheet(it, { getShareToken, showToast, copyText, icon, focus: focus || "" });
  }

  function dockCtx(sigData) {
    return {
      isGuest: state.role === "guest",
      sigData,
      icon,
      canShareNow,
      openEpisodeShare,
      sendGuestSignal,
      showToast,
      openNoteSheet,
      saveFeedback,
      openAsk: (it) => { if (window.SBoxAiAssist) window.SBoxAiAssist.openEpisodeAskSheet(it, { api, showToast, icon, esc }); },
    };
  }
  function renderGuestDetailDock(it, sigData) {
    if (window.SBoxOfflineDetail) window.SBoxOfflineDetail.renderGuestDetailDock(els.detailDock, it, sigData, dockCtx(sigData));
  }
  function renderDetailDock(it) {
    if (window.SBoxOfflineDetail) window.SBoxOfflineDetail.renderDetailDock(els.detailDock, it, dockCtx());
  }

  function buildQuizCard(quizData) { return window.SBoxStudy.buildQuizCard(quizData, { esc, icon, api, isGuest: state.role === "guest" }); }
  function buildFlashcardsCard(fcData, runNum, topic) { return window.SBoxStudy.buildFlashcardsCard(fcData, runNum, { esc, icon, api, topic: topic || "", isGuest: state.role === "guest" }); }

  function prefetchDetail(runNum) {
    const it = ((state.data && state.data.items) || []).find((x) => Number(x.run_number) === Number(runNum));
    if (!it || !it.has_detail || it._detailLoaded || it._detailPromise || it.markdown !== undefined) return null;
    it._detailPromise = api(`api/item/${it.run_number}`)
      .then((r) => r.json())
      .then((detail) => {
        it.markdown = detail.markdown || "";
        it.sources = detail.sources || [];
        it.data_table = detail.data_table || null;
        it.slides = detail.slides || null;
        it.audio_clips = detail.audio_clips || [];
        it.shorts = detail.shorts || it.shorts || [];
        it.images = detail.images || [];
        it.flow_media = detail.flow_media || null;
        if (detail.visual) it.visual = detail.visual;
        if (detail.reusable_workflow !== undefined) it.reusable_workflow = detail.reusable_workflow;
        if (detail.docs_url !== undefined) it.docs_url = detail.docs_url;
        if (detail.notebook !== undefined) it.notebook = detail.notebook;
        it.cost_note = detail.cost_note || "";
        it._detailLoaded = true;
        return it;
      })
      .catch((err) => { it._detailPromise = null; throw err; });
    return it._detailPromise;
  }

  let idlePrefetchDone = false;
  function scheduleIdlePrefetch() {
    if (idlePrefetchDone || !state.data || !Array.isArray(state.data.items)) return;
    idlePrefetchDone = true;
    const top3 = state.data.items.slice().sort((a, b) => b.run_number - a.run_number).slice(0, 3);
    const run = async () => {
      ensureExtraBundle();
      for (const it of top3) {
        if (!navigator.onLine) break;
        try { await prefetchDetail(it.run_number); } catch (_) {}
      }
    };
    if ("requestIdleCallback" in window) requestIdleCallback(() => run(), { timeout: 1800 });
    else setTimeout(run, 650);
  }

  async function openDetail(runNum, pushHash) {
    const items = (state.data && state.data.items) || [];
    const it = items.find((x) => Number(x.run_number) === Number(runNum));
    if (!it) return;

    const seq = ++state.detailSeq;
    state.currentRun = it.run_number;
    if (pushHash !== false) {
      const targetHash = `#r${String(it.run_number).padStart(2, "0")}`;
      if (location.hash !== targetHash) history.pushState(null, "", targetHash);
    }

    setScrollLock(false);
    document.body.classList.add("in-detail-view");
    els.listView.classList.add("hidden");
    if (els.sparkView) els.sparkView.classList.add("hidden");
    els.triageView.classList.add("hidden");
    els.bottomNav.classList.add("hidden");
    els.detailView.classList.remove("hidden");
    els.detailDock.classList.remove("hidden");
    window.scrollTo({ top: 0, behavior: "instant" });

    if (it.has_detail && !it._detailLoaded) prefetchDetail(it.run_number);
    if (!window.SBoxOfflineDetail || !window.SBoxStudy) {
      els.detailView.innerHTML = '<div class="skeleton-block"></div>';
      await ensureExtraBundle();
      if (seq !== state.detailSeq) return;
    }

    const v = it.visual || {};
    document.title = `${String(v.short_title || it.topic || "第 " + it.run_number + " 期")} - 灵感盒`;
    const pillar = PILLAR_LABEL[v.pillar] || "精选";
    const sInfo = SLOT_ACTION[it.slot] || { label: "读物" };
    const sorted = items.slice().sort((a, b) => a.run_number - b.run_number);
    const pos = sorted.findIndex((x) => x.run_number === it.run_number);
    const prevRun = pos > 0 ? sorted[pos - 1].run_number : null;
    const nextRun = pos < sorted.length - 1 ? sorted[pos + 1].run_number : null;
    const actions = Array.isArray(v.for_you) && v.for_you.length ? v.for_you : (it.summary ? [it.summary] : []);
    const visualHtml = window.SBoxCharts.renderFull(v);
    const mediaFirst = Boolean(it.video || it.audio || it.prototype || (Array.isArray(it.audio_clips) && it.audio_clips.length) || (Array.isArray(it.shorts) && it.shorts.length));
    const forYouHtml = actions.length ? `<section class="for-you-card"><h2 class="for-you-title">${icon("target", 15)} 这期能帮你做什么</h2><ol class="for-you-list">${actions.map((line, i) => `<li><span class="fy-num mono">${i + 1}</span><span>${esc(line)}</span></li>`).join("")}</ol></section>` : "";
    const workflowHtml = H.buildWorkflowHtml(it);
    const visualBlock = visualHtml ? `<section class="visual-panel">${visualHtml}</section>` : "";
    const backLabel = state.nav === "triage" ? "返回划卡" : state.nav === "starred" ? "返回精选" : state.nav === "spark" ? "返回碰撞" : "返回画廊";

    const needsDetail = Boolean(it.has_detail && !it._detailLoaded && it.markdown === undefined);

    els.detailView.innerHTML = `
      <nav class="detail-nav">
        <button type="button" class="nav-link" id="back-btn">${icon("back", 16)} ${backLabel}</button>
        <div class="detail-pager">
          ${prevRun ? `<button type="button" class="nav-link" data-jump="${prevRun}">上一期</button>` : ""}
          ${nextRun ? `<button type="button" class="nav-link" data-jump="${nextRun}">下一期</button>` : ""}
          <button type="button" class="icon-btn detail-offline-btn" id="detail-offline-btn" title="离线保存本期" aria-label="离线保存本期"></button>
          ${canShareNow() ? `<button type="button" class="icon-btn detail-share-btn" id="detail-share-btn" title="分享本期海报与链接" aria-label="分享本期">${icon("share", 17)}</button>` : ""}
        </div>
      </nav>
      <header class="detail-header">
        <div class="detail-kicker"><strong>${esc(pillar)}</strong><span>·</span><span>${esc(sInfo.label)}</span><span>·</span><span class="mono">第 ${it.run_number} 期</span></div>
        <h1 class="detail-title">${esc(it.topic)}</h1>
      </header>
      ${mediaFirst ? '<div id="media-mount"></div>' + forYouHtml + '<div id="challenge-mount"></div>' + visualBlock : forYouHtml + '<div id="challenge-mount"></div>' + visualBlock + '<div id="media-mount"></div>'}
      <details class="more-media-details" id="more-media-box">
        <summary><span>导图、PPT 与小测验</span><span class="full-read-hint" data-more-hint>展开</span></summary>
        <div class="more-media-body" id="more-media-body"></div>
      </details>
      <details class="full-read-details" id="full-read-box">
        <summary><span>完整深度文字版（约 ${it.read_minutes || 4} 分钟）</span><span class="full-read-hint">展开阅读</span></summary>
        <div class="full-read-body" id="full-read-body">${needsDetail ? '<p class="fb-sub">正在加载完整正文...</p>' : `<div class="prose">${renderMarkdown(cleanArticleMarkdown(it.markdown || ""))}</div>`}</div>
      </details>
      <div id="appendix-mount" class="appendix-box"></div>
    `;

    renderDetailDock(it);
    if (window.SBoxOfflineDetail) {
      window.SBoxOfflineDetail.recordLastRun(it.run_number);
      window.SBoxOfflineDetail.bindOfflineButton(els.detailView.querySelector("#detail-offline-btn"), it, showToast);
      window.SBoxOfflineDetail.bindDetailSwipe(els.detailView, { prevRun, nextRun, onJump: (rn) => openDetail(rn, true) });
    }
    if (state.role === "guest") {
      sendGuestSignal(it.run_number, "view").then((res) => {
        if (res && res.ok && seq === state.detailSeq) renderGuestDetailDock(it, res);
      });
    }
    const detailShareBtn = els.detailView.querySelector("#detail-share-btn");
    if (detailShareBtn) detailShareBtn.addEventListener("click", () => openEpisodeShare(it, ""));
    if (window.SBoxSpark) {
      window.SBoxSpark.mountDetailChallenge(els.detailView.querySelector("#challenge-mount"), it);
    }
    const moreDetails = els.detailView.querySelector("#more-media-box");
    if (moreDetails) {
      moreDetails.addEventListener("toggle", () => {
        const h = moreDetails.querySelector("[data-more-hint]");
        if (h) h.textContent = moreDetails.open ? "收起" : "展开";
        if (!moreDetails.open && H.keepCollapsedDetailsInView) H.keepCollapsedDetailsInView(moreDetails);
      });
    }
    const fullDetails = els.detailView.querySelector("#full-read-box");
    fullDetails.addEventListener("toggle", () => {
      fullDetails.querySelector(".full-read-hint").textContent = fullDetails.open ? "收起" : "展开阅读";
      if (!fullDetails.open && H.keepCollapsedDetailsInView) H.keepCollapsedDetailsInView(fullDetails);
    });
    els.detailView.querySelector("#back-btn").addEventListener("click", () => setNav(state.nav));
    els.detailView.querySelectorAll("[data-jump]").forEach((btn) => btn.addEventListener("click", () => openDetail(Number(btn.dataset.jump))));

    if (window.SBoxOfflineDetail) {
      await window.SBoxOfflineDetail.mountDetailContent(els.detailView, it, {
        H, api, state, seq, needsDetail, prefetchDetail, workflowHtml,
        canShare: canShareNow(), showToast, openDetail, renderMarkdown,
        cleanArticleMarkdown, buildFlashcardsCard, buildQuizCard,
      });
    }
  }

  function syncRouteFromHash() {
    const m = location.hash.match(/^#r(\d+)(?:-(audio|video))?$/i);
    if (m && state.data) {
      const targetRun = Number(m[1]);
      const focusPart = (m[2] || "").toLowerCase();
      const scrollFocus = () => {
        if (focusPart === "audio") {
          const ac = document.getElementById("audio-card");
          if (ac) { ac.scrollIntoView({ behavior: "smooth", block: "center" }); ac.style.boxShadow = "0 0 0 2px var(--accent)"; setTimeout(() => { ac.style.boxShadow = ""; }, 2200); }
        }
      };
      if (state.currentRun !== targetRun) openDetail(targetRun, false).then(scrollFocus);
      else scrollFocus();
    } else if (state.currentRun !== null) {
      setNav(state.nav);
    }
  }

  function syncRoleUI(data) {
    const isGuest = (data && data.role) === "guest";
    state.role = isGuest ? "guest" : "owner";
    state.shareEnabled = Boolean(!isGuest && data && data.share_enabled);
    document.body.classList.toggle("guest-mode", isGuest);
    if (els.starmapBtn) els.starmapBtn.classList.toggle("hidden", isGuest);
    if (els.anthologyBtn) {
      els.anthologyBtn.classList.remove("hidden");
      const aLbl = els.anthologyBtn.querySelector("span:last-child");
      if (aLbl) aLbl.textContent = isGuest ? "合集与金句短片" : "合集总览";
    }
    if (els.gpulabBtn) els.gpulabBtn.classList.toggle("hidden", isGuest);
    const meta = (data && data.meta) || {};
    const mnb = !isGuest ? meta.master_notebook : null;
    if (els.midtermBtn) els.midtermBtn.classList.add("hidden");
    if (els.masterNbBtn) {
      const hasNb = Boolean(mnb && mnb.url);
      els.masterNbBtn.classList.toggle("hidden", !hasNb);
      if (hasNb) els.masterNbBtn.href = mnb.url;
    }
    if (els.moreSep1) els.moreSep1.classList.remove("hidden");
    if (els.askBtn) {
      els.askBtn.classList.remove("hidden");
      const lbl = isGuest ? "问灵感盒" : "问我的笔记";
      els.askBtn.title = lbl;
      els.askBtn.setAttribute("aria-label", lbl);
    }
    if (els.sparkAddBtn) els.sparkAddBtn.classList.toggle("hidden", isGuest);
    if (els.rssBtn) {
      const rssOn = Boolean(data && data.rss_enabled);
      els.rssBtn.classList.toggle("hidden", !rssOn);
      const rLbl = els.rssBtn.querySelector("span:last-child");
      if (rLbl) rLbl.textContent = isGuest ? "订阅整套播客" : "私人播客订阅";
    }
    if (els.shortcutBtn) els.shortcutBtn.classList.toggle("hidden", isGuest);
    if (els.shareBtn) els.shareBtn.classList.toggle("hidden", !state.shareEnabled);
    if (window.SBoxSpark) window.SBoxSpark.configure({ isGuest });
    if (window.SBoxPlayer && window.SBoxPlayer.setRole) window.SBoxPlayer.setRole(state.role);
    els.bottomNav.classList.toggle("guest-cols", isGuest);
    els.bottomNav.querySelectorAll('.bnav-btn[data-nav="triage"], .bnav-btn[data-nav="starred"]').forEach((b) => b.classList.toggle("hidden", isGuest));
    if (els.sparkBadge && isGuest) els.sparkBadge.classList.add("hidden");
    if (state.currentRun === null) els.bottomNav.classList.remove("hidden");
  }

  let extraBundlePromise = null;
  let sparkInitialized = false;
  function initSparkModule() {
    if (sparkInitialized || !window.SBoxSpark) return;
    sparkInitialized = true;
    window.SBoxSpark.configure({
      api,
      isGuest: state.role === "guest",
      onOpenDetail: (rn) => openDetail(rn, true),
      onGoSpark: (o) => setNav("spark", o),
      onToast: showToast,
      onInboxCount: (n) => {
        if (!els.sparkBadge) return;
        els.sparkBadge.textContent = String(n || 0);
        els.sparkBadge.classList.toggle("hidden", !n);
      },
    });
    window.SBoxSpark.bindCaptureSheet();
  }
  function ensureExtraBundle() {
    const extraCss = document.getElementById("sbox-extra-css");
    if (extraCss && extraCss.media !== "all") extraCss.media = "all";
    if (window.SBoxSpark && window.SBoxOfflineDetail && window.SBoxStudy) {
      initSparkModule();
      return Promise.resolve(true);
    }
    if (extraBundlePromise) return extraBundlePromise;
    const coreTag = document.querySelector("script[data-extra-js]");
    const extraSrc = coreTag ? coreTag.getAttribute("data-extra-js") : "";
    if (!extraSrc) {
      initSparkModule();
      return Promise.resolve(true);
    }
    extraBundlePromise = new Promise((resolve) => {
      const s = document.createElement("script");
      s.src = extraSrc;
      s.async = true;
      s.onload = () => { initSparkModule(); resolve(true); };
      s.onerror = () => { extraBundlePromise = null; resolve(false); };
      document.head.appendChild(s);
    });
    return extraBundlePromise;
  }
  initSparkModule();

  function applyBoxData(data, opts) {
    state.data = data;
    syncRoleUI(data);
    if (window.SBoxPlayer) {
      window.SBoxPlayer.configure({
        onNavigateRun: (rn) => openDetail(rn, true),
        onToast: showToast,
        onShareEpisode: (rn, focus) => {
          const hit = ((state.data && state.data.items) || []).find((x) => Number(x.run_number) === Number(rn));
          if (hit) openEpisodeShare(hit, focus || "audio");
        },
        onPlayAudio: (rn) => sendGuestSignal(rn, "play_audio"),
      });
      window.SBoxPlayer.setQueue(data.items || [], data.meta && data.meta.midterm);
    }
    if (!opts || opts.cache !== false) saveBoxCache(data);
    showApp();
    updateBadges();
    if (state.nav === "triage" && state.role !== "guest") setNav("triage");
    else if (state.nav === "spark") setNav("spark");
    else { state.nav = state.role === "guest" ? "gallery" : state.nav; renderTabs(); renderFeed(); }
    syncRouteFromHash();
    if (!opts || opts.cache !== false) scheduleIdlePrefetch();
  }

  async function loadBox(quiet, bootPromise) {
    if (!quiet && !els.shell.classList.contains("hidden") && !state.data) {
      els.heroSlot.innerHTML = '<div class="skeleton-block"></div>';
      els.feedStream.innerHTML = '<div class="skeleton-block"></div>';
    }
    els.refreshBtn.classList.add("spinning");
    try {
      const res = (bootPromise ? await bootPromise : null) || await fetch("api/box", { credentials: "same-origin" });
      if (res.status === 401) { clearBoxCache(); state.data = null; showGate(); return; }
      if (res.status === 304) { if (quiet) showToast("已是最新内容"); return; }
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      const prevSig = state.data && state.data.meta ? `${state.data.meta.updated_at}:${(state.data.items || []).length}` : "";
      const nextSig = data && data.meta ? `${data.meta.updated_at}:${(data.items || []).length}` : "";
      if (!state.data || state.data._partial || prevSig !== nextSig || quiet) applyBoxData(data);
      else saveBoxCache(data);
      if (quiet) showToast(`已同步，共 ${(state.data.items || []).length} 期`);
    } catch (err) {
      if (err.message !== "auth_required" && !state.data) {
        showApp();
        els.heroSlot.innerHTML = "";
        els.feedStream.innerHTML = '<div class="empty-box">加载失败，请点右上角刷新。</div>';
      }
    } finally { els.refreshBtn.classList.remove("spinning"); }
  }

  window.addEventListener("message", (ev) => {
    if (!ev.data || ev.data.type !== "sbox-proto-height") return;
    const frame = document.getElementById("proto-iframe");
    const h = Number(ev.data.height);
    if (frame && h >= 260 && h <= 4000) frame.style.height = h + "px";
  });

  els.gateForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    els.gateError.classList.add("hidden");
    const prevLabel = els.gateSubmit.textContent;
    els.gateSubmit.disabled = true;
    els.gateSubmit.textContent = "验证中...";
    try {
      const res = await fetch("api/login", { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ passcode: els.passInput.value, with_box: true }) });
      const j = await res.json();
      if (!res.ok) { els.gateError.textContent = j.error || "口令不正确"; els.gateError.classList.remove("hidden"); return; }
      els.passInput.value = "";
      if (j.box) applyBoxData(j.box);
      else await loadBox(false);
    } catch (_) { els.gateError.textContent = "网络连接失败，请稍后重试"; els.gateError.classList.remove("hidden"); }
    finally { els.gateSubmit.disabled = false; els.gateSubmit.textContent = prevLabel; }
  });

  els.brandBtn.addEventListener("click", () => { state.filter = "ALL"; setNav("gallery"); });
  document.querySelectorAll(".bnav-btn[data-nav]").forEach((btn) => btn.addEventListener("click", () => setNav(btn.dataset.nav)));
  els.refreshBtn.addEventListener("click", () => loadBox(true));
  els.themeBtn.addEventListener("click", () => {
    state.theme = state.theme === "dark" ? "light" : "dark";
    if (state.theme === "dark") document.documentElement.setAttribute("data-theme", "dark");
    else document.documentElement.removeAttribute("data-theme");
    try { localStorage.setItem("sbox_theme", state.theme); } catch (_) {}
    syncThemeIcon();
    const frame = document.getElementById("proto-iframe");
    if (frame) frame.src = frame.src.replace(/theme=(light|dark)/, `theme=${state.theme}`);
  });
  els.logoutBtn.addEventListener("click", async () => { await fetch("api/logout", { method: "POST", credentials: "same-origin" }); clearBoxCache(); state.data = null; state.shareTokenCache = ""; showGate(); });

  if (els.rssBtn) {
    els.rssBtn.addEventListener("click", () => {
      if (window.SBoxPlayer) window.SBoxPlayer.openRssSheet(api, copyText, showToast, state.role);
    });
  }
  if (els.shareBtn) {
    els.shareBtn.addEventListener("click", async () => {
      try {
        if (state.currentRun && state.data) {
          const curIt = (state.data.items || []).find((x) => Number(x.run_number) === Number(state.currentRun));
          if (curIt) { await openEpisodeShare(curIt, ""); return; }
        }
        const tok = await getShareToken();
        if (!tok) { showToast("分享功能未开启"); return; }
        const base = `${location.origin}${location.pathname}`;
        const url = `${base}#share=${encodeURIComponent(tok)}`;
        await copyText(url);
        showToast("已复制全库只读分享链接");
      } catch (err) {
        if (err.message !== "auth_required") showToast("复制失败，请重试");
      }
    });
  }

  let searchTimer = null;
  function setSearchOpen(open) {
    if (!els.searchDrawer) return;
    els.searchDrawer.classList.toggle("hidden", !open);
    if (els.searchBtn) els.searchBtn.classList.toggle("active", open);
    if (open) {
      if (state.nav !== "gallery" || state.currentRun !== null) setNav("gallery");
      els.searchInput.focus();
    } else if (state.query) {
      state.query = "";
      state.remoteHits = null;
      els.searchInput.value = "";
      renderFeed();
    }
  }
  if (els.searchBtn) els.searchBtn.addEventListener("click", () => setSearchOpen(els.searchDrawer.classList.contains("hidden")));
  if (els.searchClear) els.searchClear.addEventListener("click", () => setSearchOpen(false));
  if (els.searchInput) {
    els.searchInput.addEventListener("input", () => {
      state.query = els.searchInput.value;
      state.remoteHits = null;
      if (state.nav !== "gallery" || state.currentRun !== null) setNav("gallery");
      else renderFeed();
      clearTimeout(searchTimer);
      const q = state.query.trim();
      if (!q) return;
      const mySeq = ++state.searchSeq;
      searchTimer = setTimeout(async () => {
        try {
          const r = await api(`api/search?q=${encodeURIComponent(q)}`);
          const j = await r.json();
          if (mySeq !== state.searchSeq) return;
          state.remoteHits = Array.isArray(j.hits) ? j.hits : [];
          renderFeed();
        } catch (_) {}
      }, 180);
    });
  }
  window.addEventListener("keydown", (ev) => {
    if (els.shell.classList.contains("hidden")) return;
    const inField = ev.target && ["INPUT", "TEXTAREA"].includes(ev.target.tagName);
    if ((ev.key === "/" && !inField) || ((ev.metaKey || ev.ctrlKey) && ev.key.toLowerCase() === "k")) {
      ev.preventDefault(); setSearchOpen(true);
    } else if (ev.key === "Escape") {
      if (els.searchDrawer && !els.searchDrawer.classList.contains("hidden")) setSearchOpen(false);
      setMoreOpen(false);
      if (window.SBoxSpark) window.SBoxSpark.closeCaptureSheet();
      if (window.SBoxAiAssist) window.SBoxAiAssist.closeSheet();
    }
  });

  els.slotTabs.addEventListener("click", (ev) => {
    const btn = ev.target.closest("button[data-filter]");
    if (!btn) return;
    state.filter = btn.dataset.filter;
    renderTabs();
    renderFeed();
  });

  function handleGalleryClick(ev) {
    const playEl = ev.target.closest("button[data-play-run]");
    if (playEl && window.SBoxPlayer) {
      ev.stopPropagation();
      window.SBoxPlayer.playRun(Number(playEl.dataset.playRun));
      return;
    }
    const qt = ev.target.closest("button[data-qt]");
    if (qt && state.data) {
      ev.stopPropagation();
      const runNum = Number(qt.dataset.run);
      const item = (state.data.items || []).find((x) => Number(x.run_number) === runNum);
      if (!item) return;
      const act = qt.dataset.qt;
      const cur = (item.feedback && item.feedback.rating) || "";
      const next = act === "restore" ? "" : (cur === act ? "" : act);
      const cardEl = qt.closest(".vcard, .hero-card");
      if (next === "dismiss" && cardEl) {
        cardEl.classList.add("leaving");
        saveFeedback(item, next).then(() => setTimeout(() => { renderTabs(); renderFeed(); }, 200));
      } else {
        saveFeedback(item, next).then(() => { renderTabs(); renderFeed(); });
      }
      return;
    }
    const card = ev.target.closest("[data-run]");
    if (card) openDetail(Number(card.dataset.run), true);
  }
  els.heroSlot.addEventListener("click", handleGalleryClick);
  els.feedStream.addEventListener("click", handleGalleryClick);
  function handlePrefetch(ev) {
    const card = ev.target.closest("[data-run]");
    if (card) {
      ensureExtraBundle();
      prefetchDetail(Number(card.dataset.run));
    }
  }
  els.heroSlot.addEventListener("pointerenter", handlePrefetch, true);
  els.feedStream.addEventListener("pointerenter", handlePrefetch, true);
  els.heroSlot.addEventListener("touchstart", handlePrefetch, { passive: true, capture: true });
  els.feedStream.addEventListener("touchstart", handlePrefetch, { passive: true, capture: true });

  window.addEventListener("popstate", syncRouteFromHash);
  window.addEventListener("hashchange", syncRouteFromHash);

  async function loginWithShare(shareToken) {
    try {
      const res = await fetch("api/login", { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ share_token: shareToken, with_box: true }) });
      const j = await res.json();
      if (!res.ok) {
        clearBoxCache();
        showGate();
        els.gateError.textContent = j.error || "分享链接已失效";
        els.gateError.classList.remove("hidden");
        return;
      }
      if (j.box) applyBoxData(j.box);
      else await loadBox(false);
    } catch (_) {
      showGate();
      els.gateError.textContent = "网络连接失败，请稍后重试";
      els.gateError.classList.remove("hidden");
    }
  }

  const shareFromHash = H.extractShareFromHash();
  if (shareFromHash) {
    loginWithShare(shareFromHash);
  } else {
    const cachedBox = readBoxCache();
    if (cachedBox) applyBoxData(cachedBox, { cache: false });
    const bootP = window.__sboxBoot || null;
    window.__sboxBoot = null;
    loadBox(false, bootP);
  }
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("sw.js", { scope: "./" }).catch(() => {});
    });
  }
  window.addEventListener("offline", () => showToast("当前离线 · 已缓存内容可继续浏览"));
  window.addEventListener("online", () => { if (state.data) loadBox(true); });
})();
