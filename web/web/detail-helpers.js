/* Pure UI constants, SVG icon registry, formatting, and detail card builders for Inspiration Box. */
(function () {
  const PILLAR_LABEL = { money: "副业收钱", ai: "AI 与提效", decision: "决策算账", sport: "耐力运动" };
  const SLOT_ACTION = {
    A: { label: "商业拆解", verb: "看对比账" }, B: { label: "思维导图", verb: "看导图" },
    C: { label: "通勤播客", verb: "听播客" }, D: { label: "互动工具", verb: "玩小工具" },
    E: { label: "精讲短片", verb: "看短片" }, F: { label: "自测题库", verb: "做自测" },
  };

  const ICONS = {
    refresh: '<path d="M21 12a9 9 0 1 1-2.64-6.36"/><polyline points="21 3 21 9 15 9"/>',
    lock: '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"/>',
    moon: '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>',
    gallery: '<rect x="3" y="3" width="7.5" height="7.5" rx="2"/><rect x="13.5" y="3" width="7.5" height="7.5" rx="2"/><rect x="3" y="13.5" width="7.5" height="7.5" rx="2"/><rect x="13.5" y="13.5" width="7.5" height="7.5" rx="2"/>',
    triage: '<rect x="5" y="4" width="14" height="16" rx="2.5"/><path d="M2 8v9a2 2 0 0 0 2 2M22 8v9a2 2 0 0 1-2 2"/>',
    starred: '<polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/>',
    note: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
    back: '<polyline points="15 18 9 12 15 6"/>',
    arrow: '<line x1="5" y1="12" x2="19" y2="12"/><polyline points="13 6 19 12 13 18"/>',
    target: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4.5"/><circle cx="12" cy="12" r="1.2" fill="currentColor"/>',
    map: '<circle cx="6" cy="12" r="2.4"/><circle cx="18" cy="6" r="2.4"/><circle cx="18" cy="18" r="2.4"/><path d="M8.4 11.1 15.6 7.1M8.4 12.9l7.2 4"/>',
    audio: '<path d="M3 18v-6a9 9 0 0 1 18 0v6"/><path d="M21 19a2 2 0 0 1-2 2h-1a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2h3zM3 19a2 2 0 0 0 2 2h1a2 2 0 0 0 2-2v-3a2 2 0 0 0-2-2H3z"/>',
    proto: '<rect x="3" y="4" width="18" height="16" rx="2.5"/><path d="M3 9.5h18M9 9.5V20"/>',
    play: '<polygon points="6 4 20 12 6 20 6 4"/>',
    quiz: '<circle cx="12" cy="12" r="9"/><path d="M9.5 9.5a2.5 2.5 0 0 1 5 .5c0 1.8-2.5 2-2.5 3.5"/><circle cx="12" cy="17" r="0.7" fill="currentColor"/>',
    spark: '<polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/>',
    deep: '<circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.65" y2="16.65"/><line x1="11" y1="8" x2="11" y2="14"/><line x1="8" y1="11" x2="14" y2="11"/>',
    trash: '<line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>',
    undo: '<polyline points="9 14 4 9 9 4"/><path d="M20 20v-7a4 4 0 0 0-4-4H4"/>',
    ext: '<path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/>',
    search: '<circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.65" y2="16.65"/>',
    share: '<circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><line x1="8.59" y1="13.51" x2="15.42" y2="17.49"/><line x1="15.41" y1="6.51" x2="8.59" y2="10.49"/>',
    rss: '<path d="M4 11a9 9 0 0 1 9 9"/><path d="M4 4a16 16 0 0 1 16 16"/><circle cx="5" cy="19" r="1.5" fill="currentColor"/>',
    starmap: '<circle cx="6" cy="17" r="2.2"/><circle cx="12" cy="7" r="2.2"/><circle cx="18.5" cy="15" r="2.2"/><path d="M7.6 15.2 10.6 9M13.6 8.8l3.5 4.4M8.2 16.6l8.1-1.2"/>',
    gpulab: '<rect x="5" y="5" width="14" height="14" rx="2"/><rect x="9" y="9" width="6" height="6"/><path d="M9 2v3M15 2v3M9 19v3M15 19v3M19 9h3M19 15h3M2 9h3M2 15h3"/>',
    ask: '<path d="M21 12a8.5 8.5 0 0 1-8.5 8.5c-1.5 0-2.9-.4-4.1-1.1L3 21l1.6-5.1A8.5 8.5 0 1 1 21 12z"/><path d="M9.6 9.4a2.4 2.4 0 0 1 4.6.8c0 1.4-2.1 1.7-2.1 2.9"/><circle cx="12" cy="16.2" r="0.6" fill="currentColor"/>',
    more: '<circle cx="5" cy="12" r="1.5" fill="currentColor"/><circle cx="12" cy="12" r="1.5" fill="currentColor"/><circle cx="19" cy="12" r="1.5" fill="currentColor"/>',
    plus: '<line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/>',
    collide: '<circle cx="9" cy="12" r="5.5"/><circle cx="15" cy="12" r="5.5"/>',
    shuffle: '<polyline points="16 3 21 3 21 8"/><line x1="4" y1="20" x2="21" y2="3"/><polyline points="21 16 21 21 16 21"/><line x1="15" y1="15" x2="21" y2="21"/><line x1="4" y1="4" x2="9" y2="9"/>',
    bolt: '<polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>',
    book: '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/>',
    table: '<rect x="3" y="4" width="18" height="16" rx="2"/><line x1="3" y1="10" x2="21" y2="10"/><line x1="9" y1="10" x2="9" y2="20"/>',
    cards: '<rect x="3" y="4" width="18" height="6.5" rx="2"/><rect x="3" y="13.5" width="18" height="6.5" rx="2"/>',
  };

  function icon(name, size) {
    const s = size || 15;
    return `<svg viewBox="0 0 24 24" width="${s}" height="${s}" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ""}</svg>`;
  }

  function esc(str) {
    return String(str || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  function fmtDur(sec) {
    const n = Number(sec) || 0;
    return n > 0 ? `${Math.floor(n / 60)}:${String(n % 60).padStart(2, "0")}` : "";
  }

  async function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
      return;
    }
    const ta = document.createElement("textarea");
    ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select(); document.execCommand("copy"); ta.remove();
  }

  function renderMasterBar(state) {
    const meta = (state.data && state.data.meta) || {};
    const m = meta.master_notebook;
    const mid = state.role !== "guest" ? meta.midterm : null;
    if ((!m || !m.url) && !(mid && mid.matrix_available)) return "";
    const labels = (m && Array.isArray(m.labels) && m.labels.length) ? m.labels.slice(0, 3).join(" / ") : "跨期知识聚合";
    const midBtn = (mid && mid.matrix_available)
      ? `<a class="master-btn soft" href="midterm.html">${mid.ready ? "半程 18 期大串烧" : `半程大表 (${mid.progress || 0}/18)`} ${icon("arrow", 12)}</a>`
      : "";
    const nbBtn = (m && m.url)
      ? `<a class="master-btn" href="${esc(m.url)}" target="_blank" rel="noopener noreferrer">总母库 ${icon("ext", 12)}</a>`
      : "";
    return `
      <div class="master-bar">
        <div class="master-info">
          <div class="master-kicker">36 期总合集</div>
          <div class="master-sub">已汇聚 <strong>${Number((m && m.source_count) || meta.progress || 0)}</strong> 篇真源 · ${esc(labels)}</div>
        </div>
        <div class="master-actions">${midBtn}${nbBtn}</div>
      </div>
    `;
  }

  function getCoverFile(it) {
    if (!it) return "";
    if (it.cover) return String(it.cover);
    const fimgs = it.flow_media && Array.isArray(it.flow_media.images) ? it.flow_media.images : [];
    if (fimgs[0] && fimgs[0].file) return String(fimgs[0].file);
    return (it.video && it.video.poster) ? String(it.video.poster) : "";
  }

  function renderCardStage(it) {
    const cover = getCoverFile(it);
    if (cover) {
      const dur = it.video ? fmtDur(it.video.duration_sec) : "";
      const badge = it.video
        ? `<span class="play-badge">${icon("play", 11)}${dur ? " " + dur : ""}</span>`
        : "";
      return `<div class="vcard-stage"><img class="vcard-poster" src="media/${encodeURIComponent(cover)}" alt="${esc(it.topic)}" loading="lazy" decoding="async">${badge}</div>`;
    }
    const mini = window.SBoxCharts.renderMini(it.visual);
    return mini ? `<div class="vcard-stage">${mini}</div>` : "";
  }

  function matchLocalQuery(it, q) {
    const m = q.match(/^(?:r|#)?0*(\d{1,3})$|^第\s*0*(\d{1,3})\s*期?$/i);
    if (m && Number(m[1] || m[2]) === Number(it.run_number)) return true;
    const v = it.visual || {};
    const hay = [
      it.topic, v.short_title, it.summary, v.for_you_one,
      ...(Array.isArray(v.for_you) ? v.for_you : []),
      it.google_service, it.reusable_workflow,
      PILLAR_LABEL[v.pillar] || "", (SLOT_ACTION[it.slot] && SLOT_ACTION[it.slot].label) || "",
    ].join(" ").toLowerCase();
    const tight = hay.replace(/\s+/g, "");
    return q.toLowerCase().split(/\s+/).filter(Boolean).every((t) => hay.includes(t) || tight.includes(t));
  }

  function buildWorkflowHtml(it) {
    const wfLinks = [];
    if (it.notebook && it.notebook.url) {
      wfLinks.push(`<a class="wf-link primary" href="${esc(it.notebook.url)}" target="_blank" rel="noopener noreferrer">打开语音互动笔记 ${icon("ext", 13)}</a>`);
    }
    if (it.docs_url) {
      wfLinks.push(`<a class="wf-link" href="${esc(it.docs_url)}" target="_blank" rel="noopener noreferrer">打开在线文档 ${icon("ext", 13)}</a>`);
    }
    if (it.pptx && it.pptx.file) {
      wfLinks.push(`<a class="wf-link" href="media/${encodeURIComponent(it.pptx.file)}" download>下载可编辑 PPT ${icon("ext", 13)}</a>`);
    }
    const wfLinksHtml = wfLinks.length ? `<div class="wf-links">${wfLinks.join("")}</div>` : "";
    if (!(it.reusable_workflow || wfLinks.length)) return "";
    return `<section class="wf-card">${it.reusable_workflow ? `<div class="wf-row"><span class="wf-k">复用方法</span><span class="wf-v">${esc(it.reusable_workflow)}</span></div>` : ""}${wfLinksHtml}</section>`;
  }

  function buildImagesCard(it) {
    if (Array.isArray(it.images) && it.images.length) {
      const sec = document.createElement("section");
      sec.className = "media-card";
      const pdfLink = (!it.slides && it.pdf) ? `<a class="ext-link" href="media/${encodeURIComponent(it.pdf.file)}" target="_blank" rel="noopener noreferrer">原版 PDF ${icon("ext", 13)}</a>` : "";
      sec.innerHTML = `<div class="media-head"><div class="media-label">${icon("spark", 15)} 配图与图卡</div>${pdfLink}</div><div class="art-gallery">${it.images.map((im) => `<a class="art-item" href="media/${encodeURIComponent(im.file)}" target="_blank" rel="noopener noreferrer"><img src="media/${encodeURIComponent(im.file)}" alt="${esc(im.label)}" loading="lazy" decoding="async"><span class="art-cap">${esc(im.label)}</span></a>`).join("")}</div>`;
      return sec;
    }
    if (!it.slides && it.pdf) {
      const sec = document.createElement("section");
      sec.className = "media-card";
      sec.innerHTML = `<div class="media-head"><div class="media-label">${icon("spark", 15)} 幻灯片 PDF</div><a class="ext-link" href="media/${encodeURIComponent(it.pdf.file)}" target="_blank" rel="noopener noreferrer">打开 PDF ${icon("ext", 13)}</a></div>`;
      return sec;
    }
    return null;
  }

  function buildDataTableCard(dt) {
    if (!dt || !Array.isArray(dt.headers) || !Array.isArray(dt.rows) || !dt.rows.length) return null;
    const sec = document.createElement("section");
    sec.className = "media-card";
    const headers = dt.headers;
    const rows = dt.rows;
    const useCardsDefault = headers.length >= 4 && window.innerWidth < 640;
    const toggleHtml = headers.length >= 4
      ? `<button type="button" class="icon-btn dt-mode-btn" data-dt-toggle title="${useCardsDefault ? "切为横滑表格" : "切为卡片视图"}" aria-label="${useCardsDefault ? "切为横滑表格" : "切为卡片视图"}">${icon(useCardsDefault ? "table" : "cards", 17)}</button>`
      : "";
    const cardsHtml = `
      <div class="dt-cards ${useCardsDefault ? "" : "hidden"}" data-dt-cards>
        ${rows.map((row) => {
          const title = row[0] || "";
          const fields = headers.slice(1).map((h, i) => {
            const val = row[i + 1];
            if (val === undefined || val === null || String(val).trim() === "") return "";
            return `<div class="dt-kv"><span class="dt-k">${esc(h)}</span><span class="dt-v">${esc(val)}</span></div>`;
          }).filter(Boolean).join("");
          return `<article class="dt-card"><div class="dt-card-title">${esc(title)}</div><div class="dt-kvs">${fields}</div></article>`;
        }).join("")}
      </div>
    `;
    const tableHtml = `
      <div class="table-wrap ${useCardsDefault ? "hidden" : ""}" data-dt-table>
        <table class="dt-table">
          <thead><tr>${headers.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead>
          <tbody>${rows.map((row) => `<tr>${row.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`).join("")}</tbody>
        </table>
      </div>
    `;
    sec.innerHTML = `<div class="media-head"><div class="media-label">${icon("target", 15)} ${esc(dt.name || "结构化对比表")}</div>${toggleHtml}</div>${cardsHtml}${tableHtml}`;
    const btn = sec.querySelector("[data-dt-toggle]");
    if (btn) {
      let cardMode = useCardsDefault;
      const cardsEl = sec.querySelector("[data-dt-cards]");
      const tableEl = sec.querySelector("[data-dt-table]");
      btn.addEventListener("click", () => {
        cardMode = !cardMode;
        cardsEl.classList.toggle("hidden", !cardMode);
        tableEl.classList.toggle("hidden", cardMode);
        btn.innerHTML = icon(cardMode ? "table" : "cards", 17);
        const lbl = cardMode ? "切为横滑表格" : "切为卡片视图";
        btn.title = lbl;
        btn.setAttribute("aria-label", lbl);
      });
    }
    return sec;
  }

  function buildShortsCard(shorts) {
    if (!Array.isArray(shorts) || !shorts.length) return null;
    const sec = document.createElement("section");
    sec.className = "media-card";
    sec.innerHTML = `<div class="media-head"><div class="media-label">${icon("play", 15)} 9:16 竖屏金句短片（${shorts.length} 支）</div></div><div class="shorts-grid">${shorts.map((s) => {
      const posterAttr = s.poster ? ` poster="media/${encodeURIComponent(s.poster)}"` : "";
      const dur = s.duration_sec ? `${Math.round(Number(s.duration_sec))}s` : "";
      return `<div class="short-card"><video class="short-video" controls playsinline preload="none"${posterAttr} src="media/${encodeURIComponent(s.file)}"></video><div class="short-meta"><div class="short-title">${esc(s.title || "高光短片")}</div>${s.quote ? `<div class="short-quote">${esc(s.quote)}</div>` : ""}${dur ? `<div class="short-tag lab-mono">${esc(dur)}${s.resolution ? " · " + esc(s.resolution) : ""}</div>` : ""}</div></div>`;
    }).join("")}</div>`;
    return sec;
  }

  function keepCollapsedDetailsInView(detailsEl) {
    if (!detailsEl || detailsEl.open) return;
    const topH = parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--topbar-h")) || 55;
    const top = detailsEl.getBoundingClientRect().top;
    if (top < topH + 4) {
      window.scrollTo({ top: Math.max(0, window.scrollY + top - topH - 12), behavior: "instant" });
    }
  }

  function mountAppendix(appMount, it, api, renderMarkdown) {
    appMount.innerHTML = "";
    const bindHint = (d) => {
      d.addEventListener("toggle", () => {
        const hint = d.querySelector("summary > span:last-child");
        if (hint) hint.textContent = d.open ? "收起" : "展开";
        if (!d.open) keepCollapsedDetailsInView(d);
      });
    };
    (it.sources || []).forEach((src, sIdx) => {
      const d = document.createElement("details");
      d.className = "appendix-details";
      const bodyHtml = src.markdown ? renderMarkdown(src.markdown) : '<p class="fb-sub">正在加载参考原文...</p>';
      d.innerHTML = `<summary><span>参考原文：${esc(src.title)}</span><span class="top-count" style="margin:0;">展开</span></summary><div class="appendix-body prose">${bodyHtml}</div>`;
      bindHint(d);
      if (src.lazy && !src.markdown) {
        d.addEventListener("toggle", async () => {
          if (!d.open || it._sourcesFullLoaded) return;
          try {
            it._sourcesPromise = it._sourcesPromise || api(`api/item/${it.run_number}/sources`).then((r) => r.json());
            const sRes = await it._sourcesPromise;
            it._sourcesFullLoaded = true;
            const list = Array.isArray(sRes.sources) ? sRes.sources : [];
            it.sources = list;
            appMount.querySelectorAll(".appendix-details[data-src-idx]").forEach((el) => {
              const idx = Number(el.dataset.srcIdx);
              const md = (list[idx] && list[idx].markdown) || "";
              const box = el.querySelector(".appendix-body");
              if (box) box.innerHTML = renderMarkdown(md);
            });
          } catch (_) {
            const box = d.querySelector(".appendix-body");
            if (box) box.innerHTML = '<p class="fb-sub">参考原文加载失败，请重试。</p>';
          }
        });
        d.dataset.srcIdx = String(sIdx);
      }
      appMount.appendChild(d);
    });
    if (it.cost_note) {
      const d = document.createElement("details");
      d.className = "appendix-details";
      d.innerHTML = `<summary><span>制作与耗时记录</span><span class="top-count" style="margin:0;">展开</span></summary><div class="appendix-body">${esc(it.cost_note)}</div>`;
      bindHint(d);
      appMount.appendChild(d);
    }
  }

  function renderQuickBar(it, state) {
    const playBtn = (it.audio && it.audio.file)
      ? `<button type="button" class="qt-btn ico-only ${window.SBoxPlayer && window.SBoxPlayer.isPlayingRun(it.run_number) ? "playing" : ""}" data-play-run="${it.run_number}" title="听这期播客" aria-label="听这期播客">${icon("audio", 16)}</button>`
      : "";
    if (state.role === "guest") {
      return `<div class="card-triage-bar guest"><div class="qt-group">${playBtn}</div><span class="vcard-action" aria-label="打开">${icon("arrow", 16)}</span></div>`;
    }
    const rating = (it.feedback && it.feedback.rating) || "";
    if (state.filter === "dismissed") {
      return `<div class="card-triage-bar"><div class="qt-group"><button type="button" class="qt-btn ico-only" data-qt="restore" data-run="${it.run_number}" title="放回画廊" aria-label="放回画廊">${icon("undo", 16)}</button></div><span class="vcard-action" aria-label="打开">${icon("arrow", 16)}</span></div>`;
    }
    return `
      <div class="card-triage-bar">
        <div class="qt-group">
          ${playBtn}
          <button type="button" class="qt-btn ico-only ${rating === "spark" ? "active" : ""}" data-qt="spark" data-run="${it.run_number}" title="喜欢" aria-label="喜欢">${icon("spark", 16)}</button>
          <button type="button" class="qt-btn ico-only ${rating === "deep" ? "active" : ""}" data-qt="deep" data-run="${it.run_number}" title="想深挖" aria-label="想深挖">${icon("deep", 16)}</button>
          <button type="button" class="qt-btn ico-only danger" data-qt="dismiss" data-run="${it.run_number}" title="跳过移出" aria-label="跳过移出">${icon("trash", 16)}</button>
        </div>
        <span class="vcard-action" aria-label="看完整内容">${icon("arrow", 16)}</span>
      </div>`;
  }

  function buildHeroHtml(latest, state) {
    const v = latest.visual || {};
    const pillar = PILLAR_LABEL[v.pillar] || "精选";
    const sInfo = SLOT_ACTION[latest.slot] || { label: "精选" };
    const dur = latest.video ? fmtDur(latest.video.duration_sec) : latest.audio ? fmtDur(latest.audio.duration_sec) : "";
    const heroCover = getCoverFile(latest);
    const heroBadge = latest.video ? `<span class="play-badge">${icon("play", 11)}${dur ? " " + dur : ""}</span>` : "";
    const rightVisual = heroCover
      ? `<div class="hero-media"><img src="media/${encodeURIComponent(heroCover)}" alt="${esc(latest.topic)}" decoding="async" fetchpriority="high">${heroBadge}</div>`
      : `<div class="vcard-stage">${window.SBoxCharts.renderMini(v)}</div>`;
    return `
      <article class="hero-card" data-run="${latest.run_number}" tabindex="0" role="button">
        <div class="hero-copy">
          <div class="hero-kicker"><span>最新第 ${latest.run_number} 期</span><span class="sep">·</span><span>${esc(pillar)}</span><span class="sep">·</span><span>${esc(sInfo.label)}</span></div>
          <h1 class="hero-title">${esc(v.short_title || latest.topic)}</h1>
          <p class="hero-for-you">${esc(v.for_you_one || latest.summary || "")}</p>
          ${renderQuickBar(latest, state)}
        </div>
        ${rightVisual}
      </article>
    `;
  }

  function buildFeedCardHtml(it, state, hit) {
    const v = it.visual || {};
    const pillar = PILLAR_LABEL[v.pillar] || "精选";
    const sInfo = SLOT_ACTION[it.slot] || { label: "读物" };
    const hitHtml = (hit && hit.snippet) ? `<div class="search-hit-chip"><b>${esc(hit.field || "命中")}</b>${esc(hit.snippet)}</div>` : "";
    return `
      <article class="vcard" data-run="${it.run_number}" tabindex="0" role="button">
        ${renderCardStage(it)}
        <div class="vcard-head"><span class="vcard-pillar">${esc(pillar)} · ${esc(sInfo.label)}</span><span class="mono">第 ${it.run_number} 期</span></div>
        <h2 class="vcard-title">${esc(v.short_title || it.topic)}</h2>
        ${hitHtml}
        <p class="vcard-benefit">${esc(v.for_you_one || it.summary || "")}</p>
        ${renderQuickBar(it, state)}
      </article>
    `;
  }

  function extractShareFromHash() {
    const raw = (location.hash || "").replace(/^#/, "");
    if (!raw) return null;
    const parts = raw.split("&");
    let share = "";
    const keep = [];
    for (const p of parts) {
      const m = p.match(/^(?:share|s)=(.+)$/);
      if (m) share = decodeURIComponent(m[1]).trim();
      else if (p) keep.push(p);
    }
    if (!share) return null;
    try { sessionStorage.setItem("sbox_guest_share_tok", share); } catch (_) {}
    history.replaceState(null, "", location.pathname + (keep.length ? "#" + keep.join("&") : ""));
    return share;
  }

  window.SBoxHelpers = {
    PILLAR_LABEL, SLOT_ACTION, ICONS, icon, esc, fmtDur, copyText, keepCollapsedDetailsInView,
    renderMasterBar, renderCardStage, matchLocalQuery, buildWorkflowHtml,
    buildImagesCard, buildDataTableCard, buildShortsCard, mountAppendix,
    renderQuickBar, buildHeroHtml, buildFeedCardHtml, extractShareFromHash,
  };
})();
