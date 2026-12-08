/* Wave 3 GPU Compute Lab renderers (440x956 mobile-first, folded secondary archives for crisp scannability). */
(function () {
  const esc = (v) => String(v || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const cleanMd = (v) => String(v || "").replace(/\*\*([^*]+)\*\*/g, "$1").replace(/`([^`]+)`/g, "$1").trim();
  const mediaUrl = (f) => {
    const clean = String(f || "").trim().replace(/^\/+/, "").replace(/^media\//, "");
    return clean ? "media/" + clean.split("/").filter(Boolean).map(encodeURIComponent).join("/") : "";
  };

  function resolvePublishedImg(rawFile, label, lab) {
    const raw = String(rawFile || "");
    if (!raw) return "";
    if (raw.startsWith("gpu-lab-")) return raw;
    const ls = (lab && (lab.lora_visuals || lab.lora_studio)) || {};
    const gal = Array.isArray(ls.gallery) ? ls.gallery : [];
    const abFile = ls.ab_compare && ls.ab_compare.file ? ls.ab_compare.file : "";
    const byTitle = label && gal.find((g) => g.title && g.title === label && g.file);
    if (byTitle) return byTitle.file;
    const m = raw.match(/visual-(\d+)/);
    if (m) {
      const hit = gal.find((g) => String(g.file || "").includes(`visual-${m[1]}`));
      if (hit) return hit.file;
    }
    if (raw.includes("lora-ab") && abFile) return abFile;
    return "";
  }

  function renderQloraVlmHtml(lab) {
    const qv = (lab && lab.qlora_vlm) || {};
    const qm = qv.qlora_meta || {};
    const qab = Array.isArray(qv.qlora_ab) ? qv.qlora_ab : [];
    const scores = Array.isArray(qv.vlm_judge_scores) ? qv.vlm_judge_scores : [];
    const parts = [];

    if (qv.qlora_summary || Object.keys(qm).length || qv.qlora_chart || qab.length) {
      const abHtml = qab.map((row, idx) => `
        <details class="qa-item">
          <summary class="qa-sum-col">
            <span class="qa-q-title">${String(idx + 1).padStart(2, "0")}. ${esc(row.task || row.prompt || "分身对比")}</span>
            ${row.verdict ? `<span class="lab-pill wrap">${esc(row.verdict)}</span>` : ""}
          </summary>
          <div class="qa-body">
            ${row.prompt ? `<div class="lab-sub"><strong>提问：</strong>${esc(cleanMd(row.prompt))}</div>` : ""}
            <div class="qa-box rag"><div class="qa-lbl">QLoRA v1 分身</div><div>${esc(cleanMd(row.qlora_answer || ""))}</div></div>
            ${row.base_answer ? `<div class="qa-box"><div class="qa-lbl bare">原版 14B 对照</div><div>${esc(cleanMd(row.base_answer))}</div></div>` : ""}
          </div>
        </details>
      `).join("");
      parts.push(`<details class="lab-fold">
        <summary><span>初版 QLoRA v1 留档</span><span class="lab-pill soft lab-mono">${qab.length} 组对照</span></summary>
        <div class="lab-fold-body">
          ${qv.qlora_summary ? `<div class="lab-sub">${esc(cleanMd(qv.qlora_summary))}</div>` : ""}
          ${abHtml}
        </div>
      </details>`);
    }

    if (scores.length) {
      const scoreCards = scores.slice(0, 8).map((s, idx) => {
        const pub = resolvePublishedImg(s.file, s.title, lab);
        const src = pub ? mediaUrl(pub) : "";
        const metrics = [
          s.composition != null && `构图 ${Number(s.composition).toFixed(1)}`,
          s.daylight_feel != null && `亮色 ${Number(s.daylight_feel).toFixed(1)}`,
          s.clarity != null && `清晰 ${Number(s.clarity).toFixed(1)}`,
        ].filter(Boolean).join(" · ");
        return `<div class="vlm-row">
          ${src ? `<img class="vlm-thumb" src="${esc(src)}" alt="${esc(s.title || "")}" loading="lazy" decoding="async" data-lb="${esc(src)}" data-cap="${esc(s.title || "")}">` : ""}
          <div class="vlm-info">
            <div class="vlm-top"><span class="vlm-name">#${idx + 1} ${esc(s.title || s.file || "视觉样张")}</span><span class="lab-pill lab-mono">${s.overall_score != null ? Number(s.overall_score).toFixed(1) : "-"}</span></div>
            ${metrics ? `<div class="vlm-sub lab-mono">${esc(metrics)}</div>` : ""}
            ${s.comment ? `<div class="lab-sub">${esc(s.comment)}</div>` : ""}
          </div>
        </div>`;
      }).join("");
      parts.push(`<details class="lab-fold">
        <summary><span>视觉美学自动打分榜</span><span class="lab-pill soft lab-mono">${scores.length} 图</span></summary>
        <div class="lab-fold-body"><div class="vlm-list">${scoreCards}</div></div>
      </details>`);
    }
    return { html: parts.join(""), hasData: Boolean(qm.ready || qab.length || scores.length) };
  }

  function renderShortsAndI2vTts(lab, container) {
    const shorts = (lab && lab.shorts) || {};
    const shortItems = Array.isArray(shorts.items) ? shorts.items : [];
    const it = (lab && lab.i2v_tts) || {};
    const i2vList = Array.isArray(it.i2v_videos) ? it.i2v_videos : [];
    const ttsList = Array.isArray(it.tts_samples) ? it.tts_samples : [];
    let count = 0;

    if (shortItems.length) {
      count += shortItems.length;
      const card = document.createElement("div");
      card.className = "lab-card";
      const renderGrid = (items) => items.map((s) => {
        const posterUrl = s.poster ? mediaUrl(s.poster) : "";
        const videoUrl = mediaUrl(s.file);
        const runTag = s.run_number ? `第 ${s.run_number} 期` : "高光";
        const dur = s.duration_sec ? `${Math.round(Number(s.duration_sec))}s` : "";
        const stageHtml = posterUrl
          ? `<button type="button" class="short-stage" data-play-short="${esc(videoUrl)}" data-poster="${esc(posterUrl)}" aria-label="播放 ${esc(s.title || "高光短片")}"><img class="short-poster" src="${esc(posterUrl)}" alt="${esc(s.title || "竖屏短片")}" loading="lazy" decoding="async"><span class="short-play-ico" aria-hidden="true"><svg viewBox="0 0 24 24"><polygon points="8 5 19 12 8 19 8 5"/></svg></span></button>`
          : `<video class="short-video" controls playsinline preload="none" src="${esc(videoUrl)}"></video>`;
        return `<div class="short-card">${stageHtml}<div class="short-meta"><div class="short-head"><span class="lab-pill lab-mono">${esc(runTag)}</span>${dur ? `<span class="lab-pill soft lab-mono">${esc(dur)}</span>` : ""}</div><div class="short-title">${esc(s.title || "竖屏高光")}</div></div></div>`;
      }).join("");
      const initItems = shortItems.slice(0, 6);
      card.innerHTML = `<div class="lab-card-head"><span class="lab-card-h">竖屏金句短片</span><span class="lab-pill lab-mono">${shortItems.length} 支</span></div><div class="shorts-grid" data-shorts-grid>${renderGrid(initItems)}</div>`;
      if (shortItems.length > 6) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "lab-fchip";
        btn.style.width = "100%";
        btn.textContent = `展开全部 ${shortItems.length} 支短片`;
        btn.addEventListener("click", () => {
          btn.remove();
          card.querySelector("[data-shorts-grid]").innerHTML = renderGrid(shortItems);
        });
        card.appendChild(btn);
      }
      container.appendChild(card);
    }

    if (i2vList.length) {
      count += i2vList.length;
      const fold = document.createElement("details");
      fold.className = "lab-fold";
      const bodyHtml = i2vList.map((v, idx) => {
        const posterAttr = v.poster ? ` poster="${esc(mediaUrl(v.poster))}"` : "";
        return `<div class="evo-item"><div class="evo-top"><span class="evo-title">${esc(v.title || `图生视频 #${idx + 1}`)}</span>${v.duration_sec ? `<span class="lab-pill soft lab-mono">${v.duration_sec}s</span>` : ""}</div><video class="lab-video" controls playsinline preload="none"${posterAttr} src="${esc(mediaUrl(v.file))}"></video></div>`;
      }).join("");
      fold.innerHTML = `<summary><span>图生视频实验样片</span><span class="lab-pill soft lab-mono">${i2vList.length} 支</span></summary><div class="lab-fold-body">${bodyHtml}</div>`;
      container.appendChild(fold);
    }

    if (ttsList.length) {
      count += ttsList.length;
      const fold = document.createElement("details");
      fold.className = "lab-fold";
      fold.innerHTML = `<summary><span>声音克隆配音样片</span><span class="lab-pill soft lab-mono">${ttsList.length} 段</span></summary><div class="lab-fold-body"><div class="clip-list" data-tts-list></div></div>`;
      const list = fold.querySelector("[data-tts-list]");
      ttsList.forEach((s) => {
        list.appendChild(window.SBoxGpuLab.buildClipRow({ file: s.file, title: s.title || "配音样片", duration_sec: s.duration_sec || 15, quote: s.text || "" }));
      });
      container.appendChild(fold);
    }
    return count;
  }

  function renderLoraV2Html(lab) {
    const evo = (lab && lab.weekly_evolution) || {};
    const cands = Array.isArray(evo.lora_v2_candidates) ? evo.lora_v2_candidates : [];
    if (!cands.length) return "";
    const rows = cands.map((c, idx) => {
      const pubFile = resolvePublishedImg(c.file, c.label, lab);
      const src = pubFile ? mediaUrl(pubFile) : "";
      return `<div class="vlm-row">
        ${src ? `<img class="vlm-thumb" src="${esc(src)}" alt="${esc(c.label || "")}" loading="lazy" decoding="async" data-lb="${esc(src)}" data-cap="${esc(c.label || c.reason || "")}">` : ""}
        <div class="vlm-info">
          <div class="vlm-top"><span class="vlm-name">#${idx + 1} ${esc(c.label || c.file || "候选样本")}</span><span class="lab-pill soft">高分</span></div>
          ${c.reason ? `<div class="lab-sub">${esc(c.reason)}</div>` : ""}
        </div>
      </div>`;
    }).join("");
    return `<details class="lab-fold"><summary><span>精选参考底图候选</span><span class="lab-pill soft lab-mono">${cands.length} 张</span></summary><div class="lab-fold-body"><div class="vlm-list">${rows}</div></div></details>`;
  }

  function renderWeeklyEvoHtml(lab) {
    const evo = (lab && lab.weekly_evolution) || {};
    const cu = evo.cu_summary || {};
    const cross = Array.isArray(evo.top_crossovers) ? evo.top_crossovers : [];
    const dups = Array.isArray(evo.near_duplicates) ? evo.near_duplicates : [];
    const isl = Array.isArray(evo.island_wakeups) ? evo.island_wakeups : [];
    const topics = Array.isArray(evo.weighted_topics) ? evo.weighted_topics : [];
    const parts = [];

    if (Object.keys(cu).length || evo.total_notes) {
      const a100h = cu.est_a100_hours_left != null ? Number(cu.est_a100_hours_left).toFixed(0) + "h" : "--";
      const l4h = cu.est_l4_hours_left != null ? Number(cu.est_l4_hours_left).toFixed(0) + "h" : "--";
      const riskFull = String(cu.waste_risk || "").trim();
      const riskShort = riskFull ? (riskFull.split(/[（(，,。]/)[0].slice(0, 6) || "充足") : "充足";
      parts.push(`<div class="lab-card">
        <div class="lab-card-head"><span class="lab-card-h">每周库体体检</span>${evo.generated_at ? `<span class="lab-pill soft lab-mono">${esc(String(evo.generated_at).slice(0, 10))}</span>` : ""}</div>
        <div class="cu-grid">
          <div class="cu-box"><div class="cu-k">A100 续航</div><div class="cu-v acc lab-mono">${esc(a100h)}</div></div>
          <div class="cu-box"><div class="cu-k">L4 续航</div><div class="cu-v lab-mono">${esc(l4h)}</div></div>
          <div class="cu-box"><div class="cu-k">额度状态</div><div class="cu-v sm">${esc(riskShort)}</div></div>
        </div>
        <div class="lab-sub">已覆盖 ${Number(evo.total_notes || 0)} 份干净资料 · ${Number(evo.clusters || 0)} 个主题簇</div>
      </div>`);
    }

    if (cross.length) {
      const rows = cross.map((c, i) => `<div class="evo-item"><div class="evo-top"><span class="evo-title">${i + 1}. 《${esc(c.box_title)}》 × 《${esc(c.legacy_title)}》</span><span class="lab-pill lab-mono">${c.similarity != null ? Math.round(Number(c.similarity) * 100) + "%" : ""}</span></div>${c.why ? `<div class="lab-sub">${esc(c.why)}</div>` : ""}</div>`).join("");
      parts.push(`<details class="lab-fold" open><summary><span>本周跨界高分碰撞</span><span class="lab-pill lab-mono">${cross.length} 对</span></summary><div class="lab-fold-body"><div class="evo-list">${rows}</div></div></details>`);
    }

    if (isl.length) {
      const rows = isl.map((x, i) => `<div class="evo-item"><div class="evo-top"><span class="evo-title">${i + 1}. 《${esc(x.title)}》</span><span class="lab-pill soft">压箱底</span></div>${x.suggestion ? `<div class="lab-sub">${esc(x.suggestion)}</div>` : ""}</div>`).join("");
      parts.push(`<details class="lab-fold"><summary><span>压箱底老笔记唤醒</span><span class="lab-pill soft lab-mono">${isl.length} 篇</span></summary><div class="lab-fold-body"><div class="evo-list">${rows}</div></div></details>`);
    }

    if (dups.length) {
      const rows = dups.map((d, i) => `<div class="evo-item"><div class="evo-top"><span class="evo-title">${i + 1}. 《${esc(d.note_a)}》 / 《${esc(d.note_b)}》</span><span class="lab-pill warn lab-mono">${d.similarity != null ? Math.round(Number(d.similarity) * 100) + "%" : ""}</span></div>${d.advice ? `<div class="lab-sub">${esc(d.advice)}</div>` : ""}</div>`).join("");
      parts.push(`<details class="lab-fold"><summary><span>近重复合并建议</span><span class="lab-pill warn lab-mono">${dups.length} 组</span></summary><div class="lab-fold-body"><div class="evo-list">${rows}</div></div></details>`);
    }

    if (topics.length) {
      const rows = topics.map((t) => `<div class="evo-item"><div class="evo-top"><span class="evo-title">${esc(t.topic)}</span>${t.weight != null ? `<span class="lab-pill lab-mono">权重 ${esc(t.weight)}</span>` : ""}</div><div class="lab-sub">${esc(t.reason || "")}</div></div>`).join("");
      parts.push(`<details class="lab-fold"><summary><span>下周候选选题队列</span><span class="lab-pill soft lab-mono">${topics.length} 题</span></summary><div class="lab-fold-body"><div class="evo-list">${rows}</div></div></details>`);
    }

    return parts.length ? parts.join("") : '<div class="lab-card"><div class="lab-empty">每周全库体检报告同步中。</div></div>';
  }

  window.SBoxGpuLabW3 = { renderQloraVlmHtml, renderShortsAndI2vTts, renderLoraV2Html, renderWeeklyEvoHtml };
})();
