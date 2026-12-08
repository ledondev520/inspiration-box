/* AIHOT + Fresh Radar panel for Inspiration Box (IDB SWR instant render + diff skip, daylight 390px linear icons). */
(function () {
  const I_BOLT = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>';
  const I_CHECK = '<svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor" aria-hidden="true"><path d="M12 2a10 10 0 1 0 10 10A10 10 0 0 0 12 2zm-1.1 14.2-4-4 1.4-1.4 2.6 2.6 5.2-5.2 1.4 1.4z"/></svg>';
  const I_EXT = '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 5h5v5"/><path d="M10 14L19 5"/><path d="M19 14v4a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1h4"/></svg>';

  let cache = null;
  let activeSub = "aihot_hot";

  function esc(s) {
    return String(s || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  function dataSig(d) {
    if (!d) return "";
    const items = Array.isArray(d.items) ? d.items : [];
    const qCnt = items.filter((x) => x.queued).length;
    const uCnt = items.filter((x) => x.used_run).length;
    return `${d.updated_at || ""}|${items.length}|${qCnt}|${uCnt}`;
  }

  function showToast(msg) {
    const t = document.getElementById("toast");
    const txt = document.getElementById("toast-text");
    if (!t || !txt) return;
    txt.textContent = msg;
    const undo = document.getElementById("toast-undo");
    if (undo) undo.classList.add("hidden");
    t.classList.remove("hidden");
    clearTimeout(t._rt);
    t._rt = setTimeout(() => t.classList.add("hidden"), 2600);
  }

  function render(container, role) {
    if (!cache) {
      container.innerHTML = '<div class="radar-empty">加载今日热点...</div>';
      return;
    }
    const items = Array.isArray(cache.items) ? cache.items : [];
    const counts = cache.counts || {};
    const filtered = items.filter((x) => {
      if (activeSub === "aihot_hot") return x.tier === "aihot_hot";
      if (activeSub === "aihot_item") return x.tier === "aihot_item";
      return true;
    });
    const upd = (cache.updated_at || "").slice(5, 16).replace("T", " ");
    const pills = [
      ["aihot_hot", `AIHOT 热点 (${counts.aihot_hot || 0})`],
      ["aihot_item", `AIHOT 快讯 (${counts.aihot_item || 0})`],
      ["all", `全网前沿 (${items.length})`],
    ];
    const listHtml = filtered.length
      ? filtered.map((it) => {
          const runPill = it.used_run
            ? `<button type="button" class="radar-run-pill mono" data-open-run="${it.used_run}" title="打开已生成内容">R${String(it.used_run).padStart(2, "0")}</button>`
            : "";
          const queueBtn = (role !== "guest" && !it.used_run)
            ? `<button type="button" class="radar-ico-btn ${it.queued ? "queued" : ""}" data-radar-queue="${esc(it.id)}" title="${it.queued ? "已在深挖队列" : "投入深挖"}" aria-label="${it.queued ? "已在深挖队列" : "投入深挖"}" ${it.queued ? "disabled" : ""}>${it.queued ? I_CHECK : I_BOLT}</button>`
            : "";
          const extBtn = it.url
            ? `<a class="radar-ico-btn" href="${esc(it.url)}" target="_blank" rel="noopener noreferrer" title="原文" aria-label="原文">${I_EXT}</a>`
            : "";
          const titleNode = it.url
            ? `<a class="radar-title" href="${esc(it.url)}" target="_blank" rel="noopener noreferrer">${esc(it.title)}</a>`
            : `<div class="radar-title">${esc(it.title)}</div>`;
          return `
            <article class="radar-card">
              <div class="radar-main">
                <div class="radar-meta">
                  ${it.badge ? `<span class="radar-badge">${esc(it.badge)}</span>` : ""}
                  <span class="radar-src">${esc(it.source || "AIHOT")}</span>
                </div>
                ${titleNode}
                ${it.summary ? `<p class="radar-sum">${esc(it.summary)}</p>` : ""}
              </div>
              <div class="radar-ops">${runPill}${queueBtn}${extBtn}</div>
            </article>
          `;
        }).join("")
      : '<div class="radar-empty">暂无热点数据</div>';

    container.innerHTML = `
      <div class="radar-bar">
        <div class="radar-pills">${pills.map(([k, l]) => `<button type="button" class="radar-pill ${activeSub === k ? "active" : ""}" data-radar-sub="${k}">${l}</button>`).join("")}</div>
        ${upd ? `<span class="radar-ts mono">${esc(upd)}</span>` : ""}
      </div>
      <div class="radar-list">${listHtml}</div>
    `;

    container.querySelectorAll("[data-radar-sub]").forEach((btn) => {
      btn.addEventListener("click", () => {
        activeSub = btn.dataset.radarSub;
        render(container, role);
      });
    });
    container.querySelectorAll("[data-open-run]").forEach((btn) => {
      btn.addEventListener("click", () => { location.hash = `#r${btn.dataset.openRun}`; });
    });
    container.querySelectorAll("[data-radar-queue]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const sid = btn.dataset.radarQueue;
        const item = (cache.items || []).find((x) => x.id === sid);
        if (!item || item.queued) return;
        btn.disabled = true;
        try {
          const text = item.url ? `${item.title}\n${item.url}` : item.title;
          const resp = await fetch("api/spark/inbox", {
            method: "POST",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ text, url: item.url || "", tag: "aihot" }),
          });
          const data = await resp.json();
          if (resp.ok && data.ok !== false) {
            item.queued = true;
            btn.classList.add("queued");
            btn.innerHTML = I_CHECK;
            btn.title = "已在深挖队列";
            if (window.SBoxCache) window.SBoxCache.saveSub("radar", cache);
            showToast(data.message || "已投入 VIP 深挖队列");
          } else {
            btn.disabled = false;
            showToast(data.error || "投入失败");
          }
        } catch (_) {
          btn.disabled = false;
          showToast("网络异常，请重试");
        }
      });
    });
  }

  async function mount(container, opts) {
    const role = (opts && opts.role) || "owner";
    if (!cache && window.SBoxCache) {
      const saved = await window.SBoxCache.getSub("radar");
      if (saved) cache = saved;
    }
    const prevSig = dataSig(cache);
    render(container, role);
    try {
      const resp = await fetch("api/radar/aihot", { credentials: "same-origin" });
      if (resp.ok) {
        const fresh = await resp.json();
        const nextSig = dataSig(fresh);
        cache = fresh;
        if (window.SBoxCache) window.SBoxCache.saveSub("radar", fresh);
        if (nextSig !== prevSig) render(container, role);
      }
    } catch (_) {
      if (!cache) container.innerHTML = '<div class="radar-empty">热点加载失败</div>';
    }
  }

  window.SBoxRadar = { mount };
})();
