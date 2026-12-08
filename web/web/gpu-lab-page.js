/* GPU Compute Lab showcase page controller (440x956 & 390x844 mobile-first, authenticated via /box/ cookie). */
(function () {
  const S = { tab: "llm", clipEp: "ALL", lab: null, box: null };
  const statusPill = document.getElementById("lab-status-pill");
  const cuPanel = document.getElementById("cu-panel");
  const stage = document.getElementById("tab-stage");
  const lb = document.getElementById("lab-lb");
  const lbImg = document.getElementById("lab-lb-img");
  const lbCap = document.getElementById("lab-lb-cap");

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

  function openLightbox(src, cap) {
    lbImg.src = src;
    lbCap.textContent = cap || "";
    lb.classList.add("open");
  }
  lb.addEventListener("click", () => { lb.classList.remove("open"); lbImg.src = ""; });

  function renderCuPanel() {
    const lab = S.lab || {};
    const comp = lab.compute || lab.ledger || {};
    const probes = Array.isArray(comp.accelerators) ? comp.accelerators
      : (Array.isArray(lab.hardware_probe) ? lab.hardware_probe : []);
    const cur = Number(comp.current_cu);
    const used = Number(comp.used_cu);
    const init = Number(comp.initial_cu);
    const curTxt = Number.isFinite(cur) && cur > 0 ? cur.toFixed(1) : (Number.isFinite(init) && init > 0 ? init.toFixed(1) : "--");
    const usedTxt = Number.isFinite(used) ? used.toFixed(1) : "0.0";
    const active = Number(comp.active_assignments || 0);
    statusPill.textContent = active === 0 ? "已停机省电" : `运行中 ${active}`;
    statusPill.className = `lab-pill lab-mono ${active === 0 ? "" : "warn"}`;

    // Show only available tiers inside a compact collapsible disclosure (remove crossed-out unavailable clutter)
    const availProbes = probes.filter((p) => p.available !== false);
    const hwHtml = availProbes.length
      ? availProbes.map((p) => {
          const lbl = p.label || p.tier || p.name || p.gpu_name || "GPU";
          const rate = p.cu_per_hr ? ` · ${Number(p.cu_per_hr).toFixed(2)}/h` : "";
          return `<span class="hw-chip lab-mono">${esc(lbl)}${rate}</span>`;
        }).join("")
      : '<span class="hw-chip lab-mono">A100 · 8.16/h</span><span class="hw-chip lab-mono">L4 · 2.33/h</span><span class="hw-chip lab-mono">T4 · 1.24/h</span>';

    const st = lab.starmap || {};
    const nCnt = st.note_count || st.total_notes;
    const cCnt = st.cluster_count || st.clusters;
    const stTxt = nCnt ? `${nCnt} 份·${cCnt || 0} 簇` : "去查看";
    cuPanel.innerHTML = `
      <div class="cu-grid">
        <div class="cu-box"><div class="cu-k">剩余算力 CU</div><div class="cu-v acc lab-mono">${curTxt}</div></div>
        <div class="cu-box"><div class="cu-k">累计实耗</div><div class="cu-v lab-mono">${usedTxt}</div></div>
        <a class="cu-box" href="starmap.html"><div class="cu-k">全库星图</div><div class="cu-v sm lab-mono">${esc(stTxt)}</div></a>
      </div>
      <details class="hw-fold">
        <summary><span>可用显卡费率（${availProbes.length || 3} 档）</span><span>展开</span></summary>
        <div class="hw-strip">${hwHtml}</div>
      </details>
    `;
  }

  function renderLlmTab() {
    const b = (S.lab && (S.lab.llm_eval || S.lab.llm_bench)) || {};
    const models = Array.isArray(b.benchmarks) ? b.benchmarks : (Array.isArray(b.models) ? b.models : []);
    const charts = Array.isArray(b.charts) ? b.charts : [];
    const qas = Array.isArray(b.open_nlm_qa) ? b.open_nlm_qa : (Array.isArray(b.rag_qa) ? b.rag_qa : []);
    const parts = [];

    const w4Q2 = window.SBoxGpuLabW4 ? window.SBoxGpuLabW4.renderQloraV2Html(S.lab) : "";
    if (w4Q2) parts.push(w4Q2);

    if (models.length) {
      const rows = models.map((m) => {
        const modeTxt = m.mode || [m.quant, m.cot === true ? "CoT" : (m.cot === false ? "直答" : "")].filter(Boolean).join(" · ") || "-";
        const acc = m.accuracy_pct != null ? m.accuracy_pct : m.acc_pct;
        const vram = m.peak_vram_gb != null ? m.peak_vram_gb : m.vram_gb;
        const sec = m.avg_sec != null ? m.avg_sec : m.sec_per_q;
        const mName = String(m.model || "").replace(/^.*\//, "");
        return `<tr>
          <td class="m-cell"><strong>${esc(mName)}</strong><div class="m-sub lab-mono">${esc(modeTxt)}</div></td>
          <td class="lab-mono"><strong>${acc != null ? Number(acc).toFixed(1) + "%" : "-"}</strong></td>
          <td class="lab-mono">${vram != null ? Number(vram).toFixed(1) + "G" : "-"}</td>
          <td class="lab-mono">${m.tok_s != null ? Number(m.tok_s).toFixed(1) + "/s" : (sec != null ? Number(sec).toFixed(1) + "s" : "-")}</td>
        </tr>`;
      }).join("");
      parts.push(`<details class="lab-fold">
        <summary><span>A100 开源模型基线成绩</span><span class="lab-pill soft lab-mono">${models.length} 组</span></summary>
        <div class="lab-fold-body">
          ${b.summary ? `<div class="lab-sub">${esc(b.summary)}</div>` : ""}
          <div class="lab-tbl-wrap"><table class="lab-tbl"><thead><tr><th>模型 / 配置</th><th>准确率</th><th>显存</th><th>速度</th></tr></thead><tbody>${rows}</tbody></table></div>
        </div>
      </details>`);
    }

    if (charts.length) {
      const figs = charts.map((c) => {
        const src = mediaUrl(c.file);
        return `<figure class="lab-fig" data-lb="${esc(src)}" data-cap="${esc(c.title || c.caption || "")}"><img src="${esc(src)}" alt="${esc(c.title || "")}" loading="lazy" decoding="async" onerror="this.closest('.lab-fig').style.display='none'"><figcaption class="lab-fig-cap">${esc(c.title || c.caption || c.file)}</figcaption></figure>`;
      }).join("");
      parts.push(`<details class="lab-fold">
        <summary><span>压测与检索对比图</span><span class="lab-pill soft lab-mono">${charts.length} 张</span></summary>
        <div class="lab-fold-body"><div class="lab-img-grid">${figs}</div></div>
      </details>`);
    }

    if (qas.length) {
      const qaHtml = qas.map((q, idx) => {
        const cites = (Array.isArray(q.cited_notes) ? q.cited_notes : (Array.isArray(q.citations) ? q.citations : []))
          .map((c) => `<span class="cite-chip">${esc(c)}</span>`).join("");
        const lat = q.rag_sec != null ? q.rag_sec : q.latency_sec;
        const badge = q.hit_rate_note || (q.rag_hit === false ? "待核" : "命中");
        const ragAns = q.rag_answer || q.open_rag_answer || "";
        return `<details class="qa-item">
          <summary class="qa-sum-col">
            <span class="qa-q-title">${String(idx + 1).padStart(2, "0")}. ${esc(q.question)}</span>
            <span class="lab-pill wrap lab-mono">${esc(badge)}${lat ? " · " + Number(lat).toFixed(1) + "s" : ""}</span>
          </summary>
          <div class="qa-body">
            <div class="qa-box rag"><div class="qa-lbl">带出处问答</div><div>${esc(ragAns)}</div>${cites ? `<div class="cite-row">${cites}</div>` : ""}</div>
            ${q.bare_answer ? `<div class="qa-box"><div class="qa-lbl bare">裸答对照</div><div>${esc(q.bare_answer)}</div></div>` : ""}
          </div>
        </details>`;
      }).join("");
      parts.push(`<details class="lab-fold">
        <summary><span>全库开源问答留档</span><span class="lab-pill soft lab-mono">${qas.length} 问</span></summary>
        <div class="lab-fold-body">${qaHtml}</div>
      </details>`);
    }

    const w3 = window.SBoxGpuLabW3 ? window.SBoxGpuLabW3.renderQloraVlmHtml(S.lab) : { html: "" };
    if (w3.html) parts.push(w3.html);
    stage.innerHTML = parts.length ? parts.join("") : '<div class="lab-card"><div class="lab-empty">模型实测数据同步中。</div></div>';
  }

  function renderLoraTab() {
    const ls = (S.lab && (S.lab.lora_visuals || S.lab.lora_studio)) || {};
    const abSingle = ls.ab_compare && ls.ab_compare.file ? [ls.ab_compare] : (Array.isArray(ls.ab_compare) ? ls.ab_compare : []);
    const pairs = Array.isArray(ls.ab_pairs) ? ls.ab_pairs : [];
    const gal = Array.isArray(ls.gallery) ? ls.gallery : [];
    const parts = [];

    const w4Lora = window.SBoxGpuLabW4 ? window.SBoxGpuLabW4.renderLoraV2UpgradeHtml(S.lab) : "";
    if (w4Lora) parts.push(w4Lora);

    const abBlocks = [];
    abSingle.forEach((ab) => {
      if (!ab || !ab.file) return;
      const src = mediaUrl(ab.file);
      abBlocks.push(`<figure class="lab-fig" data-lb="${esc(src)}" data-cap="${esc(ab.caption || ab.title || "")}"><img src="${esc(src)}" alt="${esc(ab.title || "对比")}" loading="lazy" decoding="async"><figcaption class="lab-fig-cap">${esc(ab.title || "同种子对比")}</figcaption></figure>`);
    });
    pairs.forEach((p, idx) => {
      if (p.before_file && p.after_file) {
        const bf = mediaUrl(p.before_file), af = mediaUrl(p.after_file);
        abBlocks.push(`<div class="ab-pair"><div class="lab-sub"><strong>#${idx + 1}</strong> ${esc(p.prompt || "")}</div><div class="ab-grid"><div class="ab-col" data-lb="${esc(bf)}" data-cap="训练前"><span class="ab-badge">训练前</span><img src="${esc(bf)}" alt="训练前" loading="lazy" decoding="async"></div><div class="ab-col" data-lb="${esc(af)}" data-cap="训练后"><span class="ab-badge after">训练后</span><img src="${esc(af)}" alt="训练后" loading="lazy" decoding="async"></div></div></div>`);
      } else if (p.grid_file || p.file) {
        const gf = mediaUrl(p.grid_file || p.file);
        abBlocks.push(`<figure class="lab-fig" data-lb="${esc(gf)}" data-cap="${esc(p.prompt || p.title || "")}"><img src="${esc(gf)}" alt="对比" loading="lazy" decoding="async"><figcaption class="lab-fig-cap">${esc(p.prompt || p.title || "同种子对比")}</figcaption></figure>`);
      }
    });
    if (abBlocks.length) {
      parts.push(`<details class="lab-fold"><summary><span>初版画风前后对比</span><span class="lab-pill soft lab-mono">${abBlocks.length} 组</span></summary><div class="lab-fold-body">${abBlocks.join("")}</div></details>`);
    }

    if (gal.length) {
      const figs = gal.map((g) => {
        const src = mediaUrl(g.file);
        return `<figure class="lab-fig" data-lb="${esc(src)}" data-cap="${esc(g.title || "")}"><img src="${esc(src)}" alt="${esc(g.title || "")}" loading="lazy" decoding="async"><figcaption class="lab-fig-cap">${esc(g.title || g.file)}</figcaption></figure>`;
      }).join("");
      parts.push(`<details class="lab-fold"><summary><span>白天杂志风样张库</span><span class="lab-pill soft lab-mono">${gal.length} 张</span></summary><div class="lab-fold-body"><div class="lab-img-grid cols2">${figs}</div></div></details>`);
    }

    const v2Html = window.SBoxGpuLabW3 ? window.SBoxGpuLabW3.renderLoraV2Html(S.lab) : "";
    if (v2Html) parts.push(v2Html);
    stage.innerHTML = parts.length ? parts.join("") : '<div class="lab-card"><div class="lab-empty">视觉样张同步中。</div></div>';
  }

  function renderVideoTab() {
    stage.innerHTML = "";
    const w4Count = window.SBoxGpuLabW4 ? window.SBoxGpuLabW4.renderAnchorAndBgm(S.lab, stage) : 0;
    const w3Count = window.SBoxGpuLabW3 ? window.SBoxGpuLabW3.renderShortsAndI2vTts(S.lab, stage) : 0;
    const ov = (S.lab && (S.lab.oss_video || S.lab.open_video)) || {};
    const clips = Array.isArray(ov.videos) ? ov.videos : (Array.isArray(ov.clips) ? ov.clips : []);
    if (!clips.length && !w3Count && !w4Count) {
      stage.innerHTML = '<div class="lab-card"><div class="lab-empty">视频与配音样片同步中。</div></div>';
      return;
    }
    if (clips.length) {
      const fold = document.createElement("details");
      fold.className = "lab-fold";
      const body = clips.map((v, idx) => {
        const posterAttr = v.poster ? ` poster="${esc(mediaUrl(v.poster))}"` : "";
        return `<div class="evo-item"><div class="evo-top"><span class="evo-title">${esc(v.title || `文生视频 #${idx + 1}`)}</span>${v.duration_sec ? `<span class="lab-pill soft lab-mono">${v.duration_sec}s</span>` : ""}</div><video class="lab-video" controls playsinline preload="none"${posterAttr} src="${esc(mediaUrl(v.file))}"></video></div>`;
      }).join("");
      fold.innerHTML = `<summary><span>早期开源文生视频样片</span><span class="lab-pill soft lab-mono">${clips.length} 支</span></summary><div class="lab-fold-body">${body}</div>`;
      stage.appendChild(fold);
    }
  }

  function collectEpisodes() {
    const hl = (S.lab && (S.lab.highlights || S.lab.podcast_clips)) || {};
    const list = Array.isArray(hl.items) ? hl.items : (Array.isArray(hl.episodes) ? hl.episodes : []);
    if (list.length) return list;
    const items = (S.box && Array.isArray(S.box.items)) ? S.box.items : [];
    return items
      .filter((it) => Array.isArray(it.audio_clips) && it.audio_clips.length)
      .map((it) => ({ run_number: it.run_number, topic: it.topic, clips: it.audio_clips }))
      .sort((a, b) => a.run_number - b.run_number);
  }

  let boxFallbackTried = false;
  function renderClipsTab() {
    const eps = collectEpisodes();
    if (!eps.length) {
      if (!boxFallbackTried && !S.box) {
        boxFallbackTried = true;
        stage.innerHTML = '<div class="lab-card"><div class="lab-empty">正在加载高光金句...</div></div>';
        fetch("api/box", { credentials: "same-origin" }).then((r) => r.ok ? r.json() : null).then((b) => {
          if (b) { S.box = b; if (S.tab === "clips") renderClipsTab(); }
          else if (S.tab === "clips") stage.innerHTML = '<div class="lab-card"><div class="lab-empty">高光金句切片同步中。</div></div>';
        }).catch(() => {});
        return;
      }
      stage.innerHTML = '<div class="lab-card"><div class="lab-empty">高光金句切片同步中。</div></div>';
      return;
    }
    const total = eps.reduce((acc, e) => acc + ((e.clips && e.clips.length) || 0), 0);
    const wrap = document.createElement("div");
    wrap.className = "lab-card";
    const filterHtml = `<div class="lab-filter-row"><button type="button" class="lab-fchip ${S.clipEp === "ALL" ? "active" : ""}" data-ep="ALL">全部 ${total}</button>${eps.map((e) => `<button type="button" class="lab-fchip ${String(S.clipEp) === String(e.run_number) ? "active" : ""}" data-ep="${e.run_number}">R${String(e.run_number).padStart(2, "0")}</button>`).join("")}</div>`;
    wrap.innerHTML = `<div class="lab-card-head"><span class="lab-card-h">高光金句墙（${eps.length} 期）</span><span class="lab-pill lab-mono">${total} 段</span></div>${filterHtml}<div class="clip-list" id="wall-clips"></div>`;
    const list = wrap.querySelector("#wall-clips");
    const allRows = [];
    eps.forEach((ep) => {
      if (S.clipEp !== "ALL" && String(ep.run_number) !== String(S.clipEp)) return;
      (ep.clips || []).forEach((c) => allRows.push({ c, ep }));
    });
    allRows.slice(0, 18).forEach(({ c, ep }) => list.appendChild(window.SBoxGpuLab.buildClipRow(c, { runNumber: ep.run_number, topic: ep.topic })));
    if (allRows.length > 18) {
      const more = document.createElement("button");
      more.type = "button";
      more.className = "lab-fchip";
      more.style.width = "100%";
      more.textContent = `展开其余 ${allRows.length - 18} 段金句`;
      more.addEventListener("click", () => {
        more.remove();
        allRows.slice(18).forEach(({ c, ep }) => list.appendChild(window.SBoxGpuLab.buildClipRow(c, { runNumber: ep.run_number, topic: ep.topic })));
      });
      wrap.appendChild(more);
    }
    wrap.querySelectorAll("[data-ep]").forEach((btn) => btn.addEventListener("click", () => {
      window.SBoxGpuLab.stopAll();
      S.clipEp = btn.dataset.ep;
      renderClipsTab();
    }));
    stage.innerHTML = "";
    stage.appendChild(wrap);
  }

  function renderEvoTab() {
    const w4Html = window.SBoxGpuLabW4 ? window.SBoxGpuLabW4.renderMultimodalAndExternalHtml(S.lab) : "";
    const w3Html = window.SBoxGpuLabW3
      ? window.SBoxGpuLabW3.renderWeeklyEvoHtml(S.lab)
      : '<div class="lab-card"><div class="lab-empty">每周全库体检同步中。</div></div>';
    stage.innerHTML = w4Html + w3Html;
    if (window.SBoxGpuLabW4) window.SBoxGpuLabW4.hydrateExternalClips(S.lab, stage);
  }

  function renderTab() {
    if (window.SBoxGpuLab) window.SBoxGpuLab.stopAll();
    document.querySelectorAll(".lab-tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === S.tab));
    if (S.tab === "llm") renderLlmTab();
    else if (S.tab === "lora") renderLoraTab();
    else if (S.tab === "video") renderVideoTab();
    else if (S.tab === "evo") renderEvoTab();
    else renderClipsTab();
  }

  stage.addEventListener("click", (ev) => {
    const playBtn = ev.target.closest("[data-play-short]");
    if (playBtn) {
      if (window.SBoxGpuLab) window.SBoxGpuLab.stopAll();
      stage.querySelectorAll("video").forEach((v) => { if (!v.paused) { try { v.pause(); } catch (_) {} } });
      const vid = document.createElement("video");
      vid.className = "short-video"; vid.controls = true; vid.playsInline = true; vid.autoplay = true;
      if (playBtn.dataset.poster) vid.poster = playBtn.dataset.poster;
      vid.src = playBtn.dataset.playShort;
      playBtn.replaceWith(vid);
      vid.play().catch(() => {});
      return;
    }
    const el = ev.target.closest("[data-lb]");
    if (el) openLightbox(el.dataset.lb, el.dataset.cap || "");
  });
  stage.addEventListener("play", (ev) => {
    if (ev.target && ev.target.tagName === "VIDEO") {
      if (window.SBoxGpuLab) window.SBoxGpuLab.stopAll();
      stage.querySelectorAll("video").forEach((v) => { if (v !== ev.target && !v.paused) { try { v.pause(); } catch (_) {} } });
    }
  }, true);
  document.querySelectorAll(".lab-tab").forEach((b) => b.addEventListener("click", () => { S.tab = b.dataset.tab; renderTab(); }));

  function labSig(d) {
    if (!d) return "";
    const c = d.compute || d.ledger || {};
    const st = d.starmap || {};
    return `${d.updated_at || ""}|${c.current_cu || ""}|${c.used_cu || ""}|${st.total_notes || st.note_count || 0}`;
  }

  async function loadAll(forceRefresh) {
    let cachedSig = "";
    if (!forceRefresh && !S.lab) {
      const cached = await idbSub("get", "sub:gpu-lab");
      if (cached) {
        S.lab = cached;
        cachedSig = labSig(cached);
        renderCuPanel();
        renderTab();
      }
    }
    try {
      const bootP = !forceRefresh ? (window.__labBoot || null) : null;
      window.__labBoot = null;
      const rLab = (bootP ? await bootP : null) || await fetch("api/gpu-lab", { credentials: "same-origin" });
      if (rLab.status === 401) { location.reload(); return; }
      const fresh = await rLab.json();
      idbSub("set", "sub:gpu-lab", fresh);
      const nextSig = labSig(fresh);
      S.lab = fresh;
      if (forceRefresh || nextSig !== cachedSig) {
        renderCuPanel();
        renderTab();
      }
    } catch (_) {
      if (!S.lab) stage.innerHTML = '<div class="lab-card"><div class="lab-empty">加载失败，请点右上角刷新重试。</div></div>';
    }
  }
  document.getElementById("lab-refresh").addEventListener("click", () => loadAll(true));
  loadAll(false);
})();
