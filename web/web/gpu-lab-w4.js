/* Wave 4 GPU Compute Lab renderers (440x956 mobile-first, clean plain Chinese, collapsible details). */
(function () {
  const esc = (v) => String(v || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const cleanMd = (v) => String(v || "").replace(/\*\*([^*]+)\*\*/g, "$1").replace(/`([^`]+)`/g, "$1").trim();
  const mediaUrl = (f) => {
    const clean = String(f || "").trim().replace(/^\/+/, "").replace(/^media\//, "");
    return clean ? "media/" + clean.split("/").filter(Boolean).map(encodeURIComponent).join("/") : "";
  };

  function renderQloraV2Html(lab) {
    const q2 = (lab && lab.qlora_v2) || {};
    if (!q2.ready) return "";
    const m = q2.meta || {};
    const tw = q2.three_way_summary || {};
    const v2s = tw.qlora_v2 || {}, v1s = tw.qlora_v1 || {}, bs = tw.base || {};
    const pills = [
      m.sft_samples && `<span class="lab-pill lab-mono">SFT ${m.sft_samples}</span>`,
      m.dpo_pairs && `<span class="lab-pill lab-mono">DPO ${m.dpo_pairs}</span>`,
      m.weight_mb && `<span class="lab-pill soft lab-mono">${m.weight_mb}MB</span>`,
    ].filter(Boolean).join("");
    const tblHtml = (v2s.zero_halluc_pct != null) ? `<div class="lab-tbl-wrap"><table class="lab-tbl">
      <thead><tr><th>版本</th><th>零瞎编</th><th>忠实度</th><th>拒答</th><th>字数</th></tr></thead>
      <tbody>
        <tr><td><strong>QLoRA v2</strong></td><td class="lab-mono"><strong>${v2s.zero_halluc_pct}%</strong></td><td class="lab-mono"><strong>${v2s.qa_faithful_pct}%</strong></td><td class="lab-mono">${v2s.trap_refusal_pct}%</td><td class="lab-mono">${v2s.avg_chars}</td></tr>
        <tr><td>QLoRA v1</td><td class="lab-mono">${v1s.zero_halluc_pct}%</td><td class="lab-mono">${v1s.qa_faithful_pct}%</td><td class="lab-mono">${v1s.trap_refusal_pct}%</td><td class="lab-mono">${v1s.avg_chars}</td></tr>
        <tr><td>14B 原版</td><td class="lab-mono">${bs.zero_halluc_pct}%</td><td class="lab-mono">${bs.qa_faithful_pct}%</td><td class="lab-mono">${bs.trap_refusal_pct}%</td><td class="lab-mono">${bs.avg_chars}</td></tr>
      </tbody>
    </table></div>` : "";
    const chartHtml = (q2.chart && q2.chart.file)
      ? `<figure class="lab-fig" data-lb="${esc(mediaUrl(q2.chart.file))}" data-cap="${esc(q2.chart.caption || q2.chart.title || "QLoRA v2 盲测对比")}"><img src="${esc(mediaUrl(q2.chart.file))}" alt="${esc(q2.chart.title || "QLoRA v2")}" loading="lazy" decoding="async" onerror="this.closest('.lab-fig').style.display='none'"><figcaption class="lab-fig-cap">${esc(q2.chart.title || "QLoRA v2 盲测图卡")}</figcaption></figure>`
      : "";
    const abRows = (Array.isArray(q2.comparisons) ? q2.comparisons : []).slice(0, 6).map((c, idx) => `
      <details class="qa-item" ${idx === 0 ? "open" : ""}>
        <summary class="qa-sum-col">
          <span class="qa-q-title">${String(idx + 1).padStart(2, "0")}. ${esc(c.task || "盲测对比")}</span>
          ${c.winner ? `<span class="lab-pill wrap">${esc(c.winner)}</span>` : ""}
        </summary>
        <div class="qa-body">
          ${c.evidence ? `<div class="lab-sub"><strong>给定证据：</strong>${esc(cleanMd(c.evidence))}</div>` : ""}
          ${c.prompt ? `<div class="lab-sub"><strong>测试题：</strong>${esc(cleanMd(c.prompt))}</div>` : ""}
          ${c.v2_answer ? `<div class="qa-box rag"><div class="qa-lbl">QLoRA v2（防胡编版）</div><div>${esc(cleanMd(c.v2_answer))}</div></div>` : ""}
          ${c.v1_answer ? `<div class="qa-box"><div class="qa-lbl bare">QLoRA v1 对照</div><div>${esc(cleanMd(c.v1_answer))}</div></div>` : ""}
          ${c.base_answer ? `<div class="qa-box"><div class="qa-lbl bare">原版 14B 对照</div><div>${esc(cleanMd(c.base_answer))}</div></div>` : ""}
        </div>
      </details>
    `).join("");
    return `<div class="lab-card">
      <div class="lab-card-head"><span class="lab-card-h">防胡编分身 QLoRA v2</span><span class="lab-pill lab-mono">${m.eval_count || 20} 题盲测</span></div>
      ${pills ? `<div class="hw-strip">${pills}</div>` : ""}
      ${q2.summary ? `<div class="lab-sub">${esc(cleanMd(q2.summary))}</div>` : ""}
      ${tblHtml}
      ${chartHtml}
      ${abRows}
    </div>`;
  }

  function renderLoraV2UpgradeHtml(lab) {
    const l2 = (lab && lab.lora_v2) || {};
    if (!l2.ready) return "";
    const m = l2.meta || {};
    const pills = [
      m.steps && `<span class="lab-pill soft lab-mono">${m.steps} 步</span>`,
      m.dataset_count && `<span class="lab-pill soft lab-mono">${m.dataset_count} 精选图</span>`,
      m.v2_vlm_score != null && `<span class="lab-pill lab-mono">画质 ${Number(m.v2_vlm_score).toFixed(2)}</span>`,
      m.v1_vlm_score != null && `<span class="lab-pill soft lab-mono">旧版 ${Number(m.v1_vlm_score).toFixed(2)}</span>`,
    ].filter(Boolean).join("");
    const ab = (l2.ab_compare && l2.ab_compare.file)
      ? `<figure class="lab-fig" data-lb="${esc(mediaUrl(l2.ab_compare.file))}" data-cap="${esc(l2.ab_compare.caption || l2.ab_compare.title || "")}"><img src="${esc(mediaUrl(l2.ab_compare.file))}" alt="LoRA v2 对比" loading="lazy" decoding="async" onerror="this.closest('.lab-fig').style.display='none'"><figcaption class="lab-fig-cap">${esc(l2.ab_compare.title || "LoRA v2 同种子对比")}</figcaption></figure>`
      : "";
    return `<div class="lab-card">
      <div class="lab-card-head"><span class="lab-card-h">白天杂志风画质升级 v2</span><span class="lab-pill lab-mono">最新</span></div>
      ${pills ? `<div class="hw-strip">${pills}</div>` : ""}
      ${l2.summary ? `<div class="lab-sub">${esc(cleanMd(l2.summary))}</div>` : ""}
      ${ab}
    </div>`;
  }

  function renderAnchorAndBgm(lab, container) {
    const anc = (lab && lab.anchor_videos) || {};
    const vids = Array.isArray(anc.videos) ? anc.videos : [];
    const bgm = (lab && lab.bgm_master) || {};
    const tracks = Array.isArray(bgm.tracks) ? bgm.tracks : [];
    let count = 0;

    if (vids.length) {
      count += vids.length;
      const card = document.createElement("div");
      card.className = "lab-card";
      const html = vids.map((v, idx) => {
        const pUrl = v.poster ? mediaUrl(v.poster) : "";
        const vUrl = mediaUrl(v.file);
        const box = pUrl
          ? `<button type="button" class="short-stage" data-play-short="${esc(vUrl)}" data-poster="${esc(pUrl)}" aria-label="播放 ${esc(v.title)}"><img class="short-poster" src="${esc(pUrl)}" alt="${esc(v.title)}" loading="lazy" decoding="async"><span class="short-play-ico" aria-hidden="true"><svg viewBox="0 0 24 24"><polygon points="8 5 19 12 8 19 8 5"/></svg></span></button>`
          : `<video class="short-video" controls playsinline preload="none" src="${esc(vUrl)}"></video>`;
        return `<div class="short-card">${box}<div class="short-meta"><div class="short-head"><span class="lab-pill lab-mono">主播 #${idx + 1}</span>${v.duration_sec ? `<span class="lab-pill soft lab-mono">${Math.round(v.duration_sec)}s</span>` : ""}</div><div class="short-title">${esc(v.title || "声线主播视频")}</div>${v.script ? `<div class="short-quote">${esc(v.script)}</div>` : ""}</div></div>`;
      }).join("");
      card.innerHTML = `<div class="lab-card-head"><span class="lab-card-h">声线主播成片</span><span class="lab-pill lab-mono">${vids.length} 支</span></div><div class="shorts-grid">${html}</div>`;
      container.appendChild(card);
    }

    const mastered = Array.isArray(bgm.mastered_demos) ? bgm.mastered_demos : [];
    if (tracks.length || mastered.length) {
      count += tracks.length + mastered.length;
      const fold = document.createElement("details");
      fold.className = "lab-fold";
      fold.innerHTML = `<summary><span>原创配乐与播客混音</span><span class="lab-pill soft lab-mono">${tracks.length} 曲 · ${mastered.length} 混音</span></summary><div class="lab-fold-body"><div class="clip-list" data-bgm-list></div></div>`;
      const list = fold.querySelector("[data-bgm-list]");
      mastered.forEach((m) => {
        const meta = [m.bgm_title ? `配乐 ${m.bgm_title}` : "", m.lufs != null ? `${Number(m.lufs).toFixed(1)} LUFS` : ""].filter(Boolean).join(" · ");
        list.appendChild(window.SBoxGpuLab.buildClipRow({ file: m.file, title: m.title || "降噪混音样片", duration_sec: m.duration_sec || 30, quote: meta }));
      });
      tracks.forEach((t) => {
        const meta = [t.mood, t.lufs != null ? `${Number(t.lufs).toFixed(1)} LUFS` : ""].filter(Boolean).join(" · ");
        list.appendChild(window.SBoxGpuLab.buildClipRow({ file: t.file, title: t.title || "原创配乐", duration_sec: t.duration_sec || 28, quote: meta }));
      });
      container.appendChild(fold);
    }
    return count;
  }

  function renderMultimodalAndExternalHtml(lab) {
    const mm = (lab && lab.multimodal_vault) || {};
    const ext = (lab && lab.external_ingest) || {};
    const parts = [];

    if (mm.ready || Number(mm.total_docs || 0) > 0) {
      const mc = mm.media_counts || {};
      const chips = [
        ["笔记", mc.note], ["图片", mc.image], ["PDF", mc.pdf], ["幻灯片", mc.pptx], ["视频", mc.video],
      ].filter(([, v]) => Number(v || 0) > 0)
        .map(([k, v]) => `<span class="hw-chip lab-mono">${k} ${v}</span>`).join("");
      const mtLbl = { note: "笔记", image: "图片", pdf: "文档", pptx: "幻灯片", video: "视频" };
      const lkRows = (Array.isArray(mm.cross_media_links) ? mm.cross_media_links : []).slice(0, 5).map((lk, i) => `
        <div class="evo-item">
          <div class="evo-top"><span class="evo-title">${i + 1}. ${esc(lk.media_title)} × 《${esc(lk.note_title)}》</span><span class="lab-pill lab-mono">${(Number(lk.similarity || 0) * 100).toFixed(1)}%</span></div>
          <div class="lab-sub">${esc(mtLbl[lk.media_type] || "资料")} · 跨介质关联</div>
        </div>
      `).join("");
      parts.push(`<div class="lab-card">
        <div class="lab-card-head"><span class="lab-card-h">跨介质全库索引</span><a class="lab-pill-btn" href="ask.html">去提问 (${Number(mm.total_docs || 0)})</a></div>
        ${chips ? `<div class="hw-strip">${chips}</div>` : ""}
        ${lkRows ? `<div class="evo-list">${lkRows}</div>` : ""}
      </div>`);
    }

    const extItems = Array.isArray(ext.items) ? ext.items : [];
    if (extItems.length) {
      const kindCn = { arxiv_paper: "论文拆解", long_audio: "长播客" };
      const rows = extItems.map((it) => `
        <div class="evo-item">
          <div class="evo-top"><span class="evo-title">${esc(it.cn_title || it.title)}</span><span class="lab-pill soft">${esc(kindCn[it.kind] || "外部资料")}</span></div>
          ${it.summary ? `<div class="lab-sub">${esc(cleanMd(it.summary))}</div>` : ""}
        </div>
      `).join("");
      parts.push(`<div class="lab-card">
        <div class="lab-card-head"><span class="lab-card-h">外部长文与播客拆解</span><span class="lab-pill lab-mono">${extItems.length} 份</span></div>
        <div class="evo-list">${rows}</div>
        <div class="clip-list" data-ext-clips></div>
      </div>`);
    }
    return parts.join("");
  }

  function hydrateExternalClips(lab, stage) {
    const ext = (lab && lab.external_ingest) || {};
    const clips = Array.isArray(ext.clips) ? ext.clips : [];
    const host = stage.querySelector("[data-ext-clips]");
    if (!host || !clips.length || !window.SBoxGpuLab) return;
    clips.forEach((c) => host.appendChild(window.SBoxGpuLab.buildClipRow(c)));
  }

  window.SBoxGpuLabW4 = {
    renderQloraV2Html,
    renderLoraV2UpgradeHtml,
    renderAnchorAndBgm,
    renderMultimodalAndExternalHtml,
    hydrateExternalClips,
  };
})();
