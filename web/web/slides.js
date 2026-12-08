/* Full-Page Horizontal Swipe Slide Deck Carousel + Lightbox + Deep-Dive Jules/Flow Panel. */
(function () {
  const ICO = {
    slides: '<rect x="2.5" y="4" width="19" height="14" rx="2.5"/><path d="M8 21h8M12 18v3"/>',
    prev: '<polyline points="15 18 9 12 15 6"/>',
    next: '<polyline points="9 18 15 12 9 6"/>',
    expand: '<polyline points="15 3 21 3 21 9"/><polyline points="9 21 3 21 3 15"/><line x1="21" y1="3" x2="14" y2="10"/><line x1="3" y1="21" x2="10" y2="14"/>',
    close: '<line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>',
    download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/>',
    code: '<polyline points="16 18 22 12 16 6"/><polyline points="8 6 2 12 8 18"/>',
    film: '<rect x="2" y="4" width="20" height="16" rx="2.5"/><line x1="7" y1="4" x2="7" y2="20"/><line x1="17" y1="4" x2="17" y2="20"/><line x1="2" y1="12" x2="22" y2="12"/>',
    ext: '<path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/>',
  };

  function svg(name, size) {
    const s = size || 15;
    return `<svg viewBox="0 0 24 24" width="${s}" height="${s}" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICO[name] || ""}</svg>`;
  }

  function esc(str) {
    return String(str || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  function mediaUrl(rel) {
    if (window.SBoxHelpers && window.SBoxHelpers.mediaUrl) return window.SBoxHelpers.mediaUrl(rel);
    return `media/${encodeURIComponent(rel)}`;
  }

  function openLightbox(pages, startIdx) {
    let idx = Math.max(0, Math.min(pages.length - 1, startIdx || 0));
    const el = document.createElement("div");
    el.className = "slide-lightbox";
    el.setAttribute("role", "dialog");
    el.setAttribute("aria-modal", "true");
    el.innerHTML = `
      <div class="slb-top">
        <span class="slb-count mono" data-slb-count></span>
        <button type="button" class="slb-close" data-slb-close aria-label="关闭">${svg("close", 17)}</button>
      </div>
      <div class="slb-body">
        <button type="button" class="slide-nav-btn prev" data-slb-prev aria-label="上一页">${svg("prev", 17)}</button>
        <img data-slb-img alt="">
        <button type="button" class="slide-nav-btn next" data-slb-next aria-label="下一页">${svg("next", 17)}</button>
      </div>
    `;
    const img = el.querySelector("[data-slb-img]");
    const cnt = el.querySelector("[data-slb-count]");
    const prevBtn = el.querySelector("[data-slb-prev]");
    const nextBtn = el.querySelector("[data-slb-next]");

    function render() {
      const p = pages[idx];
      img.src = mediaUrl(p.file);
      img.alt = `第 ${p.page} 页`;
      cnt.textContent = `${idx + 1} / ${pages.length}`;
      prevBtn.disabled = idx <= 0;
      nextBtn.disabled = idx >= pages.length - 1;
      [idx + 1, idx - 1].forEach((n) => {
        if (n >= 0 && n < pages.length && window.SBoxPrefetch) window.SBoxPrefetch.decodeImage(mediaUrl(pages[n].file));
      });
    }
    function close() {
      window.removeEventListener("keydown", onKey);
      el.remove();
    }
    function onKey(ev) {
      if (ev.key === "Escape") close();
      else if (ev.key === "ArrowLeft" && idx > 0) { idx--; render(); }
      else if (ev.key === "ArrowRight" && idx < pages.length - 1) { idx++; render(); }
    }

    let touchX = 0;
    el.addEventListener("touchstart", (ev) => { touchX = ev.touches[0]?.clientX || 0; }, { passive: true });
    el.addEventListener("touchend", (ev) => {
      const dx = (ev.changedTouches[0]?.clientX || 0) - touchX;
      if (dx > 48 && idx > 0) { idx--; render(); }
      else if (dx < -48 && idx < pages.length - 1) { idx++; render(); }
    }, { passive: true });

    el.querySelector("[data-slb-close]").addEventListener("click", close);
    prevBtn.addEventListener("click", () => { if (idx > 0) { idx--; render(); } });
    nextBtn.addEventListener("click", () => { if (idx < pages.length - 1) { idx++; render(); } });
    el.addEventListener("click", (ev) => { if (ev.target === el || ev.target === el.querySelector(".slb-body")) close(); });
    window.addEventListener("keydown", onKey);
    document.body.appendChild(el);
    render();
  }

  function buildSlidesCard(slides) {
    if (!slides || !Array.isArray(slides.pages) || !slides.pages.length) return null;
    const pages = slides.pages;
    const sec = document.createElement("section");
    sec.className = "media-card";
    const pdfBtn = slides.pdf
      ? `<a class="icon-btn" href="${mediaUrl(slides.pdf)}" target="_blank" rel="noopener noreferrer" title="打开 PDF" aria-label="打开 PDF">${svg("ext", 15)}</a>`
      : "";
    const pptxBtn = slides.pptx
      ? `<a class="icon-btn" href="${mediaUrl(slides.pptx)}" download title="下载 PPTX" aria-label="下载 PPTX">${svg("download", 15)}</a>`
      : "";
    sec.innerHTML = `
      <div class="media-head">
        <div class="media-label">${svg("slides", 16)} 幻灯片全页</div>
        <div class="slides-head-acts">
          <span class="slides-counter mono" data-slide-cnt>1 / ${pages.length}</span>
          <button type="button" class="icon-btn" data-slide-fs title="全屏滑看" aria-label="全屏滑看">${svg("expand", 15)}</button>
          ${pdfBtn}${pptxBtn}
        </div>
      </div>
      <div class="slides-stage">
        <div class="slides-track" data-slide-track>
          ${pages.map((p, i) => {
            const dim = (p.w && p.h) ? ` width="${Number(p.w)}" height="${Number(p.h)}"` : "";
            return `
            <div class="slide-frame" data-slide-idx="${i}">
              <img src="${mediaUrl(p.file)}"${dim} alt="第 ${p.page} 页" ${i < 2 ? 'decoding="async"' : 'loading="lazy" decoding="async"'}>
            </div>
          `;
          }).join("")}
        </div>
        <button type="button" class="slide-nav-btn prev" data-slide-prev disabled aria-label="上一页">${svg("prev", 16)}</button>
        <button type="button" class="slide-nav-btn next" data-slide-next ${pages.length <= 1 ? "disabled" : ""} aria-label="下一页">${svg("next", 16)}</button>
      </div>
      <div class="slides-dots" data-slide-dots>
        ${pages.map((_, i) => `<button type="button" class="slide-dot ${i === 0 ? "active" : ""}" data-dot="${i}" aria-label="第 ${i + 1} 页"></button>`).join("")}
      </div>
    `;

    const track = sec.querySelector("[data-slide-track]");
    const cnt = sec.querySelector("[data-slide-cnt]");
    const prevBtn = sec.querySelector("[data-slide-prev]");
    const nextBtn = sec.querySelector("[data-slide-next]");
    const dots = Array.from(sec.querySelectorAll("[data-dot]"));
    let cur = 0;

    function sync(idx) {
      cur = Math.max(0, Math.min(pages.length - 1, idx));
      cnt.textContent = `${cur + 1} / ${pages.length}`;
      prevBtn.disabled = cur <= 0;
      nextBtn.disabled = cur >= pages.length - 1;
      dots.forEach((d, i) => d.classList.toggle("active", i === cur));
      // Eagerly promote & prefetch active + next 2 slides so swiping/clicking feels instant on mobile
      [cur, cur + 1, cur + 2].forEach((n) => {
        if (n < pages.length && pages[n]) {
          const domImg = track.querySelector(`.slide-frame[data-slide-idx="${n}"] img`);
          if (domImg && domImg.loading === "lazy") domImg.loading = "eager";
          if (!pages[n]._pre) {
            pages[n]._pre = true;
            const u = mediaUrl(pages[n].file);
            if (window.SBoxPrefetch) window.SBoxPrefetch.decodeImage(u);
            else { const im = new Image(); im.decoding = "async"; im.src = u; }
          }
        }
      });
    }
    function goTo(idx) {
      const target = Math.max(0, Math.min(pages.length - 1, idx));
      track.scrollTo({ left: target * track.clientWidth, behavior: "smooth" });
      sync(target);
    }

    let scrollRaf = 0;
    track.addEventListener("scroll", () => {
      if (scrollRaf) return;
      scrollRaf = requestAnimationFrame(() => {
        scrollRaf = 0;
        const w = track.clientWidth || 1;
        sync(Math.round(track.scrollLeft / w));
      });
    }, { passive: true });

    prevBtn.addEventListener("click", () => goTo(cur - 1));
    nextBtn.addEventListener("click", () => goTo(cur + 1));
    dots.forEach((d) => d.addEventListener("click", () => goTo(Number(d.dataset.dot))));
    sec.querySelector("[data-slide-fs]").addEventListener("click", () => openLightbox(pages, cur));
    track.addEventListener("click", (ev) => {
      const fr = ev.target.closest("[data-slide-idx]");
      if (fr) openLightbox(pages, Number(fr.dataset.slideIdx));
    });
    return sec;
  }

  const STATUS_META = {
    idle: { label: "未开启", cls: "" },
    queued: { label: "排队中", cls: "warn" },
    running: { label: "制作中", cls: "warn" },
    ready: { label: "已完成", cls: "ok" },
    pr_ready: { label: "已就绪", cls: "ok" },
    needs_auth: { label: "待授权", cls: "warn" },
    failed: { label: "重试", cls: "err" },
  };

  function buildDeepPipelineCard(item, job, onTrigger) {
    const j = (job && job.jules) || { status: "idle" };
    const f = (job && job.flow) || { status: "idle" };
    const jm = STATUS_META[j.status] || STATUS_META.idle;
    const fm = STATUS_META[f.status] || STATUS_META.idle;
    const bothIdle = j.status === "idle" && f.status === "idle";
    const jAction = j.pr_url
      ? `<a class="btn-subtle" href="${esc(j.pr_url)}" target="_blank" rel="noopener noreferrer">查看原型 ${svg("ext", 13)}</a>`
      : `<button type="button" class="btn-subtle" data-trigger="jules">${j.status === "queued" ? "已排队" : "做个原型"}</button>`;
    const fAction = `<button type="button" class="btn-subtle" data-trigger="flow">${f.status === "queued" ? "已排队" : (f.status === "ready" ? "再生成" : "加做动态图")}</button>`;
    const gridHtml = `
      <div class="deep-pipe-grid">
        <div class="deep-slot">
          <div class="deep-slot-meta">
            <div class="deep-slot-title">互动原型 <span class="status-chip ${jm.cls}">${jm.label}</span></div>
            <div class="deep-slot-sub">${esc(j.message || (j.repo ? j.repo : "标「深挖」自动排队"))}</div>
          </div>
          ${jAction}
        </div>
        <div class="deep-slot">
          <div class="deep-slot-meta">
            <div class="deep-slot-title">动态视觉 <span class="status-chip ${fm.cls}">${fm.label}</span></div>
            <div class="deep-slot-sub">${esc(f.message || "补充配图与动态短片")}</div>
          </div>
          ${fAction}
        </div>
      </div>
    `;
    let root;
    if (bothIdle) {
      root = document.createElement("details");
      root.className = "appendix-details deep-pipe-fold";
      root.innerHTML = `<summary><span class="media-label">${svg("code", 15)} 深度加做（原型 / 动态图）</span><span class="full-read-hint">展开</span></summary><div class="deep-pipe-fold-body">${gridHtml}</div>`;
      root.addEventListener("toggle", () => {
        const h = root.querySelector(".full-read-hint");
        if (h) h.textContent = root.open ? "收起" : "展开";
      });
    } else {
      root = document.createElement("section");
      root.className = "media-card";
      root.innerHTML = `<div class="media-head"><div class="media-label">${svg("code", 15)} 深度加做</div></div>${gridHtml}`;
    }
    root.querySelectorAll("[data-trigger]").forEach((btn) => {
      btn.addEventListener("click", () => onTrigger(item.run_number, btn.dataset.trigger, btn));
    });
    return root;
  }

  function buildFlowMediaCard(flow) {
    if (!flow || ((!flow.images || !flow.images.length) && !flow.video)) return null;
    const sec = document.createElement("section");
    sec.className = "media-card";
    const v = flow.video;
    const vidHtml = v && v.file
      ? `<video class="video-el" controls playsinline preload="metadata"${v.poster ? ` poster="${mediaUrl(v.poster)}"` : ""} src="${mediaUrl(v.file)}"></video>`
      : "";
    const imgsHtml = (flow.images || []).map((im) => `
      <a class="art-item" href="${mediaUrl(im.file)}" target="_blank" rel="noopener noreferrer">
        <img src="${mediaUrl(im.file)}" alt="${esc(im.label)}" loading="lazy" decoding="async">
        <span class="art-cap">${esc(im.label)}</span>
      </a>
    `).join("");
    sec.innerHTML = `
      <div class="media-head">
        <div class="media-label">${svg("film", 15)} 补充概念视觉</div>
        ${v && v.drive_url ? `<a class="ext-link" href="${esc(v.drive_url)}" target="_blank" rel="noopener noreferrer">原画下载 ${svg("ext", 13)}</a>` : ""}
      </div>
      <div class="flow-grid">${vidHtml}${imgsHtml}</div>
    `;
    return sec;
  }

  window.SBoxSlides = { buildSlidesCard, buildDeepPipelineCard, buildFlowMediaCard };
})();
