/* Inspiration Box V4: 0ms IDB+Boot Instant Paint, Delta Sync, <16ms Detail Open, 0ms Gallery Return & Optimistic UI. */
(function () {
  const H = window.SBoxHelpers;
  const Cache = window.SBoxCache;
  const PF = window.SBoxPrefetch;
  const { PILLAR_LABEL, SLOT_ACTION, icon, esc, copyText } = H;

  const cleanArticleMarkdown = (md) => (window.SBoxStudy ? window.SBoxStudy.cleanArticleMarkdown(md) : String(md || ""));
  const renderMarkdown = (md) => (window.SBoxStudy ? window.SBoxStudy.renderMarkdown(md, esc) : `<pre>${esc(md || "")}</pre>`);

  const state = {
    data: null, itemByRun: new Map(), sortedItems: [], role: "owner", shareEnabled: false, shareTokenCache: "",
    nav: "gallery", filter: "ALL", query: "", remoteHits: null, searchSeq: 0, currentRun: null, detailSeq: 0,
    noteTargetItem: null, listScrollY: 0, feedKey: "", feedDataRev: 0, lastResultSig: "", dailyData: null,
    theme: document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light",
  };

  function rebuildRunIndex() {
    const items = (state.data && Array.isArray(state.data.items)) ? state.data.items : [];
    state.itemByRun.clear();
    for (let i = 0; i < items.length; i++) state.itemByRun.set(Number(items[i].run_number), items[i]);
    state.sortedItems = items.slice().sort((a, b) => Number(b.run_number || 0) - Number(a.run_number || 0));
  }

  function clearBoxCache() {
    if (Cache) Cache.clearPrivate();
    if (window.SBoxOfflineDetail) window.SBoxOfflineDetail.clearOfflineMeta();
    if (window.SBoxPlayer && window.SBoxPlayer.clearRssCache) window.SBoxPlayer.clearRssCache();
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

  if (typeof ResizeObserver !== "undefined") {
    const tb = document.querySelector(".topbar");
    if (tb) {
      new ResizeObserver((entries) => {
        const h = entries[0] && entries[0].contentRect ? Math.round(entries[0].contentRect.height) : 0;
        if (h > 0) document.documentElement.style.setProperty("--topbar-h", `${h}px`);
      }).observe(tb);
    }
  }

  function setMoreOpen(open) {
    if (!els.moreMenu || !els.moreBtn) return;
    els.moreMenu.classList.toggle("hidden", !open);
    els.moreBtn.classList.toggle("active", open);
    els.moreBtn.setAttribute("aria-expanded", open ? "true" : "false");
  }
  if (els.moreBtn) els.moreBtn.addEventListener("click", (ev) => { ev.stopPropagation(); setMoreOpen(els.moreMenu.classList.contains("hidden")); });
  if (els.moreMenu) els.moreMenu.addEventListener("click", () => setMoreOpen(false));
  document.addEventListener("click", (ev) => { if (els.moreMenu && !els.moreMenu.classList.contains("hidden") && !ev.target.closest(".more-wrap")) setMoreOpen(false); });
  if (els.sparkAddBtn) els.sparkAddBtn.addEventListener("click", () => ensureExtraBundle().then(() => window.SBoxSpark && window.SBoxSpark.openCaptureSheet()));

  let toastTimer = null;
  let undoHandler = null;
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
    const bootOnly = Boolean(state.data && (state.data._bootOnly || state.data._partial));
    const total = bootOnly && Number.isFinite(state.data.total_count) ? state.data.total_count : all.length;
    let pending = 0, starred = 0;
    if (bootOnly && Number.isFinite(state.data.pending_count) && Number.isFinite(state.data.starred_count)) {
      pending = state.data.pending_count;
      starred = state.data.starred_count;
    } else {
      for (let i = 0; i < all.length; i++) {
        const r = (all[i].feedback && all[i].feedback.rating) || "";
        if (!r) pending++;
        else if (r === "spark" || r === "deep") starred++;
      }
    }
    els.topCount.textContent = `${total} 期`;
    els.triageBadge.textContent = String(pending);
    els.triageBadge.classList.toggle("hidden", pending === 0);
    els.starredBadge.textContent = String(starred);
    els.starredBadge.classList.toggle("hidden", starred === 0);
  }

  function syncCardRatingDom(runNum, rating) {
    document.querySelectorAll(`[data-run="${runNum}"] button[data-qt]`).forEach((btn) => {
      const act = btn.dataset.qt;
      if (act === "spark" || act === "deep") btn.classList.toggle("active", rating === act);
    });
  }

  async function saveFeedback(item, nextRating, nextNote, opts) {
    const prevRating = (item.feedback && item.feedback.rating) || "";
    const prevNote = (item.feedback && item.feedback.note) || "";
    const note = nextNote !== undefined ? nextNote : prevNote;
    item.feedback = { run_number: item.run_number, rating: nextRating, note, updated_at: "just_now" };
    state.feedDataRev++;
    updateBadges();
    syncCardRatingDom(item.run_number, nextRating);
    if (Cache && state.data && !state.data._bootOnly) Cache.saveBox(state.data);

    if (!opts || !opts.silentToast) {
      if (nextRating === "dismiss") {
        showToast(`已移出第 ${item.run_number} 期`, () => {
          saveFeedback(item, prevRating, note, { silentToast: true }).then(() => {
            if (state.currentRun === item.run_number) renderDetailDock(item);
            else { state.feedKey = ""; renderTabs(); renderFeed(true); }
          });
        });
      } else if (nextRating === "spark") showToast("已标为喜欢");
      else if (nextRating === "deep") showToast("已记下要深挖");
      else if (prevRating === "dismiss") showToast(`已把第 ${item.run_number} 期放回画廊`);
      else if (nextNote !== undefined) showToast("想法已记下");
      else showToast("已取消标记");
    }

    try {
      const res = await api("api/feedback", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ run_number: item.run_number, rating: nextRating, note }),
      });
      const j = await res.json();
      if (j.ok) {
        item.feedback = j.feedback;
        if (j.deep_job && state.data) {
          state.data.deep_jobs = state.data.deep_jobs || {};
          state.data.deep_jobs[String(item.run_number)] = j.deep_job;
        }
        if (Cache && state.data && !state.data._bootOnly) Cache.saveBox(state.data);
      }
    } catch (err) {
      if (err.message !== "auth_required") {
        item.feedback = { run_number: item.run_number, rating: prevRating, note: prevNote, updated_at: "" };
        updateBadges();
        syncCardRatingDom(item.run_number, prevRating);
        showToast("保存失败，请重试");
      }
    }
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
  els.sheetSave.addEventListener("click", () => {
    const it = state.noteTargetItem;
    if (!it) return;
    saveFeedback(it, (it.feedback && it.feedback.rating) || "", els.sheetInput.value.trim());
    if (state.currentRun === it.run_number) renderDetailDock(it);
    closeNoteSheet();
  });

  function renderTabs() { els.slotTabs.innerHTML = H.buildTabsHtml(state); }
  function syncRoleUI(data) { H.syncRoleUI(data, state, els); }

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
    if (f === "interactive") return Boolean(it.prototype || it.canvas || it.has_canvas || it.quiz || it.has_quiz || it.flashcards || it.has_flashcards);
    return ((it.visual && it.visual.pillar) || "ai") === f;
  }

  function renderHero(latest) {
    if (!latest || state.nav !== "gallery" || state.filter !== "ALL") { els.heroSlot.innerHTML = ""; return; }
    els.heroSlot.innerHTML = H.buildHeroHtml(latest, state);
  }

  function renderDailyPreviewSlot(forceRefresh) {
    if (!els.dailyStripSlot) return;
    const show = !state.query.trim() && state.nav === "gallery" && state.filter === "ALL" && state.role !== "guest";
    if (!show) { els.dailyStripSlot.innerHTML = ""; return; }
    if (state.dailyData && !forceRefresh) {
      els.dailyStripSlot.innerHTML = H.buildDailyStripHtml(state.dailyData);
      if (state.dailyData.inbox_count && els.sparkBadge) {
        els.sparkBadge.textContent = String(state.dailyData.inbox_count);
        els.sparkBadge.classList.remove("hidden");
      }
      return;
    }
    const mountViaSpark = () => {
      ensureExtraBundle().then(() => {
        if (window.SBoxSpark && state.nav === "gallery" && state.filter === "ALL" && !state.query.trim() && state.currentRun === null) {
          window.SBoxSpark.mountDailyStrip(els.dailyStripSlot, Boolean(forceRefresh));
        }
      });
    };
    if (forceRefresh) { mountViaSpark(); return; }
    if (typeof requestIdleCallback === "function") requestIdleCallback(mountViaSpark, { timeout: 1400 });
    else setTimeout(mountViaSpark, 300);
  }

  if (els.dailyStripSlot) {
    els.dailyStripSlot.addEventListener("click", (ev) => {
      if (window.SBoxSpark && els.dailyStripSlot.dataset.sparkBound === "1") return;
      if (ev.target.closest("[data-daily-shuffle]")) { renderDailyPreviewSlot(true); return; }
      const actBtn = ev.target.closest("[data-daily-act]");
      if (!actBtn) return;
      const act = actBtn.dataset.dailyAct;
      ensureExtraBundle().then(() => {
        if (!window.SBoxSpark) return;
        if (state.dailyData && window.SBoxSpark.seedDaily) window.SBoxSpark.seedDaily(state.dailyData);
        if (act === "collide") setNav("spark", { autoIgnite: true, fromDaily: true });
        else if (act === "island") setNav("spark", { mode: "island", reload: true });
      });
    });
  }

  const computeFeedKey = () => `${state.nav}|${state.filter}|${state.query.trim()}|${state.feedDataRev}`;
  const feedCtrl = H.createFeedStream({ els, state, PF, api, matchFilter, computeFeedKey });

  function renderFeed(force) {
    const all = state.sortedItems;
    updateBadges();
    const q = state.query.trim();
    if (!q && (state.filter === "aihot" || state.filter === "capsules")) {
      feedCtrl.reset();
      if (els.dailyStripSlot) els.dailyStripSlot.innerHTML = "";
      els.heroSlot.innerHTML = "";
      state.feedKey = "";
      const isHot = state.filter === "aihot";
      const mod = isHot ? window.SBoxRadar : window.SBoxSpark;
      if (mod) {
        if (isHot) mod.mount(els.feedStream, { role: state.role });
        else mod.mountCapsules(els.feedStream);
      } else {
        els.feedStream.innerHTML = '<div class="skeleton-block"></div>';
        ensureExtraBundle().then(() => { if (state.filter === (isHot ? "aihot" : "capsules") && !state.query.trim()) renderFeed(true); });
      }
      return;
    }
    if (window.SBoxSpark) window.SBoxSpark.stopClipAudio();
    const hitMap = new Map((state.remoteHits || []).map((h) => [Number(h.run_number), h]));
    let visible;
    if (q) {
      visible = all.filter((it) => (((it.feedback && it.feedback.rating) || "") !== "dismiss" || state.filter === "dismissed") && (hitMap.has(Number(it.run_number)) || H.matchLocalQuery(it, q)));
      if (hitMap.size) visible.sort((a, b) => ((hitMap.get(b.run_number) && hitMap.get(b.run_number).score) || 0) - ((hitMap.get(a.run_number) && hitMap.get(a.run_number).score) || 0) || b.run_number - a.run_number);
      if (els.searchStat) { els.searchStat.textContent = `${visible.length} 条`; els.searchStat.classList.remove("hidden"); }
    } else {
      visible = all.filter(matchFilter);
      if (els.searchStat) els.searchStat.classList.add("hidden");
    }

    const resSig = `${state.nav}|${state.filter}|${q}|${visible.map((x) => x.run_number).join(",")}|${hitMap.size}`;
    if (!force && resSig === state.lastResultSig && els.feedStream.childElementCount > 0) {
      state.feedKey = computeFeedKey();
      return;
    }
    state.lastResultSig = resSig;

    if (!visible.length) {
      feedCtrl.reset();
      els.heroSlot.innerHTML = "";
      if (els.dailyStripSlot) els.dailyStripSlot.innerHTML = "";
      const msg = q ? `未找到「${esc(q)}」相关内容。`
        : state.nav === "starred" && state.filter !== "dismissed" ? "还没有精选卡片，点底部「划卡」右滑挑几张吧。"
        : state.filter === "dismissed" ? "回收站是空的。" : "这个方向暂时还没有内容。";
      els.feedStream.innerHTML = `<div class="empty-box">${msg}</div>`;
      state.feedKey = computeFeedKey();
      return;
    }

    const useHero = !q && state.nav === "gallery" && state.filter === "ALL";
    if (useHero) renderDailyPreviewSlot(false);
    else if (els.dailyStripSlot) els.dailyStripSlot.innerHTML = "";
    renderHero(useHero ? visible[0] : null);
    feedCtrl.renderProgressive(useHero ? visible.slice(1) : visible, q ? hitMap : null);
    state.feedKey = computeFeedKey();
  }

  function setNav(nav, opts) {
    if (state.role === "guest" && nav !== "gallery" && nav !== "spark") nav = "gallery";
    const comingFromDetail = state.currentRun !== null;
    const prevNav = state.nav;
    state.nav = nav;
    state.currentRun = null;
    document.title = "灵感盒";
    const allItems = (state.data && state.data.items) || [];
    const hasStarred = allItems.some((it) => ["spark", "deep"].includes((it.feedback && it.feedback.rating) || ""));
    if (nav === "starred" && prevNav !== "starred") state.filter = hasStarred ? "starred" : "capsules";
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
      if (window.SBoxSpark) window.SBoxSpark.mountSparkView(els.sparkView, opts || {});
      else {
        els.sparkView.innerHTML = '<div class="skeleton-block"></div>';
        ensureExtraBundle().then(() => { if (state.nav === "spark" && state.currentRun === null) setNav("spark", opts); });
      }
    } else {
      setScrollLock(false);
      els.triageView.classList.add("hidden");
      if (els.sparkView) els.sparkView.classList.add("hidden");
      els.listView.classList.remove("hidden");
      if (comingFromDetail && state.feedKey && state.feedKey === computeFeedKey() && els.feedStream.childElementCount > 0) {
        updateBadges();
        window.scrollTo({ top: state.listScrollY || 0, behavior: "instant" });
        return;
      }
      renderTabs();
      renderFeed(true);
      if (comingFromDetail && state.listScrollY > 0) window.scrollTo({ top: state.listScrollY, behavior: "instant" });
    }
  }

  function getGuestShareToken() {
    try { return (sessionStorage.getItem("sbox_guest_share_tok") || "").trim(); } catch (_) { return ""; }
  }
  const canShareNow = () => (state.role === "guest" ? Boolean(getGuestShareToken()) : Boolean(state.shareEnabled));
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
        method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ run_number: Number(runNumber), event: eventName }),
      });
      return r.ok ? await r.json() : null;
    } catch (_) { return null; }
  }
  async function openEpisodeShare(it, focus) {
    if (!it) return;
    await ensureExtraBundle();
    if (!window.SBoxShare) return;
    if (it.has_detail && !it._detailLoaded) { try { await prefetchDetail(it.run_number); } catch (_) {} }
    if (state.role === "guest") sendGuestSignal(it.run_number, "share");
    await window.SBoxShare.openShareSheet(it, { getShareToken, showToast, copyText, icon, focus: focus || "" });
  }

  function dockCtx(sigData) {
    return {
      isGuest: state.role === "guest", sigData, icon, canShareNow, openEpisodeShare, sendGuestSignal, showToast, openNoteSheet, saveFeedback,
      openAsk: (it) => ensureExtraBundle().then(() => window.SBoxAiAssist && window.SBoxAiAssist.openEpisodeAskSheet(it, { api, showToast, icon, esc })),
    };
  }
  function renderDetailDock(it) {
    if (window.SBoxOfflineDetail) window.SBoxOfflineDetail.renderDetailDock(els.detailDock, it, dockCtx());
  }

  const buildQuizCard = (quizData) => window.SBoxStudy.buildQuizCard(quizData, { esc, icon, api, isGuest: state.role === "guest" });
  const buildFlashcardsCard = (fcData, runNum, topic) => window.SBoxStudy.buildFlashcardsCard(fcData, runNum, { esc, icon, api, topic: topic || "", isGuest: state.role === "guest" });

  function prefetchDetail(runNum) {
    const it = state.itemByRun.get(Number(runNum));
    return (!it || !PF) ? Promise.resolve(it || null) : PF.prefetchDetail(it, api);
  }

  let idlePrefetchDone = false;
  function scheduleIdlePrefetch() {
    if (idlePrefetchDone || !state.sortedItems.length || (PF && PF.isConstrainedNetwork())) return;
    idlePrefetchDone = true;
    const topBatch = state.sortedItems.slice(0, 6);
    const run = () => {
      ensureExtraBundle();
      if (PF) PF.prefetchBatch(topBatch, api).catch(() => {});
    };
    if (typeof requestIdleCallback === "function") requestIdleCallback(run, { timeout: 1400 });
    else setTimeout(run, 450);
  }

  async function openDetail(runNum, pushHash) {
    const it = state.itemByRun.get(Number(runNum));
    if (!it) return;
    if (state.currentRun === null && !els.listView.classList.contains("hidden")) state.listScrollY = window.scrollY || 0;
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

    const needsDetail = Boolean(it.has_detail && !it._detailLoaded && it.markdown === undefined);
    if (needsDetail) prefetchDetail(it.run_number);

    const v = it.visual || {};
    document.title = `${String(v.short_title || it.topic || "第 " + it.run_number + " 期")} - 灵感盒`;
    const pos = state.sortedItems.findIndex((x) => Number(x.run_number) === Number(it.run_number));
    const prevIt = (pos >= 0 && pos < state.sortedItems.length - 1) ? state.sortedItems[pos + 1] : null;
    const nextIt = (pos > 0) ? state.sortedItems[pos - 1] : null;
    const prevRun = prevIt ? prevIt.run_number : null;
    const nextRun = nextIt ? nextIt.run_number : null;
    const backLabel = state.nav === "triage" ? "返回划卡" : state.nav === "starred" ? "返回精选" : state.nav === "spark" ? "返回碰撞" : "返回画廊";

    els.detailView.innerHTML = H.buildDetailShellHtml(it, { backLabel, prevRun, nextRun, canShare: canShareNow() });

    if (window.SBoxOfflineDetail) {
      await window.SBoxOfflineDetail.mountDetailPage(els.detailView, els.detailDock, it, {
        H, api, state, seq, needsDetail, prefetchDetail, ensureExtraBundle, PF,
        prevRun, nextRun, prevIt, nextIt, canShare: canShareNow(), dockCtx,
        sendGuestSignal, openEpisodeShare, onBack: () => setNav(state.nav),
        showToast, openDetail, renderMarkdown, cleanArticleMarkdown, buildFlashcardsCard, buildQuizCard,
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

  let extraBundlePromise = null;
  let sparkInitialized = false;
  function initSparkModule() {
    if (sparkInitialized || !window.SBoxSpark) return;
    sparkInitialized = true;
    window.SBoxSpark.configure({
      api, isGuest: state.role === "guest",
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
    if (window.SBoxSpark && window.SBoxStudy && window.SBoxSlides) { initSparkModule(); return Promise.resolve(true); }
    if (extraBundlePromise) return extraBundlePromise;
    const coreTag = document.querySelector("script[data-extra-js]");
    const extraSrc = coreTag ? coreTag.getAttribute("data-extra-js") : "";
    if (!extraSrc) { initSparkModule(); return Promise.resolve(true); }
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

  function applyDeltaUpdate(delta) {
    if (!state.data || state.data._bootOnly) return false;
    state.data.version = delta.version || state.data.version;
    state.data.manifest_ver = delta.manifest_ver || state.data.manifest_ver;
    if (delta.deep_jobs) state.data.deep_jobs = delta.deep_jobs;
    const fbMap = (delta.feedback && typeof delta.feedback === "object") ? delta.feedback : {};
    let listChanged = false;
    for (const it of state.data.items) {
      const nextFb = fbMap[String(it.run_number)] || { run_number: it.run_number, rating: "", note: "", updated_at: "" };
      const prevR = (it.feedback && it.feedback.rating) || "";
      const nextR = nextFb.rating || "";
      if (prevR !== nextR || ((it.feedback && it.feedback.note) || "") !== (nextFb.note || "")) {
        it.feedback = nextFb;
        syncCardRatingDom(it.run_number, nextR);
        if ((prevR === "dismiss") !== (nextR === "dismiss") || state.nav === "starred") listChanged = true;
      }
    }
    state.feedDataRev++;
    updateBadges();
    if (Cache) Cache.saveBox(state.data);
    if (listChanged && state.currentRun === null && (state.nav === "gallery" || state.nav === "starred")) {
      renderTabs();
      renderFeed(true);
    }
    return true;
  }

  function applyBoxData(data, opts) {
    const prevByRun = state.itemByRun;
    if (prevByRun.size && Array.isArray(data.items)) {
      for (let i = 0; i < data.items.length; i++) {
        const it = data.items[i];
        const old = prevByRun.get(Number(it.run_number));
        if (old && old._detailLoaded && (!it.detail_ver || !old.detail_ver || old.detail_ver === it.detail_ver)) {
          if (PF) PF.mergeDetailIntoItem(it, old);
        }
      }
    }
    state.data = data;
    state.feedDataRev++;
    if (data.daily_preview) state.dailyData = data.daily_preview;
    rebuildRunIndex();
    syncRoleUI(data);
    if (window.SBoxPlayer) {
      window.SBoxPlayer.configure({
        onNavigateRun: (rn) => openDetail(rn, true),
        onToast: showToast,
        onShareEpisode: (rn, focus) => { const hit = state.itemByRun.get(Number(rn)); if (hit) openEpisodeShare(hit, focus || "audio"); },
        onPlayAudio: (rn) => sendGuestSignal(rn, "play_audio"),
      });
      window.SBoxPlayer.setQueue(data.items || [], data.meta && data.meta.midterm);
    }
    if ((!opts || opts.cache !== false) && !data._bootOnly && Cache) Cache.saveBox(data);
    showApp();
    updateBadges();
    if (opts && opts.inPlaceHydrate) {
      feedCtrl.hydrateBootInPlace(() => renderFeed(true));
      syncRouteFromHash();
      scheduleIdlePrefetch();
      return;
    }
    if (state.nav === "triage" && state.role !== "guest") setNav("triage");
    else if (state.nav === "spark") setNav("spark");
    else { state.nav = state.role === "guest" ? "gallery" : state.nav; renderTabs(); renderFeed(Boolean(opts && opts.forceRender)); }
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
      let url = "api/box";
      if (!bootPromise && state.data && !state.data._bootOnly && state.data.version) {
        url += `?since_ver=${encodeURIComponent(state.data.version)}`;
        if (state.data.manifest_ver) url += `&since_manifest=${encodeURIComponent(state.data.manifest_ver)}`;
      }
      const res = (bootPromise ? await bootPromise : null) || await fetch(url, { credentials: "same-origin" });
      if (res.status === 401) { clearBoxCache(); state.data = null; showGate(); return; }
      if (res.status === 304) { if (quiet) showToast("已是最新内容"); return; }
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();

      if (data && data.unchanged) {
        if (!state.data || state.data._bootOnly) { await loadBox(quiet, null); return; }
        if (quiet) showToast("已是最新内容");
        scheduleIdlePrefetch();
        return;
      }
      if (data && data.delta) {
        if (!applyDeltaUpdate(data)) { await loadBox(quiet, null); return; }
        if (quiet) showToast(`已同步，共 ${(state.data.items || []).length} 期`);
        scheduleIdlePrefetch();
        return;
      }

      const prevVer = (state.data && state.data.version) || "";
      const nextVer = (data && data.version) || "";
      const sameFull = Boolean(state.data && !state.data._bootOnly && prevVer && nextVer && prevVer === nextVer);
      if (sameFull && !quiet) { if (Cache) Cache.saveBox(data); scheduleIdlePrefetch(); return; }
      if (state.data && state.data._bootOnly && prevVer && nextVer && prevVer === nextVer) applyBoxData(data, { inPlaceHydrate: true });
      else applyBoxData(data, { forceRender: Boolean(quiet || !sameFull) });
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

  async function submitLogin(payload, isShare) {
    const res = await fetch("api/login", { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify(Object.assign({ with_box: true }, payload)) });
    const j = await res.json();
    if (!res.ok) {
      if (isShare) { clearBoxCache(); showGate(); }
      els.gateError.textContent = j.error || (isShare ? "分享链接已失效" : "口令不正确");
      els.gateError.classList.remove("hidden");
      return false;
    }
    if (j.box) applyBoxData(j.box, { forceRender: true });
    else await loadBox(false);
    return true;
  }

  els.gateForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    els.gateError.classList.add("hidden");
    const prevLabel = els.gateSubmit.textContent;
    els.gateSubmit.disabled = true;
    els.gateSubmit.textContent = "验证中...";
    try {
      if (await submitLogin({ passcode: els.passInput.value }, false)) els.passInput.value = "";
    } catch (_) {
      els.gateError.textContent = "网络连接失败，请稍后重试";
      els.gateError.classList.remove("hidden");
    } finally { els.gateSubmit.disabled = false; els.gateSubmit.textContent = prevLabel; }
  });

  els.brandBtn.addEventListener("click", () => { state.filter = "ALL"; state.feedKey = ""; setNav("gallery"); });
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

  if (els.rssBtn) els.rssBtn.addEventListener("click", () => window.SBoxPlayer && window.SBoxPlayer.openRssSheet(api, copyText, showToast, state.role));
  if (els.shareBtn) {
    els.shareBtn.addEventListener("click", async () => {
      try {
        if (state.currentRun && state.data) {
          const curIt = state.itemByRun.get(Number(state.currentRun));
          if (curIt) { await openEpisodeShare(curIt, ""); return; }
        }
        const tok = await getShareToken();
        if (!tok) { showToast("分享功能未开启"); return; }
        await copyText(`${location.origin}${location.pathname}#share=${encodeURIComponent(tok)}`);
        showToast("已复制全库只读分享链接");
      } catch (err) { if (err.message !== "auth_required") showToast("复制失败，请重试"); }
    });
  }

  let localSearchTimer = null, searchTimer = null;
  function setSearchOpen(open) {
    if (!els.searchDrawer) return;
    els.searchDrawer.classList.toggle("hidden", !open);
    if (els.searchBtn) els.searchBtn.classList.toggle("active", open);
    if (open) {
      if (state.nav !== "gallery" || state.currentRun !== null) setNav("gallery");
      els.searchInput.focus();
    } else if (state.query) {
      state.query = ""; state.remoteHits = null; els.searchInput.value = "";
      renderFeed(true);
    }
  }
  if (els.searchBtn) els.searchBtn.addEventListener("click", () => setSearchOpen(els.searchDrawer.classList.contains("hidden")));
  if (els.searchClear) els.searchClear.addEventListener("click", () => setSearchOpen(false));
  if (els.searchInput) {
    els.searchInput.addEventListener("input", () => {
      state.query = els.searchInput.value;
      state.remoteHits = null;
      clearTimeout(localSearchTimer);
      clearTimeout(searchTimer);
      localSearchTimer = setTimeout(() => { if (state.nav !== "gallery" || state.currentRun !== null) setNav("gallery"); else renderFeed(false); }, 45);
      const q = state.query.trim();
      if (!q) return;
      const mySeq = ++state.searchSeq;
      searchTimer = setTimeout(async () => {
        try {
          const r = await api(`api/search?q=${encodeURIComponent(q)}`);
          const j = await r.json();
          if (mySeq !== state.searchSeq) return;
          state.remoteHits = Array.isArray(j.hits) ? j.hits : [];
          renderFeed(true);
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
    if (!btn || btn.dataset.filter === state.filter) return;
    state.filter = btn.dataset.filter;
    els.slotTabs.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b === btn));
    renderFeed(true);
  });

  function handleGalleryClick(ev) {
    const playEl = ev.target.closest("button[data-play-run]");
    if (playEl && window.SBoxPlayer) { ev.stopPropagation(); window.SBoxPlayer.playRun(Number(playEl.dataset.playRun)); return; }
    const qt = ev.target.closest("button[data-qt]");
    if (qt && state.data) {
      ev.stopPropagation();
      const item = state.itemByRun.get(Number(qt.dataset.run));
      if (!item) return;
      const act = qt.dataset.qt;
      const cur = (item.feedback && item.feedback.rating) || "";
      const next = act === "restore" ? "" : (cur === act ? "" : act);
      const cardEl = qt.closest(".vcard, .hero-card");
      saveFeedback(item, next);
      if (next === "dismiss" && cardEl) {
        cardEl.classList.add("leaving");
        setTimeout(() => {
          if (cardEl.classList.contains("hero-card") || state.nav === "starred") { renderTabs(); renderFeed(true); }
          else { cardEl.remove(); state.feedKey = computeFeedKey(); }
        }, 190);
      } else if (state.nav === "starred" || state.filter === "dismissed") { renderTabs(); renderFeed(true); }
      return;
    }
    const card = ev.target.closest("[data-run]");
    if (card) openDetail(Number(card.dataset.run), true);
  }
  els.heroSlot.addEventListener("click", handleGalleryClick);
  els.feedStream.addEventListener("click", handleGalleryClick);

  const onCardPrewarm = (it) => {
    prefetchDetail(it.run_number);
    if (it.audio && it.audio.file && window.SBoxPlayer && window.SBoxPlayer.prewarmRun) window.SBoxPlayer.prewarmRun(it.run_number);
  };
  if (PF) {
    PF.bindHoverPrefetch(els.heroSlot, state.itemByRun, onCardPrewarm);
    PF.bindHoverPrefetch(els.feedStream, state.itemByRun, onCardPrewarm);
  }

  window.addEventListener("popstate", syncRouteFromHash);
  window.addEventListener("hashchange", syncRouteFromHash);

  const shareFromHash = H.extractShareFromHash();
  if (shareFromHash) {
    submitLogin({ share_token: shareFromHash }, true).catch(() => {
      showGate();
      els.gateError.textContent = "网络连接失败，请稍后重试";
      els.gateError.classList.remove("hidden");
    });
  } else {
    const bootSnap = Cache ? Cache.readBootSync() : null;
    if (bootSnap) applyBoxData(bootSnap, { cache: false });
    const bootP = window.__sboxBoot || null;
    window.__sboxBoot = null;
    if (Cache) {
      Cache.getSub("daily").then((d) => {
        if (d && !state.dailyData) {
          state.dailyData = d;
          if (state.data && state.nav === "gallery" && state.filter === "ALL" && !state.query.trim()) renderDailyPreviewSlot(false);
        }
      }).catch(() => {});
      Cache.getBox().then((fullCached) => {
        if (fullCached && (!state.data || state.data._bootOnly)) {
          applyBoxData(fullCached, { cache: false, inPlaceHydrate: Boolean(bootSnap) });
        }
        return loadBox(false, bootP);
      }).catch(() => loadBox(false, bootP));
    } else {
      loadBox(false, bootP);
    }
  }

  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => { navigator.serviceWorker.register("sw.js", { scope: "./" }).catch(() => {}); });
  }
  window.addEventListener("offline", () => showToast("当前离线 · 已缓存内容可继续浏览"));
  window.addEventListener("online", () => { if (state.data) loadBox(false); });
})();
