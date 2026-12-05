/* Interactive Quiz & Mobile Flip Flashcards cards for Inspiration Box detail view. */
(function () {
  function buildQuizCard(quizData, ctx) {
    const { esc, icon } = ctx;
    const wrap = document.createElement("section");
    wrap.className = "media-card";
    const qs = Array.isArray(quizData && quizData.questions) ? quizData.questions : [];
    const results = new Map();
    wrap.innerHTML = `<div class="media-head"><div class="media-label">${icon("quiz", 16)} 互动自测（${qs.length} 题）</div><div style="display:flex;align-items:center;gap:10px;"><span class="top-count mono" data-quiz-score style="margin:0;">已答 0 / ${qs.length}</span><button type="button" class="btn-subtle" data-quiz-reset>重做</button></div></div><div class="quiz-list"></div>`;
    const listEl = wrap.querySelector(".quiz-list");
    const scoreEl = wrap.querySelector("[data-quiz-score]");
    const updateScore = () => { let ok = 0; results.forEach((v) => { if (v) ok++; }); scoreEl.textContent = `答对 ${ok} / ${results.size}（共 ${qs.length} 题）`; };
    function renderQuestions() {
      results.clear(); updateScore(); listEl.innerHTML = "";
      qs.forEach((q, idx) => {
        const card = document.createElement("div"); card.className = "quiz-q";
        const typeLabel = q.type === "multiple_select" ? "多选题" : q.type === "fill_in_the_blank" ? "填空题" : "单选题";
        card.innerHTML = `<div class="quiz-q-head"><span class="quiz-num mono">第 ${idx + 1} 题</span><span>·</span><span>${typeLabel}</span></div><p class="quiz-stem">${esc(q.question)}</p>`;
        const body = document.createElement("div");
        const explain = document.createElement("div"); explain.className = "quiz-explain hidden";
        const selected = new Set();
        if (q.type === "fill_in_the_blank") {
          body.innerHTML = `<div class="quiz-blank-row"><input type="text" placeholder="用自己的话填答案" aria-label="填空答案"><button type="button" class="btn-primary" data-check>核对</button></div>`;
          const inp = body.querySelector("input");
          const checkBtn = body.querySelector("[data-check]");
          checkBtn.addEventListener("click", async () => {
            const rawVal = inp.value.trim();
            const val = rawVal.toLowerCase();
            const accepts = [q.bestAnswer, ...(q.acceptableAnswers || [])].filter(Boolean).map((x) => String(x).trim().toLowerCase());
            const literalOk = Boolean(val && accepts.some((a) => val === a || val.includes(a)));
            if (literalOk || !rawVal || ctx.isGuest || !ctx.api || !window.SBoxAiAssist) {
              results.set(idx, literalOk); updateScore();
              explain.className = "quiz-explain" + (literalOk ? "" : " wrong");
              explain.innerHTML = `<strong>${literalOk ? "回答正确" : "参考答案：" + esc(q.bestAnswer || "")}</strong><br>${esc(q.rationale || "")}`;
              return;
            }
            checkBtn.disabled = true;
            explain.className = "quiz-explain";
            explain.textContent = "语义核对中...";
            try {
              const g = await window.SBoxAiAssist.gradeBlankAnswer({
                question: q.question || "",
                expected: q.bestAnswer || "",
                user_answer: rawVal,
                rationale: q.rationale || "",
              }, ctx.api);
              const ok = Boolean(g.correct);
              results.set(idx, ok); updateScore();
              explain.className = "quiz-explain" + (ok ? "" : " wrong");
              explain.innerHTML = `<strong>${esc(g.verdict || (ok ? "答对了" : "有偏差"))}</strong>${g.synthesized ? ' <span class="quiz-ai-badge">语义判定</span>' : ""}<br>${esc(g.feedback || q.rationale || "")}${g.key_point ? `<div class="quiz-key-pt">锚点：${esc(g.key_point)}</div>` : ""}`;
            } catch (_) {
              results.set(idx, false); updateScore();
              explain.className = "quiz-explain wrong";
              explain.innerHTML = `<strong>参考答案：${esc(q.bestAnswer || "")}</strong><br>${esc(q.rationale || "")}`;
            } finally {
              checkBtn.disabled = false;
            }
          });
        } else {
          const optsEl = document.createElement("div"); optsEl.className = "quiz-opts";
          const opts = Array.isArray(q.answerOptions) ? q.answerOptions : [];
          opts.forEach((opt, oi) => {
            const btn = document.createElement("button"); btn.type = "button"; btn.className = "quiz-opt"; btn.textContent = `${String.fromCharCode(65 + oi)}. ${opt.text}`;
            btn.addEventListener("click", () => {
              if (q.type === "multiple_choice") {
                optsEl.querySelectorAll(".quiz-opt").forEach((b, bi) => { b.classList.remove("selected", "correct", "wrong"); if (opts[bi].isCorrect) b.classList.add("correct"); else if (bi === oi) b.classList.add("wrong"); });
                const ok = Boolean(opt.isCorrect); results.set(idx, ok); updateScore();
                explain.className = "quiz-explain" + (ok ? "" : " wrong");
                explain.innerHTML = `<strong>${ok ? "答对了" : "再核对一下"}</strong><br>${esc(opt.rationale || "")}`;
              } else { if (selected.has(oi)) selected.delete(oi); else selected.add(oi); btn.classList.toggle("selected", selected.has(oi)); }
            });
            optsEl.appendChild(btn);
          });
          body.appendChild(optsEl);
          if (q.type === "multiple_select") {
            const act = document.createElement("div"); act.className = "quiz-actions";
            act.innerHTML = '<button type="button" class="btn-primary" data-check-multi>提交多选</button>';
            act.querySelector("[data-check-multi]").addEventListener("click", () => {
              const correctSet = new Set(opts.map((o, bi) => (o.isCorrect ? bi : -1)).filter((x) => x >= 0));
              const ok = selected.size === correctSet.size && [...correctSet].every((x) => selected.has(x));
              optsEl.querySelectorAll(".quiz-opt").forEach((b, bi) => { b.classList.remove("selected", "correct", "wrong"); if (opts[bi].isCorrect) b.classList.add("correct"); else if (selected.has(bi)) b.classList.add("wrong"); });
              results.set(idx, ok); updateScore();
              explain.className = "quiz-explain" + (ok ? "" : " wrong");
              explain.innerHTML = `<strong>${ok ? "全部选对" : "正确选项已标绿"}</strong><br>${opts.filter((o) => o.isCorrect).map((o) => `• ${esc(o.rationale || o.text)}`).join("<br>")}`;
            });
            body.appendChild(act);
          }
        }
        if (q.hint) {
          const hintRow = document.createElement("div"); hintRow.className = "quiz-actions";
          hintRow.innerHTML = '<button type="button" class="btn-subtle" data-hint>看一点提示</button>';
          hintRow.querySelector("[data-hint]").addEventListener("click", (ev) => { ev.target.textContent = "提示：" + q.hint; ev.target.disabled = true; });
          body.appendChild(hintRow);
        }
        card.appendChild(body); card.appendChild(explain); listEl.appendChild(card);
      });
    }
    wrap.querySelector("[data-quiz-reset]").addEventListener("click", renderQuestions);
    renderQuestions();
    return wrap;
  }

  function buildFlashcardsCard(fcData, runNum, ctx) {
    const { icon } = ctx;
    const cards = Array.isArray(fcData && fcData.cards) ? fcData.cards : [];
    const wrap = document.createElement("section");
    wrap.className = "media-card";
    if (!cards.length) return wrap;

    const storeKey = `sbox_fc_mastered_r${runNum}`;
    let mastered = new Set();
    try {
      const saved = JSON.parse(localStorage.getItem(storeKey) || "[]");
      if (Array.isArray(saved)) mastered = new Set(saved.map(Number));
    } catch (_) {}

    let onlyTodo = false;
    let cursor = 0;
    let flipped = false;

    wrap.innerHTML = `
      <div class="media-head">
        <div class="media-label">${icon("spark", 15)} 手机翻牌闪卡（${cards.length} 张）</div>
        <div style="display:flex;align-items:center;gap:8px;">
          <span class="top-count mono" data-fc-stat style="margin:0;"></span>
          <button type="button" class="btn-subtle" data-fc-filter>仅看未会</button>
        </div>
      </div>
      <div class="fc-card" data-fc-stage tabindex="0" role="button" aria-label="点击翻面查看答案">
        <div class="fc-meta">
          <span class="fc-idx mono" data-fc-idx></span>
          <span class="fc-side" data-fc-side></span>
        </div>
        <div class="fc-front" data-fc-front></div>
        <div class="fc-back hidden" data-fc-back></div>
      </div>
      <div class="fc-actions">
        <div class="fc-nav">
          <button type="button" class="btn-subtle" data-fc-prev>上一张</button>
          <button type="button" class="btn-primary fc-flip-btn" data-fc-flip>翻面看答案</button>
          <button type="button" class="btn-subtle" data-fc-next>下一张</button>
        </div>
        <div class="fc-right-acts">
          ${(!ctx.isGuest && ctx.api && window.SBoxAiAssist) ? `<button type="button" class="icon-btn fc-ai-btn" data-fc-ai title="AI 实战变式题" aria-label="实战变式追问">${window.SBoxAiAssist.SPARK_SVG}</button>` : ""}
          <button type="button" class="qt-btn" data-fc-done>标为已会</button>
        </div>
      </div>
      <div class="fc-drill-box hidden" data-fc-drill></div>
    `;

    const statEl = wrap.querySelector("[data-fc-stat]");
    const filterBtn = wrap.querySelector("[data-fc-filter]");
    const stageEl = wrap.querySelector("[data-fc-stage]");
    const idxEl = wrap.querySelector("[data-fc-idx]");
    const sideEl = wrap.querySelector("[data-fc-side]");
    const frontEl = wrap.querySelector("[data-fc-front]");
    const backEl = wrap.querySelector("[data-fc-back]");
    const flipBtn = wrap.querySelector("[data-fc-flip]");
    const doneBtn = wrap.querySelector("[data-fc-done]");
    const aiBtn = wrap.querySelector("[data-fc-ai]");
    const drillBox = wrap.querySelector("[data-fc-drill]");

    function saveMastered() { try { localStorage.setItem(storeKey, JSON.stringify([...mastered])); } catch (_) {} }
    function activeIndices() {
      const all = cards.map((_, i) => i);
      return onlyTodo ? all.filter((i) => !mastered.has(i)) : all;
    }

    function renderCard() {
      const list = activeIndices();
      statEl.textContent = `已会 ${mastered.size}/${cards.length}`;
      filterBtn.textContent = onlyTodo ? "看全部" : "仅看未会";
      if (!list.length) {
        stageEl.classList.remove("flipped");
        idxEl.textContent = "全部掌握";
        sideEl.textContent = "已完成";
        frontEl.textContent = "这一组闪卡已全部标为已会，点右上角「看全部」可重新复习。";
        backEl.classList.add("hidden");
        flipBtn.disabled = true;
        doneBtn.disabled = true;
        return;
      }
      flipBtn.disabled = false;
      doneBtn.disabled = false;
      if (cursor >= list.length) cursor = 0;
      if (cursor < 0) cursor = list.length - 1;
      const realIdx = list[cursor];
      const card = cards[realIdx];
      const isDone = mastered.has(realIdx);

      stageEl.classList.toggle("flipped", flipped);
      idxEl.textContent = `第 ${cursor + 1} / ${list.length} 张` + (isDone ? " · 已会" : "");
      sideEl.textContent = flipped ? "背面 · 答案" : "正面 · 提问";
      frontEl.textContent = card.front;
      backEl.textContent = card.back;
      backEl.classList.toggle("hidden", !flipped);
      flipBtn.textContent = flipped ? "翻回正面" : "翻面看答案";
      doneBtn.classList.toggle("active", isDone);
      doneBtn.textContent = isDone ? "已掌握" : "标为已会";
    }

    function resetDrill() {
      if (!drillBox) return;
      drillBox.classList.add("hidden");
      drillBox.innerHTML = "";
      if (aiBtn) aiBtn.classList.remove("active");
    }

    function toggleFlip() { if (!activeIndices().length) return; flipped = !flipped; renderCard(); }
    stageEl.addEventListener("click", toggleFlip);
    stageEl.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); toggleFlip(); } });
    flipBtn.addEventListener("click", toggleFlip);
    wrap.querySelector("[data-fc-prev]").addEventListener("click", () => { cursor--; flipped = false; resetDrill(); renderCard(); });
    wrap.querySelector("[data-fc-next]").addEventListener("click", () => { cursor++; flipped = false; resetDrill(); renderCard(); });
    filterBtn.addEventListener("click", () => { onlyTodo = !onlyTodo; cursor = 0; flipped = false; resetDrill(); renderCard(); });
    if (aiBtn && drillBox) {
      aiBtn.addEventListener("click", async () => {
        const list = activeIndices();
        if (!list.length) return;
        const card = cards[list[cursor]];
        aiBtn.disabled = true;
        aiBtn.classList.add("active");
        drillBox.classList.remove("hidden");
        drillBox.innerHTML = '<div class="fc-drill-loading">正在出实战变式题...</div>';
        try {
          const d = await window.SBoxAiAssist.drillFlashcard({ front: card.front, back: card.back, topic: ctx.topic || "" }, ctx.api);
          const e = ctx.esc || ((x) => String(x || ""));
          drillBox.innerHTML = `
            <div class="fc-drill-k">实战变式追问</div>
            <div class="fc-drill-q">${e(d.scenario_q)}</div>
            <div class="fc-drill-btns">
              ${d.hint ? '<button type="button" class="btn-subtle" data-dr-hint>提示</button>' : ""}
              <button type="button" class="btn-subtle" data-dr-ans>看参考思路</button>
            </div>
            <div class="fc-drill-ans hidden" data-dr-out></div>
          `;
          const outEl = drillBox.querySelector("[data-dr-out]");
          drillBox.querySelector("[data-dr-hint]")?.addEventListener("click", (ev) => {
            ev.currentTarget.disabled = true;
            outEl.classList.remove("hidden");
            outEl.innerHTML = `<div class="fc-drill-hint">提示：${e(d.hint)}</div>` + outEl.innerHTML;
          });
          drillBox.querySelector("[data-dr-ans]")?.addEventListener("click", (ev) => {
            ev.currentTarget.disabled = true;
            outEl.classList.remove("hidden");
            outEl.innerHTML += `<div class="fc-drill-ref">${e(d.answer)}</div>`;
          });
        } catch (_) {
          drillBox.innerHTML = '<div class="fc-drill-loading">出题失败，请稍后重试。</div>';
        } finally {
          aiBtn.disabled = false;
        }
      });
    }
    doneBtn.addEventListener("click", () => {
      const list = activeIndices();
      if (!list.length) return;
      const realIdx = list[cursor];
      if (mastered.has(realIdx)) mastered.delete(realIdx);
      else mastered.add(realIdx);
      saveMastered();
      if (onlyTodo && mastered.has(realIdx)) flipped = false;
      renderCard();
    });

    renderCard();
    return wrap;
  }

  function shortUrlLabel(rawUrl) {
    try {
      const u = new URL(rawUrl);
      const host = u.hostname.replace(/^www\./, "");
      const path = (u.pathname || "").replace(/\/$/, "");
      const full = host + (path && path !== "/" ? path : "");
      return full.length > 28 ? full.slice(0, 27) + "..." : full;
    } catch (_) {
      return rawUrl.length > 28 ? rawUrl.slice(0, 27) + "..." : rawUrl;
    }
  }

  function cleanArticleMarkdown(md) {
    const lines = String(md || "").replace(/\r\n/g, "\n").split("\n");
    let start = 0;
    while (start < lines.length && !lines[start].trim()) start++;
    if (start < lines.length && /^#\s+/.test(lines[start])) start++;
    while (start < lines.length && !lines[start].trim()) start++;
    if (start < lines.length && /^\*?\(上方/.test(lines[start].trim())) start++;
    return lines.slice(start).join("\n");
  }

  function inlineMd(text, esc) {
    const links = [];
    let raw = String(text || "").replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, (_, label, url) => {
      const idx = links.length;
      links.push(`<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(label)}</a>`);
      return `\u0000L${idx}\u0000`;
    });
    let s = esc(raw);
    s = s.replace(/`([^`]+)`/g, "<code>$1</code>");
    s = s.replace(/!\[\[([^\]|]+)(?:\|([^\]]+))?\]\]/g, "");
    s = s.replace(/\[\[([^\]|]+)(?:\|([^\]]+))?\]\]/g, (_, target, alias) => `<code>${alias || target}</code>`);
    s = s.replace(/(https?:\/\/[^\s<>"'，。、；：）】』]+)/g, (url) => {
      const clean = url.replace(/[.,;:!?)]+$/, "");
      const trail = url.slice(clean.length);
      return `<a class="link-chip" href="${clean}" target="_blank" rel="noopener noreferrer">${esc(shortUrlLabel(clean))}</a>${trail}`;
    });
    s = s.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/\*(?!\s)([^*]+?)(?!\s)\*/g, "<em>$1</em>");
    s = s.replace(/\u0000L(\d+)\u0000/g, (_, idx) => links[Number(idx)] || "");
    return s;
  }

  function renderMarkdown(md, esc) {
    const lines = String(md || "").replace(/\r\n/g, "\n").split("\n");
    const out = [];
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (!line.trim()) { i++; continue; }
      if (line.trim().startsWith("```")) {
        const buf = []; i++;
        while (i < lines.length && !lines[i].trim().startsWith("```")) { buf.push(lines[i]); i++; }
        i++; out.push(`<pre><code>${esc(buf.join("\n"))}</code></pre>`); continue;
      }
      if (/^---+$/.test(line.trim())) { out.push("<hr>"); i++; continue; }
      const hm = line.match(/^(#{1,4})\s+(.+)$/);
      if (hm) { out.push(`<h${Math.min(4, Math.max(2, hm[1].length))}>${inlineMd(hm[2], esc)}</h${Math.min(4, Math.max(2, hm[1].length))}>`); i++; continue; }
      if (line.trim().startsWith(">")) {
        const buf = [];
        while (i < lines.length && lines[i].trim().startsWith(">")) { buf.push(lines[i].replace(/^\s*>\s?/, "")); i++; }
        out.push(`<blockquote>${buf.map((x) => inlineMd(x, esc)).join("<br>")}</blockquote>`); continue;
      }
      if (line.includes("|") && i + 1 < lines.length && /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1])) {
        const parseRow = (r) => r.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
        const headers = parseRow(line); i += 2;
        const rows = [];
        while (i < lines.length && lines[i].includes("|") && lines[i].trim()) { rows.push(parseRow(lines[i])); i++; }
        out.push(`<div class="table-wrap"><table><thead><tr>${headers.map((h) => `<th>${inlineMd(h, esc)}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${inlineMd(c, esc)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`);
        continue;
      }
      if (/^\s*[-*]\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) { items.push(lines[i].replace(/^\s*[-*]\s+/, "")); i++; }
        out.push(`<ul>${items.map((x) => `<li>${inlineMd(x, esc)}</li>`).join("")}</ul>`); continue;
      }
      if (/^\s*\d+\.\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) { items.push(lines[i].replace(/^\s*\d+\.\s+/, "")); i++; }
        out.push(`<ol>${items.map((x) => `<li>${inlineMd(x, esc)}</li>`).join("")}</ol>`); continue;
      }
      const para = [];
      while (i < lines.length && lines[i].trim() && !/^(#{1,4}\s|```|---+$|\s*[-*]\s+|\s*\d+\.\s+|\s*>)/.test(lines[i])) { para.push(lines[i].trim()); i++; }
      out.push(`<p>${inlineMd(para.join(" "), esc)}</p>`);
    }
    return out.join("\n");
  }

  window.SBoxStudy = { buildQuizCard, buildFlashcardsCard, cleanArticleMarkdown, renderMarkdown };
})();
