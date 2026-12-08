/* Mobile-First Swipe Triage Stack: Incremental Card Promotion (Zero Rebuild), 120Hz rAF + translate3d, Cover Pre-Decode. */
(function () {
  function esc(str) {
    return String(str || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  function mediaUrl(rel) {
    if (window.SBoxHelpers && window.SBoxHelpers.mediaUrl) return window.SBoxHelpers.mediaUrl(rel);
    return `media/${encodeURIComponent(rel)}`;
  }

  function coverUrlFor(it) {
    if (!it) return "";
    if (it.cover_thumb) return mediaUrl(it.cover_thumb);
    const f = it.cover || (it.video && it.video.poster) || "";
    return f ? mediaUrl(f) : "";
  }

  function renderCardInner(it, ctx) {
    const v = it.visual || {};
    const pillar = ctx.pillarLabel(v.pillar);
    const slotLabel = ctx.slotLabel(it.slot);
    let mediaHtml = "";
    const H = window.SBoxHelpers;
    const cov = H && H.buildCoverAttrs ? H.buildCoverAttrs(it, { preferFull: false, sizes: "440px" }) : null;
    if (cov) {
      mediaHtml = `<div class="deck-visual"${cov.lqip}><img src="${cov.src}"${cov.srcset}${cov.dim} alt="${esc(it.topic)}" decoding="async" draggable="false"></div>`;
    } else if (window.SBoxCharts) {
      const mini = window.SBoxCharts.renderMini(v);
      if (mini) mediaHtml = `<div class="deck-visual">${mini}</div>`;
    }
    return `
      <div class="swipe-stamp spark">喜欢</div>
      <div class="swipe-stamp deep">想深挖</div>
      <div class="swipe-stamp dismiss">先跳过</div>
      <div class="deck-meta">
        <strong>${esc(pillar)} · ${esc(slotLabel)}</strong>
        <span class="mono">第 ${it.run_number} 期</span>
      </div>
      ${mediaHtml}
      <h2 class="deck-title">${esc(v.short_title || it.topic)}</h2>
      <p class="deck-spark">${esc(v.for_you_one || it.summary || "")}</p>
      <div class="deck-foot">
        <button type="button" class="deck-open-link" data-open-detail="${it.run_number}">看完整内容 →</button>
        <button type="button" class="qt-btn" data-open-note="${it.run_number}">写一句</button>
      </div>
    `;
  }

  function createCardEl(it, cls, ctx) {
    const el = document.createElement("article");
    el.className = `deck-card ${cls}`;
    el.dataset.run = String(it.run_number);
    el.innerHTML = renderCardInner(it, ctx);
    return el;
  }

  function mountTriage(container, opts) {
    const { items, onRate, onOpenDetail, onOpenNote, onShowStarred, onAiReview, pillarLabel, slotLabel } = opts;
    const SPARK_SVG = (window.SBoxAiAssist && window.SBoxAiAssist.SPARK_SVG) || '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/></svg>';
    const ctx = { pillarLabel, slotLabel };
    const historyStack = [];
    let includeRated = false;
    let shellMounted = false;
    let stageEl = null;
    let statsEl = null;
    let undoBtn = null;

    function getCounts() {
      let spark = 0, deep = 0, dismiss = 0;
      for (let i = 0; i < items.length; i++) {
        const r = (items[i].feedback && items[i].feedback.rating) || "";
        if (r === "spark") spark++;
        else if (r === "deep") deep++;
        else if (r === "dismiss") dismiss++;
      }
      return { spark, deep, dismiss };
    }

    function getQueue() {
      const sorted = items.slice().sort((a, b) => b.run_number - a.run_number);
      if (includeRated) return sorted.filter((it) => ((it.feedback && it.feedback.rating) || "") !== "dismiss");
      return sorted.filter((it) => !((it.feedback && it.feedback.rating) || ""));
    }

    function prewarmAhead(queue) {
      if (!window.SBoxPrefetch || !queue) return;
      for (let i = 1; i < Math.min(5, queue.length); i++) {
        const u = coverUrlFor(queue[i]);
        if (u) window.SBoxPrefetch.decodeImage(u);
      }
    }

    function updateStats(queueLen) {
      const c = getCounts();
      if (statsEl) {
        statsEl.innerHTML = `<span>待筛 <strong>${queueLen}</strong></span><span>好 ${c.spark}</span><span>深挖 ${c.deep}</span><span>移出 ${c.dismiss}</span>`;
      }
      if (undoBtn) undoBtn.disabled = historyStack.length === 0;
    }

    function bindCardButtons(cardEl, item) {
      if (!cardEl || cardEl.dataset.btnBound === "1") return;
      cardEl.dataset.btnBound = "1";
      const detBtn = cardEl.querySelector("[data-open-detail]");
      if (detBtn) {
        detBtn.addEventListener("pointerdown", (ev) => ev.stopPropagation());
        detBtn.addEventListener("touchstart", (ev) => ev.stopPropagation(), { passive: true });
        detBtn.addEventListener("click", (ev) => { ev.stopPropagation(); onOpenDetail(Number(detBtn.dataset.openDetail)); });
      }
      const noteBtn = cardEl.querySelector("[data-open-note]");
      if (noteBtn) {
        noteBtn.addEventListener("pointerdown", (ev) => ev.stopPropagation());
        noteBtn.addEventListener("touchstart", (ev) => ev.stopPropagation(), { passive: true });
        noteBtn.addEventListener("click", (ev) => { ev.stopPropagation(); onOpenNote(item); });
      }
    }

    function renderDone() {
      shellMounted = false;
      stageEl = null;
      statsEl = null;
      undoBtn = null;
      const c = getCounts();
      container.innerHTML = `
        <div class="triage-done">
          <h2>这一轮全部筛完了</h2>
          <p>已留用 <strong>${c.spark}</strong> 条、重点深挖 <strong>${c.deep}</strong> 条、移出 <strong>${c.dismiss}</strong> 条，已同步给下轮选题。</p>
          <div class="triage-done-actions">
            <button type="button" class="btn-primary" data-go-starred>去看我选出的精华</button>
            ${onAiReview ? `<button type="button" class="btn-subtle" data-ai-review>${SPARK_SVG} 口味复盘</button>` : ""}
            ${historyStack.length ? '<button type="button" class="btn-subtle" data-undo>撤销上一张</button>' : ""}
            <button type="button" class="btn-subtle" data-rescan>重筛全部</button>
          </div>
        </div>
      `;
      container.querySelector("[data-go-starred]")?.addEventListener("click", onShowStarred);
      container.querySelector("[data-ai-review]")?.addEventListener("click", () => onAiReview && onAiReview());
      container.querySelector("[data-undo]")?.addEventListener("click", undoLast);
      container.querySelector("[data-rescan]")?.addEventListener("click", () => { includeRated = true; renderFull(); });
    }

    function ensureShell() {
      if (shellMounted && stageEl && stageEl.isConnected) return;
      shellMounted = true;
      container.innerHTML = `
        <div class="triage-top">
          <div class="triage-stats mono" id="tri-stats"></div>
          <div class="tri-top-acts">
            ${onAiReview ? `<button type="button" class="icon-btn tri-ai-btn" id="tri-ai-btn" title="AI 偏好复盘" aria-label="AI 偏好复盘">${SPARK_SVG}</button>` : ""}
            <button type="button" class="btn-subtle" id="tri-undo-btn" disabled>撤销</button>
          </div>
        </div>
        <div class="triage-guide"><span>左 / 下滑：移出</span><span>上滑：深挖</span><span>右滑：留用</span></div>
        <div class="deck-stage" id="tri-stage"></div>
        <div class="triage-controls">
          <button type="button" class="tri-act dismiss" data-tri="dismiss"><span>不要 / 移出</span><small>左滑或下滑</small></button>
          <button type="button" class="tri-act deep" data-tri="deep"><span>重点深挖</span><small>上滑</small></button>
          <button type="button" class="tri-act spark" data-tri="spark"><span>觉得好</span><small>右滑</small></button>
        </div>
      `;
      stageEl = container.querySelector("#tri-stage");
      statsEl = container.querySelector("#tri-stats");
      undoBtn = container.querySelector("#tri-undo-btn");
      container.querySelector("#tri-ai-btn")?.addEventListener("click", () => onAiReview && onAiReview());
      undoBtn?.addEventListener("click", undoLast);
      container.querySelectorAll("[data-tri]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const q = getQueue();
          const topCard = stageEl && stageEl.querySelector(".deck-card.top");
          if (topCard && q.length) commitSwipe(topCard, q[0], btn.dataset.tri);
        });
      });
    }

    function renderFull() {
      const queue = getQueue();
      if (!queue.length) { renderDone(); return; }
      ensureShell();
      updateStats(queue.length);
      stageEl.innerHTML = "";
      const visible = queue.slice(0, 3);
      for (let i = visible.length - 1; i >= 0; i--) {
        const cls = i === 0 ? "top" : i === 1 ? "next" : "back";
        const card = createCardEl(visible[i], cls, ctx);
        bindCardButtons(card, visible[i]);
        stageEl.appendChild(card);
        if (i === 0) bindGesture(card, visible[i]);
      }
      prewarmAhead(queue);
    }

    function promoteStackAfterSwipe(swipedEl) {
      const queue = getQueue();
      if (swipedEl && swipedEl.parentNode) swipedEl.remove();
      if (!queue.length) { renderDone(); return; }
      if (!stageEl || !stageEl.isConnected) { renderFull(); return; }
      updateStats(queue.length);

      const nextCard = stageEl.querySelector(".deck-card.next");
      const backCard = stageEl.querySelector(".deck-card.back");
      if (nextCard && Number(nextCard.dataset.run) === Number(queue[0].run_number)) {
        nextCard.classList.remove("next");
        nextCard.classList.add("top");
        nextCard.style.transform = "";
        nextCard.style.opacity = "";
        bindCardButtons(nextCard, queue[0]);
        bindGesture(nextCard, queue[0]);
        if (backCard && queue[1] && Number(backCard.dataset.run) === Number(queue[1].run_number)) {
          backCard.classList.remove("back");
          backCard.classList.add("next");
        }
        if (queue[2] && !stageEl.querySelector(`.deck-card[data-run="${queue[2].run_number}"]`)) {
          const newBack = createCardEl(queue[2], "back", ctx);
          bindCardButtons(newBack, queue[2]);
          stageEl.insertBefore(newBack, stageEl.firstChild);
        }
        prewarmAhead(queue);
      } else {
        renderFull();
      }
    }

    function commitSwipe(cardEl, item, action) {
      if (!cardEl || !item || cardEl.dataset.committed) return;
      cardEl.dataset.committed = "1";
      const prevRating = (item.feedback && item.feedback.rating) || "";
      historyStack.push({ item, prevRating });

      const tx = action === "spark" ? 380 : action === "dismiss" ? -380 : 0;
      const ty = action === "deep" ? -420 : action === "dismiss" ? 110 : -15;
      const rot = action === "spark" ? 14 : action === "dismiss" ? -14 : 0;
      cardEl.classList.add("snapping");
      cardEl.style.transform = `translate3d(${tx}px, ${ty}px, 0) rotate(${rot}deg)`;
      cardEl.style.opacity = "0";

      const nextCard = stageEl && stageEl.querySelector(".deck-card.next");
      if (nextCard) { nextCard.style.transform = "translate3d(0, 0, 0) scale(1)"; nextCard.style.opacity = "1"; }

      onRate(item, action, { silentToast: true });
      setTimeout(() => promoteStackAfterSwipe(cardEl), 205);
    }

    function undoLast() {
      const last = historyStack.pop();
      if (!last) return;
      onRate(last.item, last.prevRating, { silentToast: true });
      includeRated = false;
      renderFull();
    }

    function bindGesture(cardEl, item) {
      if (!cardEl || cardEl.dataset.gestureBound === "1") return;
      cardEl.dataset.gestureBound = "1";
      const stSpark = cardEl.querySelector(".swipe-stamp.spark");
      const stDeep = cardEl.querySelector(".swipe-stamp.deep");
      const stDismiss = cardEl.querySelector(".swipe-stamp.dismiss");
      let startX = 0, startY = 0, dx = 0, dy = 0, dragging = false, rafId = 0;

      const applyFrame = () => {
        rafId = 0;
        if (!dragging) return;
        const rot = Math.max(-16, Math.min(16, dx * 0.055));
        cardEl.style.transform = `translate3d(${dx}px, ${dy}px, 0) rotate(${rot}deg)`;
        const absX = Math.abs(dx), absY = Math.abs(dy);
        stSpark.style.opacity = (dx > 18 && absX >= absY * 0.85) ? String(Math.min(1, (dx - 18) / 55)) : "0";
        stDeep.style.opacity = (dy < -18 && absY > absX) ? String(Math.min(1, (-dy - 18) / 55)) : "0";
        const isDismiss = (dx < -18 && absX >= absY * 0.85) || (dy > 18 && absY > absX);
        stDismiss.style.opacity = isDismiss ? String(Math.min(1, (Math.max(-dx, dy) - 18) / 55)) : "0";
      };

      cardEl.addEventListener("touchmove", (ev) => { if (dragging) ev.preventDefault(); }, { passive: false });
      cardEl.addEventListener("pointerdown", (ev) => {
        if (ev.target.closest("button, a")) return;
        dragging = true;
        startX = ev.clientX; startY = ev.clientY; dx = 0; dy = 0;
        cardEl.classList.remove("snapping");
        try { cardEl.setPointerCapture(ev.pointerId); } catch (_) {}
      });
      cardEl.addEventListener("pointermove", (ev) => {
        if (!dragging) return;
        dx = ev.clientX - startX;
        dy = ev.clientY - startY;
        if (!rafId) rafId = requestAnimationFrame(applyFrame);
      });

      function endDrag() {
        if (!dragging) return;
        dragging = false;
        if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
        const absX = Math.abs(dx), absY = Math.abs(dy);
        const TH = 62;
        if (dx > TH && absX >= absY * 0.85) { commitSwipe(cardEl, item, "spark"); return; }
        if (dy < -TH && absY > absX) { commitSwipe(cardEl, item, "deep"); return; }
        if ((dx < -TH && absX >= absY * 0.85) || (dy > TH && absY > absX)) { commitSwipe(cardEl, item, "dismiss"); return; }
        cardEl.classList.add("snapping");
        cardEl.style.transform = "translate3d(0, 0, 0) rotate(0deg)";
        stSpark.style.opacity = "0"; stDeep.style.opacity = "0"; stDismiss.style.opacity = "0";
      }

      cardEl.addEventListener("pointerup", endDrag);
      cardEl.addEventListener("pointercancel", endDrag);
    }

    function onKey(ev) {
      if (container.classList.contains("hidden")) return;
      if (ev.target && ["INPUT", "TEXTAREA"].includes(ev.target.tagName)) return;
      const topCard = stageEl && stageEl.querySelector(".deck-card.top");
      const queue = getQueue();
      if (ev.key === "z" || ev.key === "Z") { undoLast(); return; }
      if (!topCard || !queue.length) return;
      if (ev.key === "ArrowRight") { ev.preventDefault(); commitSwipe(topCard, queue[0], "spark"); }
      else if (ev.key === "ArrowUp") { ev.preventDefault(); commitSwipe(topCard, queue[0], "deep"); }
      else if (ev.key === "ArrowLeft" || ev.key === "ArrowDown") { ev.preventDefault(); commitSwipe(topCard, queue[0], "dismiss"); }
    }

    if (window._sboxTriageKey) window.removeEventListener("keydown", window._sboxTriageKey);
    window._sboxTriageKey = onKey;
    window.addEventListener("keydown", onKey);

    renderFull();
    return { refresh: renderFull };
  }

  window.SBoxTriage = { mount: mountTriage };
})();
