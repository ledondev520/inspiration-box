/* Lightweight owner-only AI assist sheets & helpers: Episode Companion Q&A, Triage Review, Quiz/Flashcard AI. */
(function () {
  const SPARK_SVG = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/><path d="M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z"/></svg>';
  const SEND_SVG = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/></svg>';

  let activeBackdrop = null;
  let activeCtrl = null;
  const runHistories = new Map();

  function escHtml(s) {
    return String(s || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  function fmtAnswer(text) {
    return escHtml(text || "")
      .replace(/\[#(\d{1,2})\]/g, '<span class="ai-cite-tag mono">[#$1]</span>')
      .replace(/《([^《》]{1,80})》/g, "<strong>《$1》</strong>");
  }

  function closeSheet() {
    if (activeCtrl) { try { activeCtrl.abort(); } catch (_) {} activeCtrl = null; }
    if (activeBackdrop) {
      activeBackdrop.classList.add("hidden");
      activeBackdrop.setAttribute("aria-hidden", "true");
    }
  }

  function ensureBackdrop() {
    if (activeBackdrop) return activeBackdrop;
    const bd = document.createElement("div");
    bd.id = "ai-assist-backdrop";
    bd.className = "sheet-backdrop hidden";
    bd.setAttribute("aria-hidden", "true");
    bd.innerHTML = '<div class="bottom-sheet ai-sheet" role="dialog" aria-modal="true" aria-label="AI 助手"></div>';
    bd.addEventListener("click", (ev) => { if (ev.target === bd) closeSheet(); });
    document.body.appendChild(bd);
    activeBackdrop = bd;
    return bd;
  }

  function openBackdropWith(innerHtml) {
    const bd = ensureBackdrop();
    const sheet = bd.querySelector(".ai-sheet");
    sheet.innerHTML = '<div class="sheet-handle" aria-hidden="true"></div>' + innerHtml;
    bd.classList.remove("hidden");
    bd.setAttribute("aria-hidden", "false");
    return sheet;
  }

  async function consumeSse(resp, handlers) {
    const reader = resp.body.getReader();
    const dec = new TextDecoder("utf-8");
    let buf = "";
    const dispatch = (block) => {
      let evName = "message";
      const lines = [];
      for (const line of block.split(/\r?\n/)) {
        if (line.startsWith("event:")) evName = line.slice(6).trim();
        else if (line.startsWith("data:")) lines.push(line.slice(5).trimStart());
      }
      if (!lines.length) return;
      try {
        const data = JSON.parse(lines.join("\n"));
        if (handlers[evName]) handlers[evName](data);
      } catch (_) {}
    };
    while (true) {
      const { value, done } = await reader.read();
      if (value) buf += dec.decode(value, { stream: true });
      let sep;
      while ((sep = buf.search(/\r?\n\r?\n/)) !== -1) {
        const block = buf.slice(0, sep);
        const m = buf.slice(sep).match(/^\r?\n\r?\n/);
        buf = buf.slice(sep + (m ? m[0].length : 2));
        if (block.trim()) dispatch(block);
      }
      if (done) {
        buf += dec.decode();
        if (buf.trim()) dispatch(buf);
        break;
      }
    }
  }

  function openEpisodeAskSheet(item, opts) {
    const { api, showToast, icon } = opts || {};
    if (!item || !api) return;
    const rn = Number(item.run_number || 0);
    const shortTitle = (item.visual && item.visual.short_title) || item.topic || `第 ${rn} 期`;
    const noteText = (item.feedback && item.feedback.note) || "";
    const hist = runHistories.get(rn) || [];
    let lastQA = hist.length ? hist[hist.length - 1] : null;

    const isGuest = document.body.classList.contains("guest-mode");
    const sheet = openBackdropWith(`
      <div class="sheet-head">
        <div class="ai-sheet-title-wrap">
          <span class="ai-sheet-kicker mono">R${String(rn).padStart(2, "0")} 伴读</span>
          <h3>${escHtml(shortTitle.slice(0, 22))}</h3>
        </div>
        <div class="ai-sheet-acts">
          <button type="button" class="icon-btn" id="ai-ask-reset" title="清空对话" aria-label="清空对话">${icon ? icon("undo", 16) : ""}</button>
          <button type="button" class="icon-btn ${isGuest ? "hidden" : ""}" id="ai-ask-save" title="存入闪念箱" aria-label="存入闪念箱" ${lastQA ? "" : "disabled"}>${SPARK_SVG}</button>
          <button type="button" class="icon-btn" id="ai-sheet-close" title="关闭" aria-label="关闭">${icon ? icon("trash", 16) : ""}</button>
        </div>
      </div>
      <div class="ai-chip-row">
        <button type="button" class="ai-chip" data-q="${escHtml(`第 ${rn} 期《${shortTitle.slice(0, 26)}》最核心的 3 个判断与数据依据是什么？`)}">核心结论</button>
        <button type="button" class="ai-chip" data-q="${escHtml(`第 ${rn} 期《${shortTitle.slice(0, 26)}》最容易踩坑的地方或适用边界是什么？`)}">盲区边界</button>
        <button type="button" class="ai-chip" data-q="${escHtml(isGuest ? `第 ${rn} 期《${shortTitle.slice(0, 26)}》和灵感盒里其他哪几期有关联？` : `第 ${rn} 期《${shortTitle.slice(0, 26)}》和我库里哪些老笔记有关联？`)}">${isGuest ? "往期关联" : "老笔记关联"}</button>
      </div>
      <div class="ai-chat-log" id="ai-chat-log"></div>
      <form class="ai-input-row" id="ai-ask-form">
        <input id="ai-ask-input" type="text" maxlength="300" autocomplete="off" placeholder="针对本期追问（播客不中断）...">
        <button type="submit" class="ai-send-btn" id="ai-ask-send" aria-label="发送">${SEND_SVG}</button>
      </form>
    `);

    const logEl = sheet.querySelector("#ai-chat-log");
    const formEl = sheet.querySelector("#ai-ask-form");
    const inpEl = sheet.querySelector("#ai-ask-input");
    const sendEl = sheet.querySelector("#ai-ask-send");
    const saveEl = sheet.querySelector("#ai-ask-save");
    const resetEl = sheet.querySelector("#ai-ask-reset");

    function formatCiteChips(cites, ansText) {
      const usedRanks = new Set();
      for (const m of String(ansText || "").matchAll(/\[#(\d{1,2})\]/g)) usedRanks.add(Number(m[1]));
      const list = (cites || []).filter((c) => c && c.rank);
      const picked = usedRanks.size ? list.filter((c) => usedRanks.has(Number(c.rank))) : list.slice(0, 3);
      const finalPool = picked.length ? picked : list.slice(0, 3);
      const grouped = [];
      const byLabel = new Map();
      for (const c of finalPool) {
        const cRun = Number(c.run_number || 0);
        const rawTitle = String(c.title || "").trim();
        let sec = String(c.section || "").trim();
        if (!sec && rawTitle.includes(" · ")) sec = rawTitle.split(" · ").slice(1).join(" · ").trim();
        let label = "";
        if (cRun > 0 && cRun === rn) {
          label = sec ? `本期 · ${sec.slice(0, 18)}` : "本期正文";
        } else {
          const baseT = rawTitle.split(" · ")[0].trim() || rawTitle;
          label = baseT.slice(0, 22);
        }
        if (byLabel.has(label)) {
          byLabel.get(label).ranks.push(c.rank);
        } else {
          const entry = { label, ranks: [c.rank] };
          byLabel.set(label, entry);
          grouped.push(entry);
        }
      }
      return grouped.slice(0, 5).map((g) => {
        const tag = g.ranks.map((r) => `#${r}`).join(" ");
        return `<span class="ai-mini-cite">[${tag}] ${escHtml(g.label)}</span>`;
      }).join("");
    }

    function renderLog() {
      if (!hist.length) {
        logEl.innerHTML = '<div class="ai-empty">点上方快捷问题，或直接追问本期细节与老笔记关联。</div>';
        saveEl.disabled = true;
        return;
      }
      logEl.innerHTML = hist.map((t) => {
        const cites = formatCiteChips(t.cites, t.a);
        return `<div class="ai-turn"><div class="ai-q">${escHtml(t.q)}</div><div class="ai-a">${fmtAnswer(t.a)}</div>${cites ? `<div class="ai-cites">${cites}</div>` : ""}</div>`;
      }).join("");
      logEl.scrollTop = logEl.scrollHeight;
      saveEl.disabled = false;
    }

    async function ask(qText) {
      const q = String(qText || "").trim();
      if (!q) return;
      if (activeCtrl) { try { activeCtrl.abort(); } catch (_) {} }
      const ctrl = new AbortController();
      activeCtrl = ctrl;
      sendEl.disabled = true;
      inpEl.value = "";

      const prior = hist.slice(-2).map((t) => ({ q: t.q, a: t.a }));
      const turn = { q, a: "", cites: [] };
      hist.push(turn);
      if (hist.length > 6) hist.splice(0, hist.length - 6);
      runHistories.set(rn, hist);
      renderLog();

      const allAns = logEl.querySelectorAll(".ai-a");
      const liveAns = allAns[allAns.length - 1];
      if (liveAns) { liveAns.classList.add("streaming"); liveAns.textContent = "检索中..."; }

      try {
        const r = await fetch("api/ask-vault", {
          method: "POST",
          credentials: "same-origin",
          signal: ctrl.signal,
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            question: q,
            run_number: rn,
            note: noteText,
            history: prior,
            synthesize: true,
            stream: true,
            top_k: 5,
          }),
        });
        if (r.status === 401) { closeSheet(); location.reload(); return; }
        const ctype = (r.headers.get("Content-Type") || "").toLowerCase();
        if (r.ok && ctype.includes("text/event-stream") && r.body) {
          let acc = "";
          let rafPending = 0;
          const flushLive = () => {
            rafPending = 0;
            if (liveAns) { liveAns.innerHTML = fmtAnswer(acc); logEl.scrollTop = logEl.scrollHeight; }
          };
          await consumeSse(r, {
            meta: (m) => { turn.cites = Array.isArray(m.citations) ? m.citations : []; },
            delta: (d) => {
              acc += d.text || "";
              turn.a = acc;
              if (!rafPending) rafPending = requestAnimationFrame(flushLive);
            },
            done: (d) => {
              if (rafPending) { cancelAnimationFrame(rafPending); rafPending = 0; }
              turn.a = d.answer || acc || "暂无相关依据。";
              lastQA = turn;
              renderLog();
            },
          });
        } else {
          const d = await r.json();
          turn.cites = Array.isArray(d.citations) ? d.citations : [];
          turn.a = d.answer || d.error || "检索失败，请重试。";
          lastQA = turn;
          renderLog();
        }
      } catch (err) {
        if (err && err.name === "AbortError") return;
        turn.a = "网络异常，请重试。";
        renderLog();
      } finally {
        if (activeCtrl === ctrl) activeCtrl = null;
        sendEl.disabled = false;
      }
    }

    sheet.querySelector("#ai-sheet-close").addEventListener("click", closeSheet);
    resetEl.addEventListener("click", () => {
      hist.length = 0;
      runHistories.delete(rn);
      lastQA = null;
      renderLog();
      if (showToast) showToast("已清空本期对话");
    });
    saveEl.addEventListener("click", async () => {
      if (!lastQA || !lastQA.a) return;
      saveEl.disabled = true;
      try {
        const text = `R${String(rn).padStart(2, "0")} 追问「${lastQA.q}」：${lastQA.a.slice(0, 280)}`;
        const r = await api("api/spark/inbox", { method: "POST", body: JSON.stringify({ text, tag: "伴读追问", source_run: rn }) });
        if (r.ok) {
          saveEl.classList.add("active");
          if (showToast) showToast("已存入闪念箱，可全库检索");
        }
      } catch (_) {
        if (showToast) showToast("保存失败");
      } finally {
        saveEl.disabled = false;
      }
    });
    sheet.querySelectorAll(".ai-chip[data-q]").forEach((btn) => {
      btn.addEventListener("click", () => ask(btn.dataset.q));
    });
    formEl.addEventListener("submit", (ev) => { ev.preventDefault(); ask(inpEl.value); });
    renderLog();
  }

  async function openTriageReviewSheet(opts) {
    const { api, showToast, icon } = opts || {};
    if (!api) return;
    const sheet = openBackdropWith(`
      <div class="sheet-head">
        <div class="ai-sheet-title-wrap">
          <span class="ai-sheet-kicker">AI 偏好雷达</span>
          <h3>划卡口味复盘</h3>
        </div>
        <div class="ai-sheet-acts">
          <button type="button" class="icon-btn" id="ai-tr-refresh" title="重新提炼" aria-label="重新提炼">${icon ? icon("refresh", 16) : ""}</button>
          <button type="button" class="icon-btn" id="ai-sheet-close" title="关闭" aria-label="关闭">${icon ? icon("trash", 16) : ""}</button>
        </div>
      </div>
      <div class="ai-review-body" id="ai-tr-body"><div class="ai-empty">正在汇总你的偏好与备注...</div></div>
    `);

    const bodyEl = sheet.querySelector("#ai-tr-body");
    const refBtn = sheet.querySelector("#ai-tr-refresh");
    sheet.querySelector("#ai-sheet-close").addEventListener("click", closeSheet);

    async function load(force) {
      refBtn.classList.add("spinning");
      bodyEl.innerHTML = '<div class="ai-empty">正在提炼偏好主线与下轮建议...</div>';
      try {
        const r = await api("api/ai-assist", { method: "POST", body: JSON.stringify({ action: "triage_review", force: Boolean(force) }) });
        const d = await r.json();
        if (!r.ok || !d.ok) { bodyEl.innerHTML = '<div class="ai-empty">复盘失败，请稍后再试。</div>'; return; }
        const c = d.counts || {};
        const stats = `<div class="ai-stat-pills mono"><span>有启发 ${c.spark || 0}</span><span>想深挖 ${c.deep || 0}</span><span>跳过 ${c.dismiss || 0}</span></div>`;
        const themes = (d.themes || []).map((t) => `<div class="ai-theme-item"><strong>${escHtml(t.title)}</strong><p>${escHtml(t.body)}</p></div>`).join("");
        const topics = (d.next_topics || []).map((t) => `<button type="button" class="ai-topic-btn" data-save-topic="${escHtml(t)}"><span>${escHtml(t)}</span><span class="ai-topic-ico">${SPARK_SVG}</span></button>`).join("");
        bodyEl.innerHTML = `
          ${stats}
          <p class="ai-review-sum">${escHtml(d.summary || "")}</p>
          ${themes ? `<div class="ai-theme-list">${themes}</div>` : ""}
          ${topics ? `<div class="ai-topic-sec"><div class="ai-sec-k">点一下存为下轮选题闪念</div><div class="ai-topic-list">${topics}</div></div>` : ""}
        `;
        bodyEl.querySelectorAll("[data-save-topic]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            if (btn.classList.contains("saved")) return;
            btn.disabled = true;
            try {
              const resp = await api("api/spark/inbox", {
                method: "POST",
                body: JSON.stringify({ text: `下轮选题建议：${btn.dataset.saveTopic}`, tag: "下轮选题" }),
              });
              if (resp.ok) {
                btn.classList.add("saved");
                if (showToast) showToast("已加入闪念箱");
              }
            } catch (_) {
              if (showToast) showToast("保存失败");
            } finally {
              btn.disabled = false;
            }
          });
        });
      } catch (_) {
        bodyEl.innerHTML = '<div class="ai-empty">网络异常，请重试。</div>';
      } finally {
        refBtn.classList.remove("spinning");
      }
    }

    refBtn.addEventListener("click", () => load(true));
    load(false);
  }

  async function gradeBlankAnswer(payload, api) {
    const r = await api("api/ai-assist", {
      method: "POST",
      body: JSON.stringify({ action: "quiz_grade", mode: "grade", ...payload }),
    });
    const d = await r.json();
    if (!r.ok || !d.ok) throw new Error(d.error || "grade_failed");
    return d;
  }

  async function drillFlashcard(payload, api) {
    const r = await api("api/ai-assist", {
      method: "POST",
      body: JSON.stringify({ action: "quiz_grade", mode: "drill", ...payload }),
    });
    const d = await r.json();
    if (!r.ok || !d.ok) throw new Error(d.error || "drill_failed");
    return d;
  }

  window.SBoxAiAssist = {
    openEpisodeAskSheet,
    openTriageReviewSheet,
    gradeBlankAnswer,
    drillFlashcard,
    closeSheet,
    SPARK_SVG,
  };
})();
