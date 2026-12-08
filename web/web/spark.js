/* Inspiration Box Spark Studio: Horizontal Daily Strip, Plain-Language Collider, Blueprint, Link Ingest, Growing Clues & Scenario Capsules. */
(function () {
  const H = window.SBoxHelpers;
  const esc = (s) => H.esc(s);
  const ico = (n, sz) => H.icon(n, sz || 15);
  const URL_FIND_RE = /https?:\/\/[^\s<>"'\]\u3000-\uffff]+/i;
  const URL_TRAIL_RE = /[.,);:!?，。！？；：）］】》」』"']+$/;

  function extractUrlAndNote(raw) {
    const val = String(raw || "").trim();
    const m = val.match(URL_FIND_RE);
    if (!m) return { url: "", note: val };
    const url = m[0].replace(URL_TRAIL_RE, "");
    const note = (val.slice(0, m.index) + " " + val.slice(m.index + m[0].length)).replace(/\s+/g, " ").replace(/^[\s\-—:：|]+|[\s\-—:：|]+$/g, "");
    return { url, note };
  }

  function itemUrl(it) {
    if (!it) return "";
    if (it.url) return String(it.url).trim();
    return extractUrlAndNote(it.text || "").url;
  }

  function needsReparse(it) {
    const u = itemUrl(it);
    if (!u || it.ingest_status === "parsing") return false;
    if (it.ingest_status === "failed") return true;
    if (it.digested || it.queued_heavy) return false;
    const rem = String(it.text || "").replace(/https?:\/\/\S+/gi, "").replace(/[\s\-—:：|\[\]【】]/g, "");
    return rem.length < 4 || /链接已收藏|暂时未能抓到正文/.test(String(it.text || ""));
  }

  async function apiWithTimeout(path, opts, ms) {
    const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    const timer = ctrl ? setTimeout(() => ctrl.abort(), ms || 30000) : null;
    try {
      const merged = ctrl ? Object.assign({ signal: ctrl.signal }, opts || {}) : (opts || {});
      return await st.api(path, merged);
    } catch (err) {
      if (err && err.name === "AbortError") throw new Error("解析超时，请重试");
      throw err;
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  async function postJson(path, body, ms) {
    const opts = { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
    const r = ms ? await apiWithTimeout(path, opts, ms) : await st.api(path, opts);
    return { r, j: await r.json() };
  }

  function fmtChars(n) {
    const num = Number(n || 0);
    return !num ? "" : (num >= 1000 ? `${(num / 1000).toFixed(1)}k字` : `${num}字`);
  }

  const st = {
    isGuest: false, daily: null, dailyRefresh: 0, mode: "serendipity", collision: null, ignited: null, anchorRun: null,
    inbox: [], inboxLoaded: false, clipCache: {}, pollTimer: null, pollCount: 0, capsules: null, clipAudio: null, clipBtn: null,
    api: null, onOpenDetail: null, onGoSpark: null, onToast: null, onInboxCount: null,
  };

  function configure(opts) { Object.assign(st, opts || {}); }
  function updateInboxBadge(n) { if (typeof st.onInboxCount === "function") st.onInboxCount(n); }

  let sharedClipAudio = null;
  function stopClipAudio() {
    if (sharedClipAudio) { try { sharedClipAudio.pause(); sharedClipAudio.currentTime = 0; } catch (_) {} }
    if (st.clipBtn) { st.clipBtn.classList.remove("playing"); st.clipBtn = null; }
  }

  function inboxSig(list) {
    if (!Array.isArray(list)) return "";
    return list.map((x) => `${x.id}:${x.ingest_status || ""}:${x.clip_chars || 0}:${(x.new_clues || []).length}:${x.blueprint ? 1 : 0}`).join("|");
  }

  async function fetchInbox(force) {
    if (st.inboxLoaded && !force) return st.inbox;
    try {
      const r = await st.api("api/spark/inbox");
      const j = await r.json();
      if (r.ok && Array.isArray(j.items)) {
        st.inbox = j.items;
        st.inboxLoaded = true;
        updateInboxBadge(st.inbox.length);
        if (window.SBoxCache) window.SBoxCache.saveSub("inbox", st.inbox);
      }
    } catch (_) {}
    return st.inbox;
  }

  async function saveOrIngest(rawInput, extra) {
    const val = String(rawInput || "").trim();
    if (!val) throw new Error("empty");
    const parsed = extractUrlAndNote(val);
    if (parsed.url) {
      const { r, j } = await postJson("api/spark/ingest", { url: parsed.url, note: parsed.note }, 30000);
      if (!r.ok || !j.ok) throw new Error(j.error || "ingest_failed");
      st.inbox = [j.item, ...st.inbox.filter((x) => x.id !== j.item.id)];
      st.inboxLoaded = true;
      updateInboxBadge(st.inbox.length);
      return {
        item: j.item, isLink: true, duplicate: Boolean(j.duplicate),
        digested: Boolean(j.digested), queuedHeavy: Boolean(j.queued_heavy),
        parsing: Boolean(j.parsing), ingestError: String(j.ingest_error || ""), message: String(j.message || ""),
      };
    }
    const { r, j } = await postJson("api/spark/inbox", Object.assign({ text: val, tag: "随手记" }, extra || {}), 20000);
    if (!r.ok || !j.ok) throw new Error(j.error || "save_failed");
    st.inbox = [j.item, ...st.inbox.filter((x) => x.id !== j.item.id)];
    st.inboxLoaded = true;
    updateInboxBadge(st.inbox.length);
    return { item: j.item, isLink: false, duplicate: Boolean(j.duplicate) };
  }

  async function reingestSpark(id, url) {
    const { r, j } = await postJson("api/spark/ingest", { url, spark_id: id, force: true }, 30000);
    if (!r.ok || !j.ok) throw new Error(j.error || "解析失败，请重试");
    if (j.item) {
      delete st.clipCache[id];
      st.inbox = st.inbox.map((x) => (x.id === id ? j.item : x));
      updateInboxBadge(st.inbox.length);
    }
    return j;
  }

  async function removeSparkItem(id) {
    const { r, j } = await postJson("api/spark/inbox/delete", { id });
    if (r.ok && j.ok) {
      st.inbox = st.inbox.filter((x) => x.id !== id);
      updateInboxBadge(st.inbox.length);
    }
    return j;
  }

  function renderBlueprintHtml(bp) {
    if (!bp || !bp.title) return "";
    const refs = Array.isArray(bp.refs) && bp.refs.length
      ? `<div class="bp-row"><b>${st.isGuest ? "关联往期" : "借用老笔记"}</b>${bp.refs.map((x) => `《${esc(x.title)}》`).join("、")}</div>` : "";
    return `<div class="bp-card"><div class="bp-head"><span class="bp-title">${esc(bp.title)}</span><button type="button" class="idea-save-btn" data-copy-bp="${esc(bp.build_prompt || "")}">${ico("ext", 11)} 复制给 AI 开干</button></div><div class="bp-row"><b>谁会买单</b>${esc(bp.who_pays)}</div><div class="bp-row"><b>最简只做 2 件事</b><ol class="bp-list">${(bp.mvp_two || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ol></div><div class="bp-row"><b>今晚先干这步</b>${esc(bp.first_step)}</div><div class="bp-row"><b>小心这个坑</b>${esc(bp.pitfall)}</div>${refs}</div>`;
  }

  function bindCopyBp(root) {
    root.querySelectorAll("[data-copy-bp]").forEach((btn) => {
      if (btn.dataset.boundCopy) return;
      btn.dataset.boundCopy = "1";
      btn.addEventListener("click", async () => {
        try { await H.copyText(btn.dataset.copyBp || ""); if (st.onToast) st.onToast("已复制动手方案，直接发给 AI 就能出原型"); }
        catch (_) { if (st.onToast) st.onToast("复制失败"); }
      });
    });
  }

  async function requestBlueprint(slotEl, payload) {
    if (!slotEl || !st.api) return;
    slotEl.innerHTML = '<div class="skeleton-block" style="height:82px;margin-top:8px;"></div>';
    try {
      const { r, j } = await postJson("api/spark/blueprint", payload);
      if (!r.ok || !j.ok) throw new Error(j.error || "生成方案失败，请重试。");
      slotEl.innerHTML = renderBlueprintHtml(j);
      bindCopyBp(slotEl);
      if (payload.spark_id) {
        const target = st.inbox.find((x) => x.id === payload.spark_id);
        if (target) target.blueprint = j;
      }
    } catch (err) {
      const msg = err && err.message && err.message.length < 40 && err.message !== "fail" ? err.message : "生成方案失败，请重试。";
      slotEl.innerHTML = `<div class="empty-box" style="padding:10px;margin-top:8px;">${esc(msg)}</div>`;
    }
  }

  /* 1. Compact Horizontal Home Daily Strip */
  function seedDaily(d) { if (d) st.daily = d; }
  function renderDailyDom(container, d) {
    if (!d) { container.innerHTML = ""; return; }
    const col = d.collision;
    const isl = d.island;
    container.dataset.sparkBound = "1";
    container.innerHTML = H.buildDailyStripHtml ? H.buildDailyStripHtml(d) : "";
    container.querySelector("[data-daily-shuffle]")?.addEventListener("click", () => mountDailyStrip(container, true));
    container.querySelectorAll("[data-daily-act]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const act = btn.dataset.dailyAct;
        if (act === "inbox") { openCaptureSheet(); return; }
        if (act === "collide" && col) {
          st.collision = col; st.ignited = null; st.anchorRun = null;
          if (st.onGoSpark) st.onGoSpark({ autoIgnite: true });
          return;
        }
        if (act === "island") {
          st.mode = "island"; st.collision = null; st.ignited = null; st.anchorRun = null;
          if (st.onGoSpark) st.onGoSpark({ reload: true });
        }
      });
    });
  }
  async function mountDailyStrip(container, forceRefresh) {
    if (!container || !st.api) return;
    if (forceRefresh) st.dailyRefresh += 1;
    if (!st.daily && !forceRefresh && window.SBoxCache) {
      const saved = await window.SBoxCache.getSub("daily");
      if (saved) { st.daily = saved; renderDailyDom(container, saved); }
    }
    if (!st.daily || forceRefresh) {
      try {
        const r = await st.api(`api/spark/daily?refresh=${st.dailyRefresh}`);
        const j = await r.json();
        if (r.ok && j.ok) {
          st.daily = j;
          updateInboxBadge(j.inbox_count || 0);
          if (window.SBoxCache) window.SBoxCache.saveSub("daily", j);
        }
      } catch (_) {
        if (!st.daily) container.innerHTML = "";
        return;
      }
    }
    renderDailyDom(container, st.daily);
  }

  /* 2. Spark Lab Tab (Plain-Language Collider + Blueprint + Growing Inbox + Link Ingest) */
  function renderCard(card, label) {
    if (!card) return "";
    const openBtn = card.run_number
      ? `<button type="button" class="col-link" data-col-run="${card.run_number}">打开第 ${card.run_number} 期 ${ico("arrow", 12)}</button>`
      : "";
    const srcTag = card.run_number
      ? `第 ${card.run_number} 期`
      : (card.group === "external" ? "外部资料" : (card.group === "box" ? "灵感盒" : "老笔记"));
    return `
      <article class="col-card">
        <div class="col-meta">
          <span class="col-badge">${esc(label)} · ${esc(card.media_label || "笔记")}</span>
          <span>${esc(srcTag)}</span>
        </div>
        <h3 class="col-title">${esc(card.title)}</h3>
        <p class="col-snip">${esc(card.snippet || "")}</p>
        ${openBtn}
      </article>
    `;
  }

  function renderIdeasHtml(ignited) {
    if (!ignited || !Array.isArray(ignited.sparks)) return "";
    return `
      <div class="ignite-box">
        ${ignited.hook ? `<div class="ignite-hook">${esc(ignited.hook)}</div>` : ""}
        <div class="spark-ideas">
          ${ignited.sparks.map((sp, i) => `
            <div class="idea-card">
              <div class="idea-top">
                <span class="idea-tag">${esc(sp.tag)}</span>
                <span style="display:inline-flex;gap:5px;">
                  <button type="button" class="idea-save-btn" data-bp-idea="${i}">${ico("bolt", 11)} 写成动手方案</button>
                  ${st.isGuest ? "" : `<button type="button" class="idea-save-btn" data-save-idea="${i}">${ico("plus", 11)} 记下来</button>`}
                </span>
              </div>
              <div class="idea-title">${esc(sp.title)}</div>
              <p class="idea-body">${esc(sp.body)}</p>
              <div data-bp-slot="idea-${i}"></div>
            </div>
          `).join("")}
        </div>
      </div>
    `;
  }

  function renderInboxListHtml() {
    if (!st.inbox.length) {
      return '<div class="empty-box" style="padding:18px 12px;">还没有随手记。写一句念头或贴条链接，马上帮你翻出以前记过的老笔记。</div>';
    }
    return `
      <div class="inbox-list">
        ${st.inbox.slice(0, 30).map((it) => {
          const u = itemUrl(it);
          const isParsing = it.ingest_status === "parsing";
          const canReparse = needsReparse(it);
          return `
          <article class="inbox-item" data-spark-id="${esc(it.id)}">
            <div class="inbox-head">
              <span><span class="col-badge">${esc(it.tag || "随手记")}</span>${isParsing ? ' · <span>解析中...</span>' : ""}${it.source_run ? ` · 第 ${it.source_run} 期` : ""}</span>
              <span style="display:inline-flex;align-items:center;gap:6px;">
                <span class="mono">${esc((it.created_at || "").slice(5, 16).replace("T", " "))}</span>
                <button type="button" class="daily-ico-btn inbox-del-btn" data-del-spark="${esc(it.id)}" title="删除" aria-label="删除">${ico("trash", 15)}</button>
              </span>
            </div>
            <p class="inbox-text">${esc(it.text)}</p>
            ${u ? `<div style="margin:-4px 0 7px;font-size:12px;"><a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(u.slice(0, 56))}${u.length > 56 ? "..." : ""}</a></div>` : ""}
            ${Array.isArray(it.takeaways) && it.takeaways.length ? `<ul class="takeaway-ul">${it.takeaways.map((t) => `<li>${esc(t)}</li>`).join("")}</ul>` : ""}
            <div class="inbox-actions">
              ${it.clip_chars > 0 ? `<button type="button" class="idea-save-btn" data-clip-spark="${esc(it.id)}">${ico("book", 11)} 全文 ${esc(fmtChars(it.clip_chars))}</button>` : ""}
              ${canReparse ? `<button type="button" class="idea-save-btn" data-reingest-spark="${esc(it.id)}" data-reingest-url="${esc(u)}">${ico("refresh", 11)} 重新解析</button>` : ""}
              <button type="button" class="idea-save-btn" data-bp-spark="${esc(it.id)}"${isParsing ? " disabled" : ""}>${ico("bolt", 11)} ${it.blueprint ? "刷新动手方案" : "写成动手方案"}</button>
              <button type="button" class="idea-save-btn" data-grow-spark="${esc(it.id)}"${isParsing ? " disabled" : ""}>${ico("shuffle", 11)} 找新线索</button>
            </div>
            <div data-clip-slot="${esc(it.id)}"></div>
            <div data-bp-spark-slot="${esc(it.id)}">${it.blueprint ? renderBlueprintHtml(it.blueprint) : ""}</div>
            ${Array.isArray(it.new_clues) && it.new_clues.length ? `
              <div class="clue-box">
                <div class="clue-head">有新线索撞上来了</div>
                ${it.new_clues.map((c) => `
                  <div class="clue-item">
                    ${c.run_number
                      ? `<button type="button" class="clue-link" data-col-run="${c.run_number}">第 ${c.run_number} 期 · ${esc(c.title)}</button>`
                      : `<span>${esc(c.title)} · ${esc(c.media_label || "笔记")}</span>`}
                    <span class="echo-pct mono">${c.relevance_pct || 0}%</span>
                  </div>
                `).join("")}
              </div>` : ""}
            ${Array.isArray(it.echoes) && it.echoes.length ? `
              <div class="echo-list">
                ${it.echoes.map((e) => `
                  <div class="echo-chip">
                    <span><b>${esc(e.title)}</b> · ${esc(e.media_label || "笔记")}</span>
                    <span class="echo-pct mono">${e.relevance_pct || 0}%</span>
                  </div>
                `).join("")}
              </div>` : ""}
          </article>`;
        }).join("")}
      </div>
    `;
  }

  async function loadCollision(container, opts) {
    const o = opts || {};
    const q = new URLSearchParams({ mode: st.mode, seed: String(Date.now() & 0x7FFFFFFF) });
    if (st.anchorRun) q.set("run", String(st.anchorRun));
    const stage = container.querySelector("#collide-stage");
    if (stage) stage.innerHTML = '<div class="skeleton-block" style="height:160px;"></div>';
    try {
      const r = await st.api(`api/spark/collide?${q.toString()}`);
      const j = await r.json();
      if (r.ok && j.ok) {
        st.collision = j;
        st.ignited = null;
      }
    } catch (_) {}
    renderSparkInner(container);
    if (o.autoIgnite && st.collision) await runIgniteCollision(container, false);
  }

  async function runIgniteCollision(container, force) {
    if (!st.collision) return;
    const btn = container.querySelector("#ignite-btn");
    const out = container.querySelector("#ignite-out");
    if (btn) { btn.disabled = true; btn.innerHTML = `${ico("collide", 14)} 正在凑点子...`; }
    if (out) out.innerHTML = '<div class="ignite-box"><div class="skeleton-block" style="height:90px;"></div></div>';
    try {
      const { r, j } = await postJson("api/spark/ignite", {
        kind: "collide", card_a: st.collision.card_a, card_b: st.collision.card_b, force: Boolean(force),
      });
      if (r.ok && j.ok) st.ignited = j;
      else if (st.onToast) st.onToast(j.error || "没撞出来，再点一次试试");
    } catch (_) {
      if (st.onToast) st.onToast("没撞出来，再点一次试试");
    }
    renderSparkInner(container);
  }

  function renderSparkInner(container) {
    const modes = [
      ["serendipity", "随便撞"],
      ["crossmedia", "图文文档"],
      ["island", "老笔记"],
      ["starred", "我喜欢的"],
    ];
    const c = st.collision;
    const anchorBadge = st.anchorRun
      ? `<button type="button" class="idea-save-btn" id="clear-anchor-btn">围绕第 ${st.anchorRun} 期 ${ico("trash", 11)}</button>`
      : "";
    const modeBarHtml = st.isGuest
      ? '<span class="spark-guest-badge">跨期灵感碰撞</span>'
      : `<div class="spark-modes" role="tablist">${modes.map(([k, lbl]) => `<button type="button" class="spark-mode-btn ${st.mode === k ? "active" : ""}" data-spark-mode="${k}">${lbl}</button>`).join("")}</div>`;
    const inboxSectionHtml = st.isGuest ? "" : `
      <section class="spark-panel" aria-label="随手记与新线索">
        <div class="daily-head">
          <div class="daily-title">${ico("plus", 14)} 随手记 & 外链笔记 <span class="mono" style="color:var(--ink-muted);">${st.inbox.length}</span></div>
        </div>
        <form id="inline-inbox-form" class="inbox-form">
          <input id="inline-inbox-input" type="text" maxlength="600" placeholder="写一句想法，或贴条文章/论文链接...">
          <button type="submit" class="btn-primary" aria-label="记下来">${ico("arrow", 15)}</button>
        </form>
        <div id="inbox-list-slot">${renderInboxListHtml()}</div>
      </section>
    `;

    container.innerHTML = `
      <section class="spark-panel" aria-label="灵感对撞">
        <div class="spark-bar">
          ${modeBarHtml}
          ${anchorBadge ? `<div style="display:inline-flex;align-items:center;gap:6px;">${anchorBadge}</div>` : ""}
        </div>
        <div id="collide-stage">
          ${c ? `
            <div class="collide-pair">
              ${renderCard(c.card_a, st.isGuest ? "灵感 A" : "笔记 A")}
              <div class="col-mid"><span class="col-mid-pill">${ico("collide", 13)} <span class="mono">${c.similarity_pct}%</span></span></div>
              ${renderCard(c.card_b, st.isGuest ? "灵感 B" : "笔记 B")}
            </div>
            <div class="spark-cta-row">
              <button type="button" class="btn-primary" id="ignite-btn">${ico("collide", 15)} ${st.ignited ? "换批新点子" : "聊聊能撞出啥"}</button>
              <button type="button" class="btn-subtle" id="roll-collide-2">${ico("shuffle", 14)} 换一组</button>
            </div>
            <div id="ignite-out">${renderIdeasHtml(st.ignited)}</div>
          ` : `<div class="empty-box" style="padding:20px;">${st.isGuest ? "正在挑两期不同方向的内容撞撞看..." : "正在挑两张看着不搭边但挺有意思的笔记..."}</div>`}
        </div>
      </section>
      ${inboxSectionHtml}
    `;

    container.querySelectorAll("[data-spark-mode]").forEach((btn) => {
      btn.addEventListener("click", () => { st.mode = btn.dataset.sparkMode; st.anchorRun = null; loadCollision(container); });
    });
    container.querySelector("#clear-anchor-btn")?.addEventListener("click", () => { st.anchorRun = null; loadCollision(container); });
    container.querySelector("#roll-collide-btn")?.addEventListener("click", () => loadCollision(container));
    container.querySelector("#roll-collide-2")?.addEventListener("click", () => loadCollision(container));
    container.querySelector("#ignite-btn")?.addEventListener("click", () => runIgniteCollision(container, Boolean(st.ignited)));

    container.querySelectorAll("[data-col-run]").forEach((btn) => {
      btn.addEventListener("click", () => { if (st.onOpenDetail) st.onOpenDetail(Number(btn.dataset.colRun)); });
    });

    container.querySelectorAll("[data-bp-idea]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const i = Number(btn.dataset.bpIdea);
        const sp = st.ignited && st.ignited.sparks && st.ignited.sparks[i];
        if (!sp) return;
        const slot = container.querySelector(`[data-bp-slot="idea-${i}"]`);
        btn.disabled = true;
        await requestBlueprint(slot, { text: `【${sp.title}】${sp.body}`, tag: sp.tag || "点子", source_run: (c && c.card_a && c.card_a.run_number) || null });
        btn.disabled = false;
      });
    });

    container.querySelectorAll("[data-save-idea]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const idx = Number(btn.dataset.saveIdea);
        const sp = st.ignited && st.ignited.sparks && st.ignited.sparks[idx];
        if (!sp || btn.classList.contains("saved")) return;
        btn.disabled = true;
        try {
          await saveOrIngest(`【${sp.title}】${sp.body}`, {
            tag: sp.tag || "撞出的点子",
            source_run: (c && c.card_a && c.card_a.run_number) || null,
            pair_titles: c ? [c.card_a.title, c.card_b.title] : [],
          });
          btn.classList.add("saved");
          btn.innerHTML = `${ico("spark", 11)} 已记下`;
          const listSlot = container.querySelector("#inbox-list-slot");
          if (listSlot) { listSlot.innerHTML = renderInboxListHtml(); bindInboxActions(container); }
          if (st.onToast) st.onToast("已记下，顺手帮你翻了相关老笔记");
        } catch (_) {
          if (st.onToast) st.onToast("保存失败");
        } finally { btn.disabled = false; }
      });
    });

    const form = container.querySelector("#inline-inbox-form");
    form?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const inp = container.querySelector("#inline-inbox-input");
      const val = (inp && inp.value || "").trim();
      if (!val) return;
      inp.disabled = true;
      const isUrl = Boolean(extractUrlAndNote(val).url);
      if (isUrl && st.onToast) st.onToast("正在解析链接正文...");
      try {
        const res = await saveOrIngest(val);
        inp.value = "";
        renderSparkInner(container);
        if (st.onToast) {
          st.onToast(res.isLink
            ? (res.duplicate ? "这条已在队列里，无需重复添加"
              : (res.ingestError || (res.queuedHeavy ? "长音频或文档已收进待拆清单" : (res.parsing ? "已收进队列，正在后台解析" : "已帮你嚼碎并翻出相关老笔记"))))
            : `已记下 · 翻出 ${(res.item.echoes || []).length} 条老笔记`);
        }
      } catch (err) {
        if (st.onToast) st.onToast(err.message && err.message.length < 36 ? err.message : "保存失败，请重试");
      } finally { if (inp) inp.disabled = false; }
    });

    bindInboxActions(container);
    scheduleParsingPoll(container);
  }

  function scheduleParsingPoll(container) {
    if (st.pollTimer) { clearTimeout(st.pollTimer); st.pollTimer = null; }
    const hasParsing = st.inbox.some((x) => x && x.ingest_status === "parsing");
    if (!hasParsing || st.pollCount >= 5) {
      if (!hasParsing) st.pollCount = 0;
      return;
    }
    st.pollTimer = setTimeout(async () => {
      if (document.hidden) {
        const resume = () => { if (!document.hidden) { document.removeEventListener("visibilitychange", resume); scheduleParsingPoll(container); } };
        document.addEventListener("visibilitychange", resume);
        return;
      }
      st.pollCount += 1;
      const beforeSig = inboxSig(st.inbox);
      await fetchInbox(true);
      const slot = container && container.querySelector("#inbox-list-slot");
      if (slot && document.body.contains(slot)) {
        if (inboxSig(st.inbox) !== beforeSig) {
          slot.innerHTML = renderInboxListHtml();
          bindInboxActions(container);
        }
        scheduleParsingPoll(container);
      }
    }, 3000);
  }

  function bindInboxActions(container) {
    bindCopyBp(container);
    container.querySelectorAll("[data-col-run]").forEach((btn) => {
      if (btn.dataset.boundRun) return;
      btn.dataset.boundRun = "1";
      btn.addEventListener("click", () => { if (st.onOpenDetail) st.onOpenDetail(Number(btn.dataset.colRun)); });
    });
    container.querySelectorAll("[data-clip-spark]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const sid = btn.dataset.clipSpark;
        const slot = container.querySelector(`[data-clip-slot="${sid}"]`);
        if (!sid || !slot) return;
        if (slot.dataset.open === "1") {
          slot.innerHTML = "";
          slot.dataset.open = "0";
          btn.classList.remove("saved");
          return;
        }
        btn.disabled = true;
        slot.innerHTML = '<div class="skeleton-block" style="height:72px;margin-top:8px;"></div>';
        try {
          let clip = st.clipCache[sid];
          if (!clip) {
            const r = await apiWithTimeout(`api/spark/clip?id=${encodeURIComponent(sid)}`, {}, 15000);
            const j = await r.json();
            if (!r.ok || !j.ok) throw new Error(j.error || "读取全文失败");
            clip = j;
            st.clipCache[sid] = clip;
          }
          slot.dataset.open = "1";
          btn.classList.add("saved");
          slot.innerHTML = `
            <div class="clip-drawer">
              <div class="clip-drawer-head">
                <span class="mono">全文存档 · ${esc(fmtChars(clip.chars))}</span>
                <button type="button" class="idea-save-btn clip-copy-btn" data-copy-clip="${esc(sid)}">${ico("ext", 11)} 复制全文</button>
              </div>
              <div class="clip-drawer-body">${esc(clip.content || "")}</div>
            </div>
          `;
          slot.querySelector("[data-copy-clip]")?.addEventListener("click", async () => {
            try {
              await H.copyText(clip.content || "");
              if (st.onToast) st.onToast("已复制完整原文");
            } catch (_) {
              if (st.onToast) st.onToast("复制失败");
            }
          });
        } catch (err) {
          slot.innerHTML = `<div class="empty-box" style="padding:10px;margin-top:8px;">${esc(err.message || "读取全文失败")}</div>`;
        } finally { btn.disabled = false; }
      });
    });
    container.querySelectorAll("[data-reingest-spark]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const sid = btn.dataset.reingestSpark;
        const u = btn.dataset.reingestUrl;
        if (!sid || !u) return;
        btn.disabled = true;
        btn.innerHTML = `${ico("refresh", 11)} 解析中...`;
        try {
          const j = await reingestSpark(sid, u);
          renderSparkInner(container);
          if (st.onToast) st.onToast(j.ingest_error || "已重新解析并刷新关联笔记");
        } catch (err) {
          btn.disabled = false;
          btn.innerHTML = `${ico("refresh", 11)} 重新解析`;
          if (st.onToast) st.onToast(err.message && err.message.length < 36 ? err.message : "解析失败，请重试");
        }
      });
    });
    container.querySelectorAll("[data-del-spark]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await removeSparkItem(btn.dataset.delSpark);
        renderSparkInner(container);
        if (st.onToast) st.onToast("已删掉");
      });
    });
    container.querySelectorAll("[data-bp-spark]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const sid = btn.dataset.bpSpark;
        const item = st.inbox.find((x) => x.id === sid);
        if (!item) return;
        const slot = container.querySelector(`[data-bp-spark-slot="${sid}"]`);
        btn.disabled = true;
        await requestBlueprint(slot, { text: item.text, tag: item.tag, source_run: item.source_run || null, spark_id: sid, force: Boolean(item.blueprint) });
        btn.disabled = false;
      });
    });
    container.querySelectorAll("[data-grow-spark]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const sid = btn.dataset.growSpark;
        btn.disabled = true;
        try {
          const { r, j } = await postJson("api/spark/grow", { id: sid });
          if (r.ok && j.ok && j.item) {
            st.inbox = st.inbox.map((x) => (x.id === sid ? j.item : x));
            renderSparkInner(container);
            if (st.onToast) st.onToast(j.new_clues_found ? `撞出 ${j.new_clues_found} 条新线索` : "暂时没撞出更新的线索");
          }
        } catch (_) {
          if (st.onToast) st.onToast("查找失败");
        } finally { btn.disabled = false; }
      });
    });
  }

  async function mountSparkView(container, opts) {
    const o = opts || {};
    if (o.mode) { st.mode = o.mode; st.collision = null; st.ignited = null; st.anchorRun = null; }
    if (o.fromDaily && st.daily && st.daily.collision) { st.collision = st.daily.collision; st.ignited = null; st.anchorRun = null; }
    if (!st.isGuest && !st.inboxLoaded && window.SBoxCache) {
      const cachedInbox = await window.SBoxCache.getSub("inbox");
      if (Array.isArray(cachedInbox) && cachedInbox.length) {
        st.inbox = cachedInbox;
        updateInboxBadge(st.inbox.length);
      }
    }
    // Render immediately (0ms tab switch) and revalidate inbox in background
    renderSparkInner(container);
    if (!st.isGuest) {
      const prevSig = inboxSig(st.inbox);
      fetchInbox(true).then(() => {
        if (inboxSig(st.inbox) === prevSig) return;
        const slot = container && container.querySelector("#inbox-list-slot");
        if (slot && document.body.contains(slot)) {
          slot.innerHTML = renderInboxListHtml();
          bindInboxActions(container);
          scheduleParsingPoll(container);
        }
      });
    }
    if (o.anchorRun) {
      st.anchorRun = Number(o.anchorRun);
      await loadCollision(container, { autoIgnite: Boolean(o.autoIgnite) });
      return;
    }
    if (!st.collision || o.reload) {
      await loadCollision(container, { autoIgnite: Boolean(o.autoIgnite) });
    } else if (o.autoIgnite && !st.ignited) {
      await runIgniteCollision(container, false);
    }
  }

  /* 3. Detail Page 3-Angle Challenge Bar */
  function mountDetailChallenge(mountEl, item) {
    if (!mountEl || !item || !st.api) return;
    const sec = document.createElement("section");
    sec.className = "challenge-card";
    sec.innerHTML = `
      <div class="daily-head" style="margin-bottom:9px;">
        <div class="daily-title">${ico("bolt", 14)} 换个角度想想</div>
      </div>
      <div class="challenge-chips">
        <button type="button" class="chg-btn" data-angle="devil">${ico("bolt", 13)} 唱唱反调</button>
        <button type="button" class="chg-btn" data-angle="flip10x">${ico("collide", 13)} 换个场景用</button>
        <button type="button" class="chg-btn" data-angle="bet30m">${ico("target", 13)} 今晚就能试</button>
        <button type="button" class="chg-btn" data-angle="collide-run">${ico("shuffle", 13)} 拿这期去碰碰</button>
      </div>
      <div class="chg-out hidden"></div>
    `;
    mountEl.appendChild(sec);

    const out = sec.querySelector(".chg-out");
    sec.querySelectorAll(".chg-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const angle = btn.dataset.angle;
        if (angle === "collide-run") {
          st.anchorRun = item.run_number;
          st.collision = null;
          st.ignited = null;
          if (st.onGoSpark) st.onGoSpark({ anchorRun: item.run_number, autoIgnite: true });
          return;
        }
        sec.querySelectorAll(".chg-btn").forEach((b) => b.classList.toggle("active", b === btn));
        out.classList.remove("hidden");
        out.innerHTML = '<div class="skeleton-block" style="height:68px;"></div>';
        try {
          const { r, j } = await postJson("api/spark/ignite", { kind: "challenge", run_number: item.run_number, angle });
          if (!r.ok || !j.ok) throw new Error(j.error || "没想出来，请再试一次。");
          out.innerHTML = `
            <div class="spark-ideas">
              ${(j.points || []).map((p, idx) => `
                <div class="idea-card">
                  <div class="idea-top">
                    <span class="idea-tag">${esc(p.tag)}</span>
                    <span style="display:inline-flex;gap:5px;">
                      <button type="button" class="idea-save-btn" data-chg-bp="${idx}">${ico("bolt", 11)} 动手方案</button>
                      ${st.isGuest ? "" : `<button type="button" class="idea-save-btn" data-chg-save="${idx}">${ico("plus", 11)} 记下来</button>`}
                    </span>
                  </div>
                  <div class="idea-title">${esc(p.title)}</div>
                  <p class="idea-body">${esc(p.body)}</p>
                  <div data-chg-bp-slot="${idx}"></div>
                </div>
              `).join("")}
            </div>
          `;
          out.querySelectorAll("[data-chg-bp]").forEach((bBtn) => {
            bBtn.addEventListener("click", async () => {
              const idx = Number(bBtn.dataset.chgBp);
              const p = j.points[idx];
              if (!p) return;
              bBtn.disabled = true;
              await requestBlueprint(out.querySelector(`[data-chg-bp-slot="${idx}"]`), { text: `【${p.title}】${p.body}`, tag: p.tag, source_run: item.run_number });
              bBtn.disabled = false;
            });
          });
          out.querySelectorAll("[data-chg-save]").forEach((sbtn) => {
            sbtn.addEventListener("click", async () => {
              const p = j.points[Number(sbtn.dataset.chgSave)];
              if (!p || sbtn.classList.contains("saved")) return;
              sbtn.disabled = true;
              try {
                await saveOrIngest(`【${p.title}】${p.body}`, { tag: p.tag, source_run: item.run_number });
                sbtn.classList.add("saved");
                sbtn.innerHTML = `${ico("spark", 11)} 已记下`;
                if (st.onToast) st.onToast("已记到随手记里");
              } catch (_) {
                if (st.onToast) st.onToast("保存失败");
              } finally { sbtn.disabled = false; }
            });
          });
        } catch (err) {
          const msg = err && err.message && err.message.length < 40 && err.message !== "fail" ? err.message : "没想出来，请再试一次。";
          out.innerHTML = `<div class="empty-box" style="padding:12px;">${esc(msg)}</div>`;
        }
      });
    });
  }

  /* 4. 4 Scenario Emergency Capsules */
  async function mountCapsules(container) {
    if (!container || !st.api) return;
    stopClipAudio();
    if (!st.capsules && window.SBoxCache) {
      const saved = await window.SBoxCache.getSub("capsules");
      if (Array.isArray(saved) && saved.length) st.capsules = saved;
    }
    if (!st.capsules) {
      container.innerHTML = '<div class="skeleton-block" style="height:180px;"></div>';
      try {
        const r = await st.api("api/spark/capsules");
        const j = await r.json();
        if (r.ok && j.ok && Array.isArray(j.capsules)) {
          st.capsules = j.capsules;
          if (window.SBoxCache) window.SBoxCache.saveSub("capsules", st.capsules);
        }
      } catch (_) {}
    } else {
      st.api("api/spark/capsules").then((r) => r.ok ? r.json() : null).then((j) => {
        if (j && j.ok && Array.isArray(j.capsules)) {
          st.capsules = j.capsules;
          if (window.SBoxCache) window.SBoxCache.saveSub("capsules", st.capsules);
        }
      }).catch(() => {});
    }
    const caps = st.capsules || [];
    if (!caps.length) {
      container.innerHTML = '<div class="empty-box">场景胶囊整理中，稍后再看。</div>';
      return;
    }
    container.innerHTML = `
      <div class="cap-grid">
        ${caps.map((cap) => `
          <section class="cap-card">
            <div class="cap-head">
              <div>
                <h2 class="cap-title">${esc(cap.title)}</h2>
                <p class="cap-sub">${esc(cap.subtitle)}</p>
              </div>
              <span class="col-badge mono">${cap.count} 期</span>
            </div>
            ${cap.checklist && cap.checklist.length ? `
              <div>
                <div class="cap-sec-lbl">抄作业清单</div>
                <ul class="cap-checks">${cap.checklist.slice(0, 4).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
              </div>` : ""}
            ${cap.clips && cap.clips.length ? `
              <div>
                <div class="cap-sec-lbl">30 秒金句速听</div>
                <div class="cap-clips">
                  ${cap.clips.map((cl) => `
                    <button type="button" class="cap-clip-btn" data-cap-clip="${esc(cl.file)}">
                      <span>${ico("play", 12)} 第 ${cl.run_number} 期 · ${esc(cl.title)}</span>
                      <span class="mono">${cl.duration_sec}s</span>
                    </button>
                  `).join("")}
                </div>
              </div>` : ""}
            ${cap.cheat_sheet && cap.cheat_sheet.length ? `
              <div>
                <div class="cap-sec-lbl">相关干货</div>
                <div class="cap-cheat">
                  ${cap.cheat_sheet.slice(0, 3).map((ep) => `
                    <button type="button" class="cap-ep" data-cap-run="${ep.run_number}">
                      <span class="cap-ep-t">第 ${ep.run_number} 期 · ${esc(ep.title)}</span>
                      <span class="cap-ep-s">${esc(ep.takeaway)}</span>
                    </button>
                  `).join("")}
                </div>
              </div>` : ""}
          </section>
        `).join("")}
      </div>
    `;

    container.querySelectorAll("[data-cap-run]").forEach((btn) => {
      btn.addEventListener("click", () => {
        stopClipAudio();
        if (st.onOpenDetail) st.onOpenDetail(Number(btn.dataset.capRun));
      });
    });
    container.querySelectorAll("[data-cap-clip]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const src = H.mediaUrl ? H.mediaUrl(btn.dataset.capClip) : `media/${encodeURIComponent(btn.dataset.capClip)}`;
        if (st.clipBtn === btn && sharedClipAudio && !sharedClipAudio.paused) { stopClipAudio(); return; }
        stopClipAudio();
        if (!sharedClipAudio) {
          sharedClipAudio = new Audio();
          sharedClipAudio.preload = "none";
          sharedClipAudio.addEventListener("ended", stopClipAudio);
          sharedClipAudio.addEventListener("error", stopClipAudio);
        }
        sharedClipAudio.src = src;
        st.clipBtn = btn;
        btn.classList.add("playing");
        sharedClipAudio.play().catch(stopClipAudio);
      });
    });
  }

  /* 5. Global Quick-Capture + Link-Paste Sheet */
  function openCaptureSheet() {
    const bd = document.getElementById("spark-sheet-backdrop");
    const inp = document.getElementById("spark-sheet-input");
    const echoBox = document.getElementById("spark-sheet-echoes");
    if (!bd || !inp) return;
    if (echoBox) echoBox.innerHTML = "";
    bd.classList.remove("hidden");
    bd.setAttribute("aria-hidden", "false");
    setTimeout(() => inp.focus(), 50);
  }

  function closeCaptureSheet() {
    const bd = document.getElementById("spark-sheet-backdrop");
    if (!bd) return;
    bd.classList.add("hidden");
    bd.setAttribute("aria-hidden", "true");
  }

  function bindCaptureSheet() {
    const bd = document.getElementById("spark-sheet-backdrop");
    const closeBtn = document.getElementById("spark-sheet-close");
    const form = document.getElementById("spark-sheet-form");
    const inp = document.getElementById("spark-sheet-input");
    const saveBtn = document.getElementById("spark-sheet-save");
    const echoBox = document.getElementById("spark-sheet-echoes");
    if (!bd || !form) return;
    if (closeBtn) closeBtn.innerHTML = ico("trash", 16);
    closeBtn?.addEventListener("click", closeCaptureSheet);
    bd.addEventListener("click", (ev) => { if (ev.target === bd) closeCaptureSheet(); });
    form.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const val = (inp.value || "").trim();
      if (!val) return;
      saveBtn.disabled = true;
      const isUrl = Boolean(extractUrlAndNote(val).url);
      const prevTxt = saveBtn.textContent;
      saveBtn.textContent = isUrl ? "正在解析链接正文..." : "保存中...";
      try {
        const res = await saveOrIngest(val);
        const saved = res.item;
        inp.value = "";
        const sparkRoot = document.getElementById("spark-view");
        const listSlot = sparkRoot && sparkRoot.querySelector("#inbox-list-slot");
        if (listSlot) { listSlot.innerHTML = renderInboxListHtml(); bindInboxActions(sparkRoot); scheduleParsingPoll(sparkRoot); }
        if (st.onToast) {
          st.onToast(res.duplicate ? "这条已在队列里，无需重复添加"
            : (res.isLink ? (res.ingestError || (res.parsing ? "已收进队列，正在后台解析" : "链接已消化并收入随手记")) : `已记下 · 翻出 ${(saved.echoes || []).length} 条老笔记`));
        }
        if (echoBox) {
          const tks = Array.isArray(saved.takeaways) && saved.takeaways.length
            ? `<div class="sheet-echo-head">人话要点</div><ul class="takeaway-ul">${saved.takeaways.map((t) => `<li>${esc(t)}</li>`).join("")}</ul>`
            : "";
          const ecs = Array.isArray(saved.echoes) && saved.echoes.length
            ? `<div class="sheet-echo-head">翻出以前记过的相关笔记</div>${saved.echoes.map((e) => `<div class="echo-chip"><span><b>${esc(e.title)}</b> · ${esc(e.media_label)}</span><span class="echo-pct mono">${e.relevance_pct}%</span></div>`).join("")}`
            : "";
          echoBox.innerHTML = tks + ecs;
          if (!tks && !ecs) closeCaptureSheet();
        }
      } catch (err) {
        if (st.onToast) st.onToast(err.message && err.message.length < 36 ? err.message : "保存失败，请重试");
      } finally {
        saveBtn.disabled = false;
        saveBtn.textContent = prevTxt;
      }
    });
  }

  window.SBoxSpark = {
    configure, seedDaily, fetchInbox, mountDailyStrip, mountSparkView,
    mountDetailChallenge, mountCapsules, stopClipAudio, openCaptureSheet, closeCaptureSheet, bindCaptureSheet,
  };
})();
