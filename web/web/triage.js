/* Mobile-First Swipe Triage Stack (iOS Safari pull-to-refresh safe; Right=Good, Up=Deep, Down/Left=Dismiss). */
(function () {
  function esc(str) {
    return String(str || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  function renderCardInner(it, ctx) {
    const v = it.visual || {};
    const pillar = ctx.pillarLabel(v.pillar);
    const slotLabel = ctx.slotLabel(it.slot);
    let mediaHtml = "";
    const coverFile = it.cover || (it.video && it.video.poster) || "";
    if (coverFile) {
      mediaHtml = `<div class="deck-visual"><img src="media/${encodeURIComponent(coverFile)}" alt="${esc(it.topic)}" draggable="false"></div>`;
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

  function mountTriage(container, opts) {
    const { items, onRate, onOpenDetail, onOpenNote, onShowStarred, onAiReview, pillarLabel, slotLabel } = opts;
    const SPARK_SVG = (window.SBoxAiAssist && window.SBoxAiAssist.SPARK_SVG) || '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/></svg>';
    const historyStack = [];
    let includeRated = false;

    function getCounts() {
      let spark = 0, deep = 0, dismiss = 0;
      items.forEach((it) => {
        const r = (it.feedback && it.feedback.rating) || "";
        if (r === "spark") spark++;
        else if (r === "deep") deep++;
        else if (r === "dismiss") dismiss++;
      });
      return { spark, deep, dismiss };
    }

    function getQueue() {
      const sorted = items.slice().sort((a, b) => b.run_number - a.run_number);
      if (includeRated) return sorted.filter((it) => ((it.feedback && it.feedback.rating) || "") !== "dismiss");
      return sorted.filter((it) => !((it.feedback && it.feedback.rating) || ""));
    }

    function render() {
      const queue = getQueue();
      const c = getCounts();
      const ctx = { pillarLabel, slotLabel };

      if (!queue.length) {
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
        container.querySelector("[data-rescan]")?.addEventListener("click", () => { includeRated = true; render(); });
        return;
      }

      const visible = queue.slice(0, 3);
      container.innerHTML = `
        <div class="triage-top">
          <div class="triage-stats mono">
            <span>待筛 <strong>${queue.length}</strong></span>
            <span>好 ${c.spark}</span>
            <span>深挖 ${c.deep}</span>
            <span>移出 ${c.dismiss}</span>
          </div>
          <div class="tri-top-acts">
            ${onAiReview ? `<button type="button" class="icon-btn tri-ai-btn" id="tri-ai-btn" title="AI 偏好复盘" aria-label="AI 偏好复盘">${SPARK_SVG}</button>` : ""}
            <button type="button" class="btn-subtle" id="tri-undo-btn" ${historyStack.length ? "" : "disabled"}>撤销</button>
          </div>
        </div>

        <div class="triage-guide">
          <span>左 / 下滑：移出</span>
          <span>上滑：深挖</span>
          <span>右滑：留用</span>
        </div>

        <div class="deck-stage">
          ${visible.slice().reverse().map((it, revIdx) => {
            const idx = visible.length - 1 - revIdx;
            const cls = idx === 0 ? "top" : idx === 1 ? "next" : "back";
            return `<article class="deck-card ${cls}" data-run="${it.run_number}">${renderCardInner(it, ctx)}</article>`;
          }).join("")}
        </div>

        <div class="triage-controls">
          <button type="button" class="tri-act dismiss" data-tri="dismiss"><span>不要 / 移出</span><small>左滑或下滑</small></button>
          <button type="button" class="tri-act deep" data-tri="deep"><span>重点深挖</span><small>上滑</small></button>
          <button type="button" class="tri-act spark" data-tri="spark"><span>觉得好</span><small>右滑</small></button>
        </div>
      `;

      const topCard = container.querySelector(".deck-card.top");
      const topItem = visible[0];

      container.querySelector("#tri-ai-btn")?.addEventListener("click", () => onAiReview && onAiReview());
      container.querySelector("#tri-undo-btn")?.addEventListener("click", undoLast);
      container.querySelectorAll("[data-open-detail]").forEach((btn) => {
        btn.addEventListener("pointerdown", (ev) => ev.stopPropagation());
        btn.addEventListener("touchstart", (ev) => ev.stopPropagation(), { passive: true });
        btn.addEventListener("click", (ev) => { ev.stopPropagation(); onOpenDetail(Number(btn.dataset.openDetail)); });
      });
      container.querySelectorAll("[data-open-note]").forEach((btn) => {
        btn.addEventListener("pointerdown", (ev) => ev.stopPropagation());
        btn.addEventListener("touchstart", (ev) => ev.stopPropagation(), { passive: true });
        btn.addEventListener("click", (ev) => { ev.stopPropagation(); onOpenNote(topItem); });
      });
      container.querySelectorAll("[data-tri]").forEach((btn) => {
        btn.addEventListener("click", () => commitSwipe(topCard, topItem, btn.dataset.tri));
      });

      bindGesture(topCard, topItem);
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
      cardEl.style.transform = `translate(${tx}px, ${ty}px) rotate(${rot}deg)`;
      cardEl.style.opacity = "0";

      const nextCard = container.querySelector(".deck-card.next");
      if (nextCard) { nextCard.style.transform = "translateY(0) scale(1)"; nextCard.style.opacity = "1"; }

      onRate(item, action, { silentToast: true });
      setTimeout(render, 210);
    }

    function undoLast() {
      const last = historyStack.pop();
      if (!last) return;
      onRate(last.item, last.prevRating, { silentToast: true });
      includeRated = false;
      render();
    }

    function bindGesture(cardEl, item) {
      if (!cardEl) return;
      const stSpark = cardEl.querySelector(".swipe-stamp.spark");
      const stDeep = cardEl.querySelector(".swipe-stamp.deep");
      const stDismiss = cardEl.querySelector(".swipe-stamp.dismiss");
      let startX = 0, startY = 0, dx = 0, dy = 0, dragging = false;

      // Prevent iOS Safari pull-to-refresh when dragging card downward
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
        const rot = Math.max(-16, Math.min(16, dx * 0.055));
        cardEl.style.transform = `translate(${dx}px, ${dy}px) rotate(${rot}deg)`;

        const absX = Math.abs(dx), absY = Math.abs(dy);
        stSpark.style.opacity = (dx > 18 && absX >= absY * 0.85) ? String(Math.min(1, (dx - 18) / 55)) : "0";
        stDeep.style.opacity = (dy < -18 && absY > absX) ? String(Math.min(1, (-dy - 18) / 55)) : "0";
        const isDismiss = (dx < -18 && absX >= absY * 0.85) || (dy > 18 && absY > absX);
        stDismiss.style.opacity = isDismiss ? String(Math.min(1, (Math.max(-dx, dy) - 18) / 55)) : "0";
      });

      function endDrag() {
        if (!dragging) return;
        dragging = false;
        const absX = Math.abs(dx), absY = Math.abs(dy);
        const TH = 62; // Tuned for effortless one-hand iPhone 390px thumb swipe
        if (dx > TH && absX >= absY * 0.85) { commitSwipe(cardEl, item, "spark"); return; }
        if (dy < -TH && absY > absX) { commitSwipe(cardEl, item, "deep"); return; }
        if ((dx < -TH && absX >= absY * 0.85) || (dy > TH && absY > absX)) { commitSwipe(cardEl, item, "dismiss"); return; }

        cardEl.classList.add("snapping");
        cardEl.style.transform = "translate(0px, 0px) rotate(0deg)";
        stSpark.style.opacity = "0"; stDeep.style.opacity = "0"; stDismiss.style.opacity = "0";
      }

      cardEl.addEventListener("pointerup", endDrag);
      cardEl.addEventListener("pointercancel", endDrag);
    }

    function onKey(ev) {
      if (container.classList.contains("hidden")) return;
      if (ev.target && ["INPUT", "TEXTAREA"].includes(ev.target.tagName)) return;
      const topCard = container.querySelector(".deck-card.top");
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

    render();
    return { refresh: render };
  }

  window.SBoxTriage = { mount: mountTriage };
})();
