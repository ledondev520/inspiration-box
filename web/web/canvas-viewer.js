/* Interactive Obsidian JSON Canvas viewer: Mobile-first Hierarchical Outline Cards + Fullscreen Pan/Zoom Canvas Modal. */
(function () {
  const ICO = {
    chevron: '<polyline points="9 6 15 12 9 18"/>',
    expandAll: '<polyline points="7 8 12 3 17 8"/><polyline points="7 16 12 21 17 16"/>',
    collapseAll: '<polyline points="7 4 12 9 17 4"/><polyline points="7 20 12 15 17 20"/>',
    canvas: '<circle cx="6" cy="12" r="2.4"/><circle cx="18" cy="6" r="2.4"/><circle cx="18" cy="18" r="2.4"/><path d="M8.4 11.1 15.6 7.1M8.4 12.9l7.2 4"/>',
    outline: '<line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" y2="18"/><circle cx="4" cy="6" r="1" fill="currentColor"/><circle cx="4" cy="12" r="1" fill="currentColor"/><circle cx="4" cy="18" r="1" fill="currentColor"/>',
    zoomIn: '<circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.65" y2="16.65"/><line x1="11" y1="8" x2="11" y2="14"/><line x1="8" y1="11" x2="14" y2="11"/>',
    zoomOut: '<circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.65" y2="16.65"/><line x1="8" y1="11" x2="14" y2="11"/>',
    fit: '<polyline points="15 3 21 3 21 9"/><polyline points="9 21 3 21 3 15"/><line x1="21" y1="3" x2="14" y2="10"/><line x1="3" y1="21" x2="10" y2="14"/>',
    close: '<line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>',
  };

  function svg(name, size) {
    const s = size || 17;
    return `<svg viewBox="0 0 24 24" width="${s}" height="${s}" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICO[name] || ""}</svg>`;
  }

  function esc(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function rawLabel(n) {
    if (!n) return "";
    if (n.type === "file") return String(n.file || "");
    if (n.type === "link") return String(n.url || "");
    return String(n.text || n.label || "");
  }

  function cleanHeadingPrefix(raw) {
    return String(raw || "").replace(/^\s*#{1,6}\s+/gm, "").trim();
  }

  function formatNodeHtml(raw, isLeaf) {
    const cleaned = cleanHeadingPrefix(raw);
    if (!cleaned) return "";
    let s = esc(cleaned)
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/`([^`]+)`/g, "<code>$1</code>");
    if (isLeaf && !s.includes("<strong>") && !s.includes("\n")) {
      const m = s.match(/^([^:：]{1,18})([:：]\s*)(.+)$/);
      if (m) {
        return `<strong class="co-key">${m[1]}</strong><span class="co-colon">：</span><span>${m[3]}</span>`;
      }
    }
    return s.replace(/\n/g, "<br>");
  }

  function colorClass(n) {
    return n && n.color && /^[1-6]$/.test(String(n.color)) ? ` c${n.color}` : "";
  }

  function anchorPoint(node, side) {
    const x = Number(node.x) || 0;
    const y = Number(node.y) || 0;
    const w = Number(node.width) || 260;
    const h = Number(node.height) || 90;
    if (side === "left") return { x, y: y + h / 2 };
    if (side === "right") return { x: x + w, y: y + h / 2 };
    if (side === "top") return { x: x + w / 2, y };
    if (side === "bottom") return { x: x + w / 2, y: y + h };
    return { x: x + w / 2, y: y + h / 2 };
  }

  function byPos(a, b) {
    const dy = (Number(a.y) || 0) - (Number(b.y) || 0);
    if (Math.abs(dy) > 8) return dy;
    return (Number(a.x) || 0) - (Number(b.x) || 0);
  }

  function buildOutlineTree(nodes, edges) {
    const valid = nodes.filter((n) => n && n.id && (cleanHeadingPrefix(rawLabel(n)) || n.type !== "group"));
    const nodeMap = new Map();
    const childrenMap = new Map();
    const indeg = new Map();
    valid.forEach((n) => {
      nodeMap.set(n.id, n);
      childrenMap.set(n.id, []);
      indeg.set(n.id, 0);
    });
    edges.forEach((e) => {
      if (!e || e.fromNode === e.toNode) return;
      if (!nodeMap.has(e.fromNode) || !nodeMap.has(e.toNode)) return;
      const list = childrenMap.get(e.fromNode);
      if (!list.includes(e.toNode)) {
        list.push(e.toNode);
        indeg.set(e.toNode, (indeg.get(e.toNode) || 0) + 1);
      }
    });
    childrenMap.forEach((list) => {
      list.sort((idA, idB) => byPos(nodeMap.get(idA), nodeMap.get(idB)));
    });

    let roots = valid.filter((n) => (indeg.get(n.id) || 0) === 0).sort(byPos);
    if (!roots.length && valid.length) {
      roots = [valid.slice().sort((a, b) => (Number(a.x) || 0) - (Number(b.x) || 0) || byPos(a, b))[0]];
    }

    const visited = new Set();
    function buildSub(id, depth) {
      if (visited.has(id)) return null;
      visited.add(id);
      const node = nodeMap.get(id);
      const kids = [];
      for (const cid of (childrenMap.get(id) || [])) {
        const sub = buildSub(cid, depth + 1);
        if (sub) kids.push(sub);
      }
      const descCount = kids.reduce((acc, k) => acc + 1 + k.descCount, 0);
      return { node, children: kids, depth, descCount };
    }

    const forest = [];
    roots.forEach((r) => {
      const t = buildSub(r.id, 0);
      if (t) forest.push(t);
    });
    valid.filter((n) => !visited.has(n.id)).sort(byPos).forEach((orphan) => {
      const t = buildSub(orphan.id, 0);
      if (t) forest.push(t);
    });
    return { forest, total: valid.length };
  }

  function buildCanvasStage(nodes, edges, opts) {
    const { isModal, onClose, onSwitchOutline } = opts || {};
    const stage = document.createElement("div");
    stage.className = "canvas-stage" + (isModal ? " fullscreen" : "");

    const toolbar = document.createElement("div");
    toolbar.className = "canvas-toolbar";
    const btns = [];
    if (onSwitchOutline && !isModal) {
      btns.push(`<button type="button" class="cv-tbtn" data-act="outline" title="切为大纲列表" aria-label="切为大纲列表">${svg("outline", 17)}</button>`);
    }
    btns.push(
      `<button type="button" class="cv-tbtn" data-act="out" title="缩小" aria-label="缩小">${svg("zoomOut", 17)}</button>`,
      `<button type="button" class="cv-tbtn" data-act="fit" title="适应全屏" aria-label="适应全屏">${svg("fit", 17)}</button>`,
      `<button type="button" class="cv-tbtn" data-act="in" title="放大" aria-label="放大">${svg("zoomIn", 17)}</button>`
    );
    if (isModal) {
      btns.push(`<button type="button" class="cv-tbtn cv-tbtn-close" data-act="close" title="关闭画布" aria-label="关闭画布">${svg("close", 18)}</button>`);
    } else {
      btns.push(`<button type="button" class="cv-tbtn" data-act="full" title="全屏查看" aria-label="全屏查看">${svg("canvas", 17)}</button>`);
    }
    toolbar.innerHTML = btns.join("");
    stage.appendChild(toolbar);

    const world = document.createElement("div");
    world.className = "canvas-world";

    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    const nodeMap = {};
    nodes.forEach((n) => {
      nodeMap[n.id] = n;
      const x = Number(n.x) || 0;
      const y = Number(n.y) || 0;
      const w = Number(n.width) || 280;
      const h = Number(n.height) || 100;
      minX = Math.min(minX, x);
      minY = Math.min(minY, y);
      maxX = Math.max(maxX, x + w);
      maxY = Math.max(maxY, y + h);
    });
    if (!isFinite(minX)) { minX = 0; minY = 0; maxX = 800; maxY = 500; }

    const svgNS = "http://www.w3.org/2000/svg";
    const svgEl = document.createElementNS(svgNS, "svg");
    svgEl.setAttribute("class", "canvas-edges");
    const vbW = Math.max(100, maxX - minX + 400);
    const vbH = Math.max(100, maxY - minY + 400);
    svgEl.setAttribute("width", String(vbW));
    svgEl.setAttribute("height", String(vbH));
    svgEl.style.left = (minX - 200) + "px";
    svgEl.style.top = (minY - 200) + "px";
    svgEl.setAttribute("viewBox", `${minX - 200} ${minY - 200} ${vbW} ${vbH}`);

    const edgeFrag = document.createDocumentFragment();
    edges.forEach((e) => {
      const from = nodeMap[e.fromNode];
      const to = nodeMap[e.toNode];
      if (!from || !to) return;
      const p1 = anchorPoint(from, e.fromSide || "right");
      const p2 = anchorPoint(to, e.toSide || "left");
      const dx = Math.max(60, Math.abs(p2.x - p1.x) * 0.48);
      const c1x = e.fromSide === "left" ? p1.x - dx : e.fromSide === "right" ? p1.x + dx : p1.x;
      const c2x = e.toSide === "right" ? p2.x + dx : e.toSide === "left" ? p2.x - dx : p2.x;
      const path = document.createElementNS(svgNS, "path");
      path.setAttribute("d", `M ${p1.x} ${p1.y} C ${c1x} ${p1.y}, ${c2x} ${p2.y}, ${p2.x} ${p2.y}`);
      path.setAttribute("fill", "none");
      path.setAttribute("stroke", "rgba(113, 113, 122, 0.45)");
      path.setAttribute("stroke-width", "2.2");
      edgeFrag.appendChild(path);
    });
    svgEl.appendChild(edgeFrag);
    world.appendChild(svgEl);

    const nodeFrag = document.createDocumentFragment();
    nodes.forEach((n) => {
      const el = document.createElement("div");
      el.className = "canvas-node" + colorClass(n);
      el.style.left = (Number(n.x) || 0) + "px";
      el.style.top = (Number(n.y) || 0) + "px";
      el.style.width = (Number(n.width) || 280) + "px";
      el.style.minHeight = (Number(n.height) || 80) + "px";
      el.innerHTML = formatNodeHtml(rawLabel(n), false);
      nodeFrag.appendChild(el);
    });
    world.appendChild(nodeFrag);

    stage.appendChild(world);
    const hint = document.createElement("div");
    hint.className = "canvas-hint mono";
    hint.textContent = `${nodes.length} 节点 · 拖拽 / 双指缩放`;
    stage.appendChild(hint);

    const state = { x: 0, y: 0, scale: 0.5, fitted: false };
    let applyRaf = 0;
    const applyNow = () => { applyRaf = 0; world.style.transform = `translate3d(${state.x}px, ${state.y}px, 0) scale(${state.scale})`; };
    const apply = () => { if (!applyRaf) applyRaf = requestAnimationFrame(applyNow); };

    function fit() {
      const rect = stage.getBoundingClientRect();
      if (rect.width < 24 || rect.height < 24) return false;
      const pad = isModal ? 28 : 24;
      const bw = Math.max(200, maxX - minX);
      const bh = Math.max(200, maxY - minY);
      const s = Math.min((rect.width - pad * 2) / bw, (rect.height - pad * 2) / bh, 1.0);
      state.scale = Math.max(0.14, s);
      state.x = (rect.width - bw * state.scale) / 2 - minX * state.scale;
      state.y = (rect.height - bh * state.scale) / 2 - minY * state.scale;
      state.fitted = true;
      apply();
      return true;
    }

    function zoomBy(factor, cx, cy) {
      const rect = stage.getBoundingClientRect();
      const ox = cx !== undefined ? cx - rect.left : rect.width / 2;
      const oy = cy !== undefined ? cy - rect.top : rect.height / 2;
      const next = Math.min(2.6, Math.max(0.14, state.scale * factor));
      const ratio = next / state.scale;
      state.x = ox - (ox - state.x) * ratio;
      state.y = oy - (oy - state.y) * ratio;
      state.scale = next;
      apply();
    }

    toolbar.addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-act]");
      if (!btn) return;
      ev.stopPropagation();
      const act = btn.dataset.act;
      if (act === "in") zoomBy(1.32);
      else if (act === "out") zoomBy(0.76);
      else if (act === "fit") fit();
      else if (act === "outline" && onSwitchOutline) onSwitchOutline();
      else if (act === "close" && onClose) onClose();
      else if (act === "full") openCanvasModal(nodes, edges);
    });

    const pointers = new Map();
    let lastDist = 0, lastMid = null, dragStart = null, lastTap = 0;

    stage.addEventListener("pointerdown", (ev) => {
      if (ev.target.closest(".canvas-toolbar")) return;
      try { stage.setPointerCapture(ev.pointerId); } catch (_) {}
      pointers.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
      if (pointers.size === 1) {
        dragStart = { x: ev.clientX, y: ev.clientY, sx: state.x, sy: state.y, moved: false };
      } else if (pointers.size === 2) {
        const pts = Array.from(pointers.values());
        lastDist = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y);
        lastMid = { x: (pts[0].x + pts[1].x) / 2, y: (pts[0].y + pts[1].y) / 2 };
      }
    });

    stage.addEventListener("pointermove", (ev) => {
      if (!pointers.has(ev.pointerId)) return;
      pointers.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
      if (pointers.size === 1 && dragStart) {
        const dx = ev.clientX - dragStart.x;
        const dy = ev.clientY - dragStart.y;
        if (Math.abs(dx) > 4 || Math.abs(dy) > 4) dragStart.moved = true;
        state.x = dragStart.sx + dx;
        state.y = dragStart.sy + dy;
        apply();
      } else if (pointers.size === 2) {
        const pts = Array.from(pointers.values());
        const dist = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y);
        const mid = { x: (pts[0].x + pts[1].x) / 2, y: (pts[0].y + pts[1].y) / 2 };
        if (lastDist > 0) zoomBy(dist / lastDist, mid.x, mid.y);
        if (lastMid) { state.x += mid.x - lastMid.x; state.y += mid.y - lastMid.y; apply(); }
        lastDist = dist;
        lastMid = mid;
      }
    });

    function endPointer(ev) {
      const wasTap = pointers.size === 1 && dragStart && !dragStart.moved;
      pointers.delete(ev.pointerId);
      if (pointers.size < 2) { lastDist = 0; lastMid = null; }
      if (pointers.size === 1) {
        const p = Array.from(pointers.values())[0];
        dragStart = { x: p.x, y: p.y, sx: state.x, sy: state.y, moved: false };
      } else dragStart = null;
      if (wasTap) {
        const now = Date.now();
        if (now - lastTap < 300) {
          if (state.scale > 0.72) fit();
          else zoomBy(2.1, ev.clientX, ev.clientY);
          lastTap = 0;
        } else {
          lastTap = now;
        }
      }
    }
    stage.addEventListener("pointerup", endPointer);
    stage.addEventListener("pointercancel", endPointer);
    stage.addEventListener("wheel", (ev) => {
      ev.preventDefault();
      zoomBy(ev.deltaY < 0 ? 1.14 : 0.88, ev.clientX, ev.clientY);
    }, { passive: false });

    if (typeof ResizeObserver !== "undefined") {
      const ro = new ResizeObserver(() => {
        if (!state.fitted) fit();
      });
      ro.observe(stage);
      stage._ro = ro;
    }
    requestAnimationFrame(() => fit());
    stage._fit = fit;
    return stage;
  }

  function openCanvasModal(nodes, edges) {
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const wrap = document.createElement("div");
    wrap.className = "canvas-modal";
    wrap.setAttribute("role", "dialog");
    wrap.setAttribute("aria-modal", "true");
    wrap.setAttribute("aria-label", "全屏思维导图画布");

    function close() {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("resize", onResize);
      if (stage._ro) stage._ro.disconnect();
      wrap.remove();
      document.body.style.overflow = prevOverflow;
    }
    function onKey(ev) { if (ev.key === "Escape") close(); }
    function onResize() { requestAnimationFrame(() => stage._fit && stage._fit()); }

    const stage = buildCanvasStage(nodes, edges, { isModal: true, onClose: close });
    wrap.appendChild(stage);
    document.body.appendChild(wrap);
    window.addEventListener("keydown", onKey);
    window.addEventListener("resize", onResize);
    requestAnimationFrame(() => stage._fit && stage._fit());
  }

  function buildOutlineView(nodes, edges, onOpenCanvas) {
    const { forest, total } = buildOutlineTree(nodes, edges);
    const wrap = document.createElement("div");
    wrap.className = "canvas-outline";

    const compactAuto = total > 24;
    let firstL2Opened = false;

    function renderBranch(item, level) {
      const hasKids = item.children.length > 0;
      const cCls = colorClass(item.node);
      if (!hasKids) {
        return `<li class="co-leaf${cCls}">${formatNodeHtml(rawLabel(item.node), true)}</li>`;
      }
      let openByDefault = true;
      if (compactAuto && level >= 2) {
        if (!firstL2Opened && level === 2) {
          firstL2Opened = true;
          openByDefault = true;
        } else {
          openByDefault = false;
        }
      }
      const kidsHtml = item.children.map((ch) => renderBranch(ch, level + 1)).join("");
      return `
        <li class="co-branch lv-${Math.min(level, 3)}${cCls}${openByDefault ? " open" : ""}">
          <button type="button" class="co-branch-head" aria-expanded="${openByDefault ? "true" : "false"}">
            <span class="co-chev">${svg("chevron", 16)}</span>
            <span class="co-branch-txt">${formatNodeHtml(rawLabel(item.node), false)}</span>
            <span class="co-cnt mono">${item.descCount}</span>
          </button>
          <ul class="co-children${openByDefault ? "" : " hidden"}">${kidsHtml}</ul>
        </li>
      `;
    }

    let rootTitleHtml = "";
    let topItems = forest;
    if (forest.length === 1 && forest[0].children.length > 0) {
      rootTitleHtml = `<div class="co-root${colorClass(forest[0].node)}">${formatNodeHtml(rawLabel(forest[0].node), false)}</div>`;
      topItems = forest[0].children;
    }

    const listHtml = topItems.map((it) => renderBranch(it, 1)).join("");
    const allInitiallyOpen = !compactAuto;

    wrap.innerHTML = `
      <div class="co-bar">
        <span class="co-stat mono">${total} 节点 · 大纲视图</span>
        <div class="co-bar-acts">
          <button type="button" class="co-ibtn" data-co-toggle-all title="${allInitiallyOpen ? "收起分支" : "展开全部"}" aria-label="${allInitiallyOpen ? "收起分支" : "展开全部"}">${svg(allInitiallyOpen ? "collapseAll" : "expandAll", 17)}</button>
          <button type="button" class="co-ibtn primary" data-co-canvas title="全屏缩放画布" aria-label="全屏缩放画布">${svg("canvas", 17)}</button>
        </div>
      </div>
      ${rootTitleHtml}
      <ul class="co-tree">${listHtml}</ul>
    `;

    const toggleAllBtn = wrap.querySelector("[data-co-toggle-all]");
    function syncToggleAllIcon() {
      const branches = Array.from(wrap.querySelectorAll(".co-branch"));
      if (!branches.length) { toggleAllBtn.classList.add("hidden"); return; }
      const anyClosed = branches.some((b) => !b.classList.contains("open"));
      toggleAllBtn.innerHTML = svg(anyClosed ? "expandAll" : "collapseAll", 17);
      const lbl = anyClosed ? "展开全部" : "收起分支";
      toggleAllBtn.title = lbl;
      toggleAllBtn.setAttribute("aria-label", lbl);
    }

    wrap.addEventListener("click", (ev) => {
      const head = ev.target.closest(".co-branch-head");
      if (head) {
        const li = head.closest(".co-branch");
        const ul = li && li.querySelector(":scope > .co-children");
        if (!li || !ul) return;
        const willOpen = !li.classList.contains("open");
        li.classList.toggle("open", willOpen);
        ul.classList.toggle("hidden", !willOpen);
        head.setAttribute("aria-expanded", willOpen ? "true" : "false");
        syncToggleAllIcon();
      }
    });

    toggleAllBtn.addEventListener("click", () => {
      const branches = Array.from(wrap.querySelectorAll(".co-branch"));
      const anyClosed = branches.some((b) => !b.classList.contains("open"));
      branches.forEach((li) => {
        const ul = li.querySelector(":scope > .co-children");
        const head = li.querySelector(":scope > .co-branch-head");
        li.classList.toggle("open", anyClosed);
        if (ul) ul.classList.toggle("hidden", !anyClosed);
        if (head) head.setAttribute("aria-expanded", anyClosed ? "true" : "false");
      });
      syncToggleAllIcon();
    });

    wrap.querySelector("[data-co-canvas]").addEventListener("click", () => onOpenCanvas());
    syncToggleAllIcon();
    return wrap;
  }

  function mountCanvasViewer(container, canvasData) {
    const nodes = Array.isArray(canvasData && canvasData.nodes) ? canvasData.nodes : [];
    const edges = Array.isArray(canvasData && canvasData.edges) ? canvasData.edges : [];
    container.innerHTML = "";
    if (!nodes.length) {
      container.innerHTML = '<p class="fb-sub">暂无导图节点。</p>';
      return;
    }

    const isMobile = window.innerWidth < 720;
    let mode = isMobile ? "outline" : "canvas";
    let activeStage = null;

    function render() {
      if (activeStage && activeStage._ro) { activeStage._ro.disconnect(); activeStage = null; }
      container.innerHTML = "";
      if (mode === "outline") {
        container.appendChild(buildOutlineView(nodes, edges, () => {
          if (window.innerWidth < 720) openCanvasModal(nodes, edges);
          else { mode = "canvas"; render(); }
        }));
      } else {
        activeStage = buildCanvasStage(nodes, edges, {
          isModal: false,
          onSwitchOutline: () => { mode = "outline"; render(); },
        });
        container.appendChild(activeStage);
      }
    }

    render();
  }

  window.SBoxCanvas = { mount: mountCanvasViewer };
})();
