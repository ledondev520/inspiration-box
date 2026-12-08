/* Ask My Vault mobile Q&A controller (authenticated via /box/ owner cookie). */
(function () {
  const urlParams = new URLSearchParams(location.search);
  const initRun = Math.max(0, Math.min(999, parseInt(urlParams.get("run") || "0", 10) || 0));
  const S = {
    isGuest: false,
    scope: "all", mediaType: "all", runNumber: initRun, synthesize: false, llmEnabled: false,
    busy: false, lastCopy: "", lastQuestion: "", lastAnswer: "", history: [], meta: null, ctrl: null,
  };
  const pill = document.getElementById("ask-meta-pill");
  const form = document.getElementById("ask-form");
  const input = document.getElementById("ask-input");
  const sendBtn = document.getElementById("ask-send");
  const synthBtn = document.getElementById("ask-synth-toggle");
  const synthLbl = document.getElementById("ask-synth-lbl");
  const presetsEl = document.getElementById("ask-presets");
  const resultEl = document.getElementById("ask-result");
  const toastEl = document.getElementById("ask-toast");
  const COPY_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>';
  const SPARK_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/><path d="M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z"/></svg>';
  const RESET_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><polyline points="1 4 1 10 7 10"/><path d="M3.51 15a9 9 0 1 0 2.13-9.36L1 10"/></svg>';
  const JUMP_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 17 17 7"/><path d="M8 7h9v9"/></svg>';
  const EXPAND_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><polyline points="6 9 12 15 18 9"/></svg>';
  const MEDIA_LABELS = { note: "笔记", image: "图片", pdf: "文档", pptx: "PPT", video: "视频" };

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
  let toastTimer = null;
  function showToast(msg) {
    toastEl.textContent = msg;
    toastEl.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove("show"), 2200);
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

  function syncSynthUi() {
    if (!synthBtn) return;
    const on = S.synthesize && S.llmEnabled;
    synthBtn.classList.toggle("active", on);
    synthBtn.classList.toggle("unavail", !S.llmEnabled);
    synthBtn.setAttribute("aria-pressed", on ? "true" : "false");
    if (synthLbl) {
      synthLbl.textContent = on ? "帮你总结" : "直接翻原文";
    }
  }

  function formatAnswerHtml(text) {
    let html = esc(text || "");
    html = html.replace(/\[#(\d{1,2})\]/g, (_, n) => `<button type="button" class="cite-jump" data-cite="${n}">[#${n}]</button>`);
    html = html.replace(/《([^《》]{1,80})》/g, "<strong>《$1》</strong>");
    return html;
  }

  function jumpToCite(rank) {
    const card = document.getElementById(`cite-card-${rank}`);
    if (!card) return;
    card.open = true;
    card.scrollIntoView({ behavior: "smooth", block: "center" });
    card.classList.remove("flash");
    void card.offsetWidth;
    card.classList.add("flash");
    setTimeout(() => card.classList.remove("flash"), 1600);
  }

  function buildCiteHtml(cites) {
    S.citeMap = new Map();
    return cites.map((c, i) => {
      S.citeMap.set(String(c.rank), { snippet: c.snippet || "", full: c.full_text || "" });
      const tags = (Array.isArray(c.tags) ? c.tags : []).map((t) => `<span class="cite-tag">${esc(t)}</span>`).join("");
      const mType = c.media_type || c.type || "note";
      const mLbl = MEDIA_LABELS[mType] || "笔记";
      const grpLbl = c.group === "box" ? "灵感盒" : (c.group === "external" ? "外部资料" : "");
      const metaLine = [mLbl, grpLbl].filter(Boolean).join(" · ");
      const thumb = c.image_file ? `<img class="cite-thumb" loading="lazy" decoding="async" src="${mediaUrl(c.image_file)}" alt="${esc(c.title)}">` : "";
      const rn = Number(c.run_number || 0);
      const epLink = rn > 0
        ? `<a class="cite-ep-link ask-mono" href="./#r${rn}" data-ep-link="1" title="直达第 ${rn} 期" aria-label="直达第 ${rn} 期">第 ${rn} 期${JUMP_SVG}</a>`
        : "";
      const hasFull = Boolean(c.full_text && c.full_text.length > (c.snippet || "").length + 20);
      const expandBtn = hasFull
        ? `<button type="button" class="cite-expand-btn" data-expand-cite="${c.rank}" aria-expanded="false">${EXPAND_SVG}<span>展开全文 (${c.full_text.length}字)</span></button>`
        : "";
      return `<details class="cite-card" id="cite-card-${c.rank}" ${i < 2 ? "open" : ""}>
        <summary>
          <div class="cite-title-wrap">
            <span class="cite-title"><span class="cite-badge ask-mono">[#${c.rank}]</span> 《${esc(c.title)}》</span>
            <span class="cite-meta">${esc(metaLine)}</span>
          </div>
          <div class="cite-right">
            ${epLink}
            <span class="ask-pill ask-mono">${c.relevance_pct || 0}%</span>
          </div>
        </summary>
        <div class="cite-body">
          ${thumb}
          <div class="cite-text" id="cite-text-${c.rank}">${esc(c.snippet)}</div>
          ${expandBtn}
          ${tags ? `<div class="cite-tags">${tags}</div>` : ""}
        </div>
      </details>`;
    }).join("");
  }

  function syncContextBadges() {
    const scopeRow = document.querySelector(".ask-scope-row");
    if (!scopeRow) return;
    let runPill = document.getElementById("ask-run-pill");
    if (S.runNumber > 0) {
      if (!runPill) {
        runPill = document.createElement("button");
        runPill.type = "button";
        runPill.id = "ask-run-pill";
        runPill.className = "ask-run-pill ask-mono";
        runPill.title = "点击取消单期限定";
        runPill.addEventListener("click", () => {
          S.runNumber = 0;
          syncContextBadges();
          showToast("已切换回全库检索");
        });
        scopeRow.appendChild(runPill);
      }
      runPill.textContent = `R${String(S.runNumber).padStart(2, "0")} ×`;
    } else if (runPill) {
      runPill.remove();
    }
    let histBtn = document.getElementById("ask-hist-reset");
    if (S.history.length > 0) {
      if (!histBtn) {
        histBtn = document.createElement("button");
        histBtn.type = "button";
        histBtn.id = "ask-hist-reset";
        histBtn.className = "ask-hist-badge";
        histBtn.title = "开启新话题（清空追问上下文）";
        histBtn.setAttribute("aria-label", "开启新话题");
        histBtn.addEventListener("click", () => {
          S.history = [];
          syncContextBadges();
          showToast("已开启新话题");
        });
        const tb = document.querySelector(".ask-toolbar");
        if (tb && synthBtn) tb.insertBefore(histBtn, synthBtn);
      }
      histBtn.innerHTML = `${RESET_SVG}<span>追问 ${S.history.length}</span>`;
      input.placeholder = "继续追问（已带前序上下文）...";
    } else {
      if (histBtn) histBtn.remove();
      input.placeholder = S.isGuest
        ? (S.runNumber > 0 ? `追问第 ${S.runNumber} 期或灵感盒相关内容...` : "想找哪期灵感盒内容或问题，直接问...")
        : (S.runNumber > 0 ? `追问第 ${S.runNumber} 期或关联老笔记...` : "想翻什么老笔记或资料，直接问...");
    }
  }

  function bindHeadActs(count) {
    const copyBtn = document.getElementById("ask-copy");
    if (copyBtn) {
      copyBtn.addEventListener("click", async () => {
        try { await copyText(S.lastCopy); showToast(`已连同 ${count} 条出处一起复制`); } catch (_) { showToast("复制失败"); }
      });
    }
    const sparkBtn = document.getElementById("ask-save-spark");
    if (sparkBtn) {
      sparkBtn.addEventListener("click", async () => {
        if (!S.lastAnswer || sparkBtn.classList.contains("active")) return;
        sparkBtn.disabled = true;
        try {
          const text = `问：${S.lastQuestion}\n答：${S.lastAnswer.slice(0, 320)}`;
          const r = await fetch("api/spark/inbox", {
            method: "POST",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ text, tag: "问答沉淀", source_run: S.runNumber || null }),
          });
          if (r.ok) {
            sparkBtn.classList.add("active");
            showToast("已存入闪念箱，已可全库检索");
          } else {
            showToast("存入失败");
          }
        } catch (_) {
          showToast("网络异常");
        } finally {
          sparkBtn.disabled = false;
        }
      });
    }
  }

  function modeLabelOf(mode, ready) {
    if (mode === "gemini_rag" || mode === "llm_rag") return "帮你总结（带出处）";
    if (mode === "evidence_structured") return "原文摘录";
    if (mode === "no_match") return "库里还没记过";
    if (ready === false) return "资料整理中";
    return "直接翻原文";
  }

  function formatLatencyBadge(ttftMs, totalMs, cached) {
    if (totalMs == null) return "";
    if (cached) {
      return `<span class="ask-pill soft ask-mono">缓存 · ${Math.round(totalMs)}ms</span>`;
    }
    if (ttftMs != null && ttftMs > 0) {
      return `<span class="ask-pill soft ask-mono">${Math.round(ttftMs)}ms 首字 · ${Math.round(totalMs)}ms</span>`;
    }
    return `<span class="ask-pill soft ask-mono">${Math.round(totalMs)}ms</span>`;
  }

  function renderResult(data) {
    S.lastCopy = data.copy_prompt || data.question || "";
    S.lastQuestion = data.question || S.lastQuestion;
    S.lastAnswer = data.answer || "";
    const cites = Array.isArray(data.citations) ? data.citations : [];
    const citeHtml = buildCiteHtml(cites);
    const modeLabel = modeLabelOf(data.mode, data.ready);

    resultEl.innerHTML = `
      <div class="ask-card">
        <div class="ask-head">
          <div id="ask-pills" style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
            <span class="ask-h">回答与依据</span>
            <span class="ask-pill">${esc(modeLabel)}</span>
            ${formatLatencyBadge(data.ttft_ms, data.latency_ms, data.cached)}
          </div>
          <div class="ask-head-acts">
            ${S.lastAnswer && !S.isGuest ? `<button type="button" id="ask-save-spark" class="ask-ico-act" title="存入闪念箱" aria-label="存入闪念箱">${SPARK_SVG}</button>` : ""}
            ${cites.length ? `<button type="button" id="ask-copy" class="ask-ico-act" title="复制带出处" aria-label="复制带出处">${COPY_SVG}</button>` : ""}
          </div>
        </div>
        <div id="ask-answer-live" class="ask-answer">${formatAnswerHtml(data.answer || "")}</div>
      </div>
      ${cites.length ? `<div class="ask-card" style="margin-top:10px;"><div class="ask-head"><span class="ask-h">${S.isGuest ? "参考灵感盒原文" : "参考笔记原文"}</span><span class="ask-pill soft ask-mono">${cites.length} 条</span></div><div class="cite-list">${citeHtml}</div></div>` : ""}
    `;
    bindHeadActs(cites.length);
  }

  function renderStreamShell(meta) {
    S.lastCopy = meta.copy_prompt || meta.question || "";
    S.lastQuestion = meta.question || S.lastQuestion;
    S.lastAnswer = "";
    const cites = Array.isArray(meta.citations) ? meta.citations : [];
    const citeHtml = buildCiteHtml(cites);
    const rMs = meta.retrieve_ms != null ? `<span class="ask-pill soft ask-mono">检索 ${meta.retrieve_ms}ms</span>` : "";
    resultEl.innerHTML = `
      <div class="ask-card">
        <div class="ask-head">
          <div id="ask-pills" style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
            <span class="ask-h">回答与依据</span>
            <span class="ask-pill">${meta.will_stream ? "正在整理回答" : "整理依据"}</span>
            ${rMs}
          </div>
          <div class="ask-head-acts">
            ${S.isGuest ? "" : `<button type="button" id="ask-save-spark" class="ask-ico-act" title="存入闪念箱" aria-label="存入闪念箱" disabled>${SPARK_SVG}</button>`}
            ${cites.length ? `<button type="button" id="ask-copy" class="ask-ico-act" title="复制带出处" aria-label="复制带出处">${COPY_SVG}</button>` : ""}
          </div>
        </div>
        <div id="ask-answer-live" class="ask-answer${meta.will_stream ? " streaming" : ""}"></div>
      </div>
      ${cites.length ? `<div class="ask-card" style="margin-top:10px;"><div class="ask-head"><span class="ask-h">${S.isGuest ? "参考灵感盒原文" : "参考笔记原文"}</span><span class="ask-pill soft ask-mono">${cites.length} 条</span></div><div class="cite-list">${citeHtml}</div></div>` : ""}
    `;
    bindHeadActs(cites.length);
  }

  resultEl.addEventListener("click", (ev) => {
    const ep = ev.target.closest("[data-ep-link]");
    if (ep) { ev.stopPropagation(); return; }
    const exp = ev.target.closest("[data-expand-cite]");
    if (exp) {
      const rk = exp.dataset.expandCite;
      const item = S.citeMap && S.citeMap.get(rk);
      const txtEl = document.getElementById(`cite-text-${rk}`);
      if (!item || !txtEl) return;
      const expanded = exp.getAttribute("aria-expanded") === "true";
      exp.setAttribute("aria-expanded", expanded ? "false" : "true");
      txtEl.textContent = expanded ? item.snippet : item.full;
      const sp = exp.querySelector("span");
      if (sp) sp.textContent = expanded ? `展开全文 (${item.full.length}字)` : "收起";
      return;
    }
    const btn = ev.target.closest("[data-cite]");
    if (btn) jumpToCite(btn.dataset.cite);
  });

  async function consumeSse(resp) {
    const reader = resp.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buf = "";
    let accText = "";
    let gotDone = false;
    let rafId = 0;

    const flushDelta = () => {
      rafId = 0;
      const ansEl = document.getElementById("ask-answer-live");
      if (ansEl) ansEl.innerHTML = formatAnswerHtml(accText);
    };

    const handleBlock = (block) => {
      let evName = "message";
      const dataLines = [];
      for (const rawLine of block.split(/\r?\n/)) {
        if (rawLine.startsWith("event:")) evName = rawLine.slice(6).trim();
        else if (rawLine.startsWith("data:")) dataLines.push(rawLine.slice(5).trimStart());
      }
      if (!dataLines.length) return;
      let payload;
      try { payload = JSON.parse(dataLines.join("\n")); } catch (_) { return; }

      if (evName === "meta") {
        renderStreamShell(payload);
      } else if (evName === "delta") {
        accText += payload.text || "";
        if (!rafId) rafId = requestAnimationFrame(flushDelta);
      } else if (evName === "done") {
        if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
        gotDone = true;
        const pillsEl = document.getElementById("ask-pills");
        if (pillsEl) {
          pillsEl.innerHTML = `
            <span class="ask-h">回答与依据</span>
            <span class="ask-pill">${esc(modeLabelOf(payload.mode, true))}</span>
            ${formatLatencyBadge(payload.ttft_ms, payload.latency_ms, payload.cached)}
          `;
        }
        const ansEl = document.getElementById("ask-answer-live");
        const finalAns = payload.answer || accText;
        S.lastAnswer = finalAns;
        const spk = document.getElementById("ask-save-spark");
        if (spk) spk.disabled = !finalAns;
        if (ansEl) {
          ansEl.classList.remove("streaming");
          ansEl.innerHTML = formatAnswerHtml(finalAns);
        }
        if (finalAns && S.lastQuestion) {
          S.history.push({ q: S.lastQuestion, a: finalAns.slice(0, 300) });
          if (S.history.length > 2) S.history = S.history.slice(-2);
          syncContextBadges();
        }
      }
    };

    while (true) {
      const { value, done } = await reader.read();
      if (value) buf += decoder.decode(value, { stream: true });
      let sep;
      while ((sep = buf.search(/\r?\n\r?\n/)) !== -1) {
        const block = buf.slice(0, sep);
        const match = buf.slice(sep).match(/^\r?\n\r?\n/);
        buf = buf.slice(sep + (match ? match[0].length : 2));
        if (block.trim()) handleBlock(block);
      }
      if (done) {
        buf += decoder.decode();
        if (buf.trim()) handleBlock(buf);
        break;
      }
    }
    if (!gotDone) {
      const ansEl = document.getElementById("ask-answer-live");
      if (ansEl) ansEl.classList.remove("streaming");
    }
  }

  async function runQuery(q) {
    const text = (q || "").trim();
    if (!text) return;
    if (S.ctrl) { try { S.ctrl.abort(); } catch (_) {} }
    const ctrl = new AbortController();
    S.ctrl = ctrl;
    S.busy = true;
    sendBtn.disabled = true;
    const wantStream = S.synthesize && S.llmEnabled;
    S.lastQuestion = text;
    resultEl.innerHTML = `<div class="ask-card"><div class="ask-empty">${S.isGuest ? "正在检索灵感盒..." : (wantStream ? "正在全库检索..." : "正在全库检索并整理原文依据...")}</div></div>`;
    try {
      const r = await fetch("api/ask-vault", {
        method: "POST",
        credentials: "same-origin",
        signal: ctrl.signal,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question: text,
          scope: S.scope,
          media_type: S.mediaType,
          run_number: S.runNumber || 0,
          history: S.history.slice(-2),
          synthesize: wantStream,
          stream: wantStream,
          top_k: 5,
        }),
      });
      if (r.status === 401) { location.reload(); return; }
      const ctype = (r.headers.get("Content-Type") || "").toLowerCase();
      if (r.ok && ctype.includes("text/event-stream") && r.body) {
        await consumeSse(r);
        return;
      }
      const data = await r.json();
      if (!r.ok) {
        resultEl.innerHTML = `<div class="ask-card"><div class="ask-empty">${esc(data.error || "检索失败，请重试")}</div></div>`;
        return;
      }
      renderResult(data);
      if (data.answer) {
        S.history.push({ q: text, a: String(data.answer).slice(0, 300) });
        if (S.history.length > 2) S.history = S.history.slice(-2);
        syncContextBadges();
      }
    } catch (err) {
      if (err && err.name === "AbortError") return;
      resultEl.innerHTML = '<div class="ask-card"><div class="ask-empty">网络异常，请重试。</div></div>';
    } finally {
      if (S.ctrl === ctrl) {
        S.ctrl = null;
        S.busy = false;
        sendBtn.disabled = false;
      }
    }
  }

  document.querySelectorAll(".ask-chip[data-media]").forEach((btn) => {
    btn.addEventListener("click", () => {
      S.mediaType = btn.dataset.media;
      document.querySelectorAll(".ask-chip[data-media]").forEach((b) => b.classList.toggle("active", b === btn));
      if (input.value.trim()) runQuery(input.value);
    });
  });

  document.querySelectorAll(".ask-mini[data-scope]").forEach((btn) => {
    btn.addEventListener("click", () => {
      S.scope = btn.dataset.scope;
      document.querySelectorAll(".ask-mini[data-scope]").forEach((b) => b.classList.toggle("active", b === btn));
      if (input.value.trim()) runQuery(input.value);
    });
  });

  if (synthBtn) {
    synthBtn.addEventListener("click", () => {
      if (!S.llmEnabled) {
        showToast("当前直接为你列出相关原文");
        return;
      }
      S.synthesize = !S.synthesize;
      syncSynthUi();
      if (input.value.trim()) runQuery(input.value);
    });
  }

  form.addEventListener("submit", (ev) => { ev.preventDefault(); runQuery(input.value); });
  input.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" && !ev.shiftKey) { ev.preventDefault(); runQuery(input.value); }
  });

  function applyMeta(m) {
    if (!m) return;
    S.meta = m;
    S.isGuest = m.role === "guest";
    S.llmEnabled = Boolean(m.llm_enabled);
    S.synthesize = S.llmEnabled;
    if (S.isGuest) {
      S.scope = "box";
      document.title = "问灵感盒";
      const titleEl = document.querySelector(".ask-title");
      if (titleEl) titleEl.textContent = "问灵感盒";
      const topR = document.querySelector(".ask-top-r");
      if (topR) topR.style.display = "none";
      const scopeRow = document.querySelector(".ask-scope-row");
      if (scopeRow) scopeRow.style.display = "none";
    }
    syncSynthUi();
    syncContextBadges();

    if (m.ready) {
      const mc = m.media_counts || {};
      const extra = (mc.image || 0) + (mc.pdf || 0) + (mc.pptx || 0) + (mc.video || 0);
      pill.textContent = extra ? `${m.total_docs} 份·含 ${extra} 图文` : `${m.total_docs} 份`;
      const nonZeroTypes = Object.values(mc).filter((n) => Number(n || 0) > 0).length;
      const mediaRow = document.querySelector(".ask-media-row");
      if (S.isGuest && mediaRow && nonZeroTypes <= 1) mediaRow.style.display = "none";
      document.querySelectorAll(".ask-chip[data-media]").forEach((b) => {
        const mt = b.dataset.media;
        if (mt === "all") b.textContent = `全部 ${m.total_docs}`;
        else {
          const cnt = Number(mc[mt] || 0);
          const base = MEDIA_LABELS[mt] || mt;
          b.textContent = cnt > 0 ? `${base} ${cnt}` : base;
          if (S.isGuest) b.style.display = cnt > 0 ? "" : "none";
        }
      });
    } else {
      pill.textContent = "整理中";
    }
    const qs = Array.isArray(m.suggested_questions) ? m.suggested_questions : [];
    presetsEl.innerHTML = qs.map((q) => `<button type="button" class="ask-preset-btn" data-q="${esc(q)}">${esc(q)}</button>`).join("");
    presetsEl.querySelectorAll("[data-q]").forEach((b) => {
      b.addEventListener("click", () => { S.history = []; syncContextBadges(); input.value = b.dataset.q; runQuery(b.dataset.q); });
    });
  }

  async function loadMeta() {
    let cachedSig = "";
    const cached = await idbSub("get", "sub:ask-meta");
    if (cached) {
      cachedSig = JSON.stringify([cached.role, cached.ready, cached.total_docs, cached.llm_enabled, cached.suggested_questions]);
      applyMeta(cached);
    }
    try {
      const bootP = window.__askMetaBoot || null;
      window.__askMetaBoot = null;
      const r = (bootP ? await bootP : null) || await fetch("api/ask-vault/meta", { credentials: "same-origin" });
      if (r.status === 401) { location.reload(); return; }
      const m = await r.json();
      idbSub("set", "sub:ask-meta", m);
      const nextSig = JSON.stringify([m.role, m.ready, m.total_docs, m.llm_enabled, m.suggested_questions]);
      if (nextSig !== cachedSig) applyMeta(m);
    } catch (_) {
      if (!S.meta) pill.textContent = "连接异常";
    }
  }

  syncContextBadges();
  loadMeta();
})();
