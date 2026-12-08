/* Finale Anthology & Guest Showcase controller (440x956 & 390x844 mobile-first, role-aware owner/guest UI). */
(function () {
  const S = { tab: "toc", slot: "ALL", q: "", data: null, role: "owner", showAllShorts: false };
  const titleEl = document.getElementById("anth-title");
  const exportBtn = document.getElementById("anth-export-btn");
  const segEl = document.getElementById("anth-seg");
  const starTab = document.getElementById("anth-tab-star");
  const pill = document.getElementById("anth-prog-pill");
  const hero = document.getElementById("anth-hero");
  const stage = document.getElementById("anth-stage");
  const esc = (v) => String(v || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const mediaUrl = (f) => {
    const clean = String(f || "").trim().replace(/^\/+/, "").replace(/^media\//, "");
    return clean ? "media/" + clean.split("/").filter(Boolean).map(encodeURIComponent).join("/") : "";
  };
  function idbSub(mode, key, val) {
    if (typeof indexedDB === "undefined") return Promise.resolve(null);
    return new Promise((resolve) => {
      try {
        const open = indexedDB.open("sbox-idb-v1", 1);
        open.onupgradeneeded = () => { if (!open.result.objectStoreNames.contains("kv")) open.result.createObjectStore("kv"); };
        open.onerror = () => resolve(null);
        open.onsuccess = () => {
          const tx = open.result.transaction("kv", mode === "set" ? "readwrite" : "readonly");
          const store = tx.objectStore("kv");
          const req = mode === "set" ? store.put(val, key) : store.get(key);
          req.onsuccess = () => resolve(mode === "set" ? true : (req.result || null));
          req.onerror = () => resolve(null);
        };
      } catch (_) { resolve(null); }
    });
  }

  function applyRoleUI() {
    const isGuest = S.role === "guest";
    document.title = isGuest ? "合集与金句短片" : "36 期灵感盒典藏年鉴";
    if (titleEl) titleEl.textContent = isGuest ? "合集与金句短片" : "合集总览";
    if (exportBtn) exportBtn.style.display = isGuest ? "none" : "";
    if (starTab) starTab.style.display = isGuest ? "none" : "";
    if (segEl) segEl.classList.toggle("cols3", isGuest);
    if (isGuest && S.tab === "star") S.tab = "toc";
  }

  function renderHero() {
    const m = (S.data && S.data.meta) || {};
    const toc = (S.data && Array.isArray(S.data.toc)) ? S.data.toc : [];
    const mc = (S.data && S.data.media_collection) || {};
    const clipCnt = Array.isArray(mc.clips) ? mc.clips.length : Number(m.total_clips || 0);
    const shortCnt = Array.isArray(mc.shorts) ? mc.shorts.length : Number(m.total_shorts || 0);
    if (S.role === "guest") {
      const cnt = toc.length || Number(m.completed_runs || 0);
      pill.textContent = `${cnt} 期精选`;
      hero.innerHTML = `
        <div class="anth-head">
          <span class="anth-h">灵感盒合集与金句短片</span>
          <span class="anth-pill soft">持续更新</span>
        </div>
        <div class="anth-kpis">
          <div class="anth-kpi"><div class="anth-k">已收录期数</div><div class="anth-v acc anth-mono">${cnt}</div></div>
          <div class="anth-kpi"><div class="anth-k">高光金句</div><div class="anth-v anth-mono">${clipCnt}</div></div>
          <div class="anth-kpi"><div class="anth-k">竖屏短片</div><div class="anth-v anth-mono">${shortCnt}</div></div>
        </div>
      `;
      return;
    }
    const comp = Number(m.completed_runs || 0);
    const maxR = Number(m.max_runs || 36);
    const pct = Number(m.progress_pct || 0);
    pill.textContent = m.is_finale ? "36/36 收官" : `${comp}/${maxR} 期`;
    const modeTag = m.is_finale ? "已满 36 期" : `剩余 ${Math.max(0, maxR - comp)} 期`;
    hero.innerHTML = `
      <div class="anth-head">
        <span class="anth-h">36 期灵感合集</span>
        <span class="anth-pill ${m.is_finale ? "" : "soft"}">${esc(modeTag)}</span>
      </div>
      <div class="anth-bar"><div style="width:${Math.min(100, pct)}%"></div></div>
      <div class="anth-kpis">
        <div class="anth-kpi"><div class="anth-k">完成进度</div><div class="anth-v acc anth-mono">${comp}/${maxR}</div></div>
        <div class="anth-kpi"><div class="anth-k">高光金句</div><div class="anth-v anth-mono">${clipCnt}</div></div>
        <div class="anth-kpi"><div class="anth-k">竖屏短片</div><div class="anth-v anth-mono">${shortCnt}</div></div>
      </div>
    `;
  }

  function buildTocRowsHtml() {
    const isGuest = S.role === "guest";
    const toc = (S.data && Array.isArray(S.data.toc)) ? S.data.toc : [];
    const filtered = toc.filter((it) => {
      if (S.slot !== "ALL" && it.slot !== S.slot) return false;
      if (S.q) {
        const hay = `${it.tag} ${it.topic} ${it.summary} ${it.slot_name || ""}`.toLowerCase();
        if (!hay.includes(S.q)) return false;
      }
      return true;
    });
    return filtered.map((it) => {
      const tags = [
        !isGuest && it.rating === "spark" && '<span class="anth-pill">觉得好</span>',
        !isGuest && it.rating === "deep" && '<span class="anth-pill">重点深挖</span>',
        it.clip_count && `<span class="anth-pill soft anth-mono">${it.clip_count} 金句</span>`,
        it.short_count && `<span class="anth-pill soft anth-mono">${it.short_count} 短片</span>`,
      ].filter(Boolean).join("");
      return `<a class="toc-row" href="./${esc(it.web_hash || "")}">
        <div class="toc-top"><span class="toc-tag anth-mono">${esc(it.tag)} · ${esc(it.slot_name)}</span><span class="toc-badges">${tags}</span></div>
        <div class="toc-title">${esc(it.topic)}</div>
        <div class="toc-sum">${esc(it.summary)}</div>
      </a>`;
    }).join("") || '<div class="anth-empty">没有找到匹配的期次。</div>';
  }

  function renderToc() {
    const toc = (S.data && Array.isArray(S.data.toc)) ? S.data.toc : [];
    const pillars = (S.data && Array.isArray(S.data.pillars)) ? S.data.pillars : [];
    const chips = [`<button type="button" class="anth-fchip ${S.slot === "ALL" ? "active" : ""}" data-slot="ALL">全部 ${toc.length}</button>`]
      .concat(pillars.map((p) => `<button type="button" class="anth-fchip ${S.slot === p.slot ? "active" : ""}" data-slot="${esc(p.slot)}">${esc(p.name)} ${p.count}</button>`))
      .join("");

    stage.innerHTML = `
      <div class="anth-card">
        <div class="anth-filter-row">${chips}</div>
        <input id="anth-q" class="anth-search" type="search" value="${esc(S.q)}" placeholder="搜索期号或主题...">
        <div class="toc-list" id="anth-toc-list">${buildTocRowsHtml()}</div>
      </div>
    `;
    const listEl = document.getElementById("anth-toc-list");
    stage.querySelectorAll("[data-slot]").forEach((b) => b.addEventListener("click", () => {
      S.slot = b.dataset.slot;
      stage.querySelectorAll("[data-slot]").forEach((x) => x.classList.toggle("active", x === b));
      if (listEl) listEl.innerHTML = buildTocRowsHtml();
    }));
    const qEl = document.getElementById("anth-q");
    if (qEl) {
      qEl.addEventListener("input", (ev) => {
        S.q = ev.target.value.trim().toLowerCase();
        if (listEl) listEl.innerHTML = buildTocRowsHtml();
      });
    }
  }

  function renderBench() {
    const isGuest = S.role === "guest";
    const pillars = (S.data && Array.isArray(S.data.pillars)) ? S.data.pillars : [];
    const lb = (!isGuest && S.data && S.data.gpu_leaderboard) || {};
    const rows = Array.isArray(lb.benchmarks) ? lb.benchmarks : [];
    const pHtml = pillars.map((p) => `
      <div class="p-bar">
        <span class="p-lbl">${esc(p.name)}</span>
        <div class="p-track"><div style="width:${Math.min(100, Number(p.pct || 0))}%"></div></div>
        <span class="p-val anth-mono">${p.count} 期</span>
      </div>
    `).join("") || '<div class="anth-empty">主题分布整理中。</div>';
    const tRows = rows.map((b) => `
      <tr>
        <td class="m-cell"><strong>${esc(String(b.model || "").split("/").pop())}</strong><div class="m-sub anth-mono">${esc(b.mode || "")}</div></td>
        <td class="anth-mono"><strong>${b.accuracy_pct != null ? Number(b.accuracy_pct).toFixed(1) + "%" : "-"}</strong></td>
        <td class="anth-mono">${b.peak_vram_gb != null ? Number(b.peak_vram_gb).toFixed(1) + "G" : "-"}</td>
        <td class="anth-mono">${b.tok_s != null ? Number(b.tok_s).toFixed(1) + "/s" : "-"}</td>
      </tr>
    `).join("");
    stage.innerHTML = `
      <div class="anth-card"><div class="anth-head"><span class="anth-h">主题分布</span></div>${pHtml}</div>
      ${(!isGuest && tRows) ? `<details class="anth-fold" style="margin-top:10px;">
        <summary><span>模型实测成绩单</span><span class="anth-pill soft anth-mono">${rows.length} 组</span></summary>
        <div class="anth-fold-body"><div class="lab-tbl-wrap"><table class="lab-tbl"><thead><tr><th>模型</th><th>准确率</th><th>显存</th><th>速度</th></tr></thead><tbody>${tRows}</tbody></table></div></div>
      </details>` : ""}
    `;
  }

  function renderStar() {
    if (S.role === "guest") { S.tab = "toc"; renderToc(); return; }
    const sm = (S.data && S.data.starmap_highlights) || {};
    const cross = Array.isArray(sm.crossovers) ? sm.crossovers : [];
    const rows = cross.map((c, i) => `
      <div class="evo-item">
        <div class="evo-top"><span class="evo-title">${i + 1}. 《${esc(c.box_title)}》 × 《${esc(c.legacy_title)}》</span><span class="anth-pill anth-mono">${Math.round(Number(c.similarity || 0) * 100)}%</span></div>
      </div>
    `).join("") || '<div class="anth-empty">跨界发现整理中。</div>';
    stage.innerHTML = `
      <div class="anth-card">
        <div class="anth-head">
          <span class="anth-h">意外撞上的跨界笔记</span>
          <a class="anth-pill-btn" href="starmap.html">逛星图</a>
        </div>
        <div class="lab-sub">已收录 ${Number(sm.total_notes || 0)} 份资料 · ${Number(sm.cluster_count || 0)} 个主题簇</div>
        <div class="evo-list">${rows}</div>
      </div>
    `;
  }

  function renderMedia() {
    const mc = (S.data && S.data.media_collection) || {};
    const shorts = Array.isArray(mc.shorts) ? mc.shorts : [];
    const clips = Array.isArray(mc.clips) ? mc.clips : [];
    stage.innerHTML = "";

    if (shorts.length) {
      const sc = document.createElement("div");
      sc.className = "anth-card";
      const shown = S.showAllShorts ? shorts : shorts.slice(0, 6);
      const itemsHtml = shown.map((s) => {
        const poster = s.poster ? mediaUrl(s.poster) : "";
        const vurl = mediaUrl(s.file);
        const rtag = s.run_number ? `R${String(s.run_number).padStart(2, "0")}` : "高光";
        const box = poster
          ? `<button type="button" class="short-stage" data-play-short="${esc(vurl)}" data-poster="${esc(poster)}" aria-label="播放 ${esc(s.title)}"><img class="short-poster" src="${esc(poster)}" alt="${esc(s.title)}" loading="lazy" decoding="async"><span class="short-play-ico" aria-hidden="true"><svg viewBox="0 0 24 24"><polygon points="8 5 19 12 8 19 8 5"/></svg></span></button>`
          : `<video class="short-video" controls playsinline preload="none" src="${esc(vurl)}"></video>`;
        return `<div class="short-card">${box}<div class="short-meta"><div class="short-head"><span class="lab-pill lab-mono">${esc(rtag)}</span><span class="lab-pill soft lab-mono">${s.duration_sec || 30}s</span></div><div class="short-title">${esc(s.title)}</div></div></div>`;
      }).join("");
      const moreBtn = (!S.showAllShorts && shorts.length > 6)
        ? `<button type="button" class="anth-fchip" id="anth-more-shorts" style="width:100%;">展开全部 ${shorts.length} 支短片</button>`
        : "";
      sc.innerHTML = `<div class="anth-head"><span class="anth-h">竖屏金句短片</span><span class="anth-pill anth-mono">${shorts.length} 支</span></div><div class="shorts-grid">${itemsHtml}</div>${moreBtn}`;
      stage.appendChild(sc);
      const mb = sc.querySelector("#anth-more-shorts");
      if (mb) mb.addEventListener("click", () => { S.showAllShorts = true; renderMedia(); });
    }

    const cc = document.createElement("div");
    cc.className = "anth-card";
    cc.style.marginTop = shorts.length ? "10px" : "0";
    cc.innerHTML = `<div class="anth-head"><span class="anth-h">30 秒高光金句</span><span class="anth-pill anth-mono">${clips.length} 段</span></div><div class="clip-list" id="anth-clips"></div>`;
    const clist = cc.querySelector("#anth-clips");
    if (clips.length && window.SBoxGpuLab) {
      clips.slice(0, 18).forEach((c) => clist.appendChild(window.SBoxGpuLab.buildClipRow(c, { runNumber: c.run_number, topic: c.topic })));
      if (clips.length > 18) {
        const more = document.createElement("button");
        more.type = "button";
        more.className = "anth-fchip";
        more.style.width = "100%";
        more.textContent = `展开其余 ${clips.length - 18} 段金句`;
        more.addEventListener("click", () => {
          more.remove();
          clips.slice(18).forEach((c) => clist.appendChild(window.SBoxGpuLab.buildClipRow(c, { runNumber: c.run_number, topic: c.topic })));
        });
        cc.appendChild(more);
      }
    } else {
      clist.innerHTML = '<div class="anth-empty">高光金句整理中。</div>';
    }
    stage.appendChild(cc);
  }

  function render() {
    if (window.SBoxGpuLab) window.SBoxGpuLab.stopAll();
    document.querySelectorAll(".anth-tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === S.tab));
    if (S.tab === "toc") renderToc();
    else if (S.tab === "bench") renderBench();
    else if (S.tab === "star") renderStar();
    else renderMedia();
  }

  stage.addEventListener("click", (ev) => {
    const playBtn = ev.target.closest("[data-play-short]");
    if (!playBtn) return;
    if (window.SBoxGpuLab) window.SBoxGpuLab.stopAll();
    stage.querySelectorAll("video").forEach((v) => { if (!v.paused) { try { v.pause(); } catch (_) {} } });
    const vid = document.createElement("video");
    vid.className = "short-video"; vid.controls = true; vid.playsInline = true; vid.autoplay = true;
    if (playBtn.dataset.poster) vid.poster = playBtn.dataset.poster;
    vid.src = playBtn.dataset.playShort;
    playBtn.replaceWith(vid);
    vid.play().catch(() => {});
  });

  document.querySelectorAll(".anth-tab").forEach((b) => b.addEventListener("click", () => { S.tab = b.dataset.tab; render(); }));

  function anthSig(d) {
    if (!d) return "";
    const m = d.meta || {};
    return `${d.role || ""}|${m.generated_at || ""}|${(d.toc || []).length}|${m.total_clips || 0}|${m.total_shorts || 0}`;
  }

  function applyAnthData(d) {
    S.data = d;
    S.role = d && d.role === "guest" ? "guest" : "owner";
    applyRoleUI();
    renderHero();
    render();
  }

  async function load() {
    let cachedSig = "";
    const cached = await idbSub("get", "sub:anthology");
    if (cached && cached.meta) {
      cachedSig = anthSig(cached);
      applyAnthData(cached);
    }
    try {
      const bootP = window.__anthBoot || null;
      window.__anthBoot = null;
      const r = (bootP ? await bootP : null) || await fetch("api/anthology", { credentials: "same-origin" });
      if (r.status === 401) { location.href = "./"; return; }
      if (r.status === 403) {
        stage.innerHTML = '<div class="anth-card"><div class="anth-empty">当前账号无权查看合集内容。</div></div>';
        return;
      }
      const fresh = await r.json();
      idbSub("set", "sub:anthology", fresh);
      if (anthSig(fresh) !== cachedSig) applyAnthData(fresh);
    } catch (_) {
      if (!S.data) stage.innerHTML = '<div class="anth-card"><div class="anth-empty">合集加载失败，请刷新重试。</div></div>';
    }
  }
  load();
})();
