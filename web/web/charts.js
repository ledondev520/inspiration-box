/* Zero-dependency responsive visual chart renderer for Inspiration Box V2. */
(function () {
  function esc(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function visualLen(str) {
    let n = 0;
    for (const ch of String(str || "")) {
      n += /[\u3000-\u9fff\uff00-\uffef]/.test(ch) ? 1.75 : 1;
    }
    return n;
  }

  function renderKpis(kpis) {
    if (!Array.isArray(kpis) || !kpis.length) return "";
    const list = kpis.slice(0, 3);
    const lens = list.map((k) => visualLen(k.value));
    const maxLen = Math.max(...lens, 0);
    const longCnt = lens.filter((n) => n > 7.5).length;
    const layoutCls = list.length === 1
      ? "kpi-single"
      : (list.length === 2 ? "kpi-two" : (maxLen > 8.2 || longCnt >= 2 ? "kpi-featured" : ""));
    return `
      <div class="kpi-grid ${layoutCls}">
        ${list.map((k, idx) => `
          <div class="kpi-cell ${k.accent ? "accent" : ""} ${layoutCls === "kpi-featured" && idx === 0 ? "kpi-hero" : ""}">
            <div class="kpi-val mono">${esc(k.value)}</div>
            <div class="kpi-lbl">${esc(k.label)}</div>
          </div>
        `).join("")}
      </div>
    `;
  }

  function renderBars(chart) {
    const items = Array.isArray(chart.items) ? chart.items : [];
    if (!items.length) return "";
    const maxVal = Math.max(...items.map((x) => Math.abs(Number(x.value) || 0)), 1);
    return `
      <div class="chart-box">
        ${chart.title ? `<div class="chart-title">${esc(chart.title)}</div>` : ""}
        <div class="bar-list">
          ${items.map((it) => {
            const pct = Math.max(4, Math.min(100, (Math.abs(Number(it.value) || 0) / maxVal) * 100));
            return `
              <div class="bar-row">
                <div class="bar-meta">
                  <span class="bar-label">${esc(it.label)}</span>
                  <span class="bar-val mono ${it.highlight ? "hi" : ""}">${esc(it.display || String(it.value))}</span>
                </div>
                <div class="bar-track">
                  <div class="bar-fill ${it.highlight ? "hi" : ""}" style="width:${pct.toFixed(1)}%"></div>
                </div>
              </div>
            `;
          }).join("")}
        </div>
        ${chart.footnote ? `<p class="chart-foot">${esc(chart.footnote)}</p>` : ""}
      </div>
    `;
  }

  function renderCompare(chart) {
    const rows = Array.isArray(chart.rows) ? chart.rows : [];
    if (!rows.length) return "";
    return `
      <div class="chart-box">
        ${chart.title ? `<div class="chart-title">${esc(chart.title)}</div>` : ""}
        <div class="cmp-head">
          <span class="cmp-col-bad">${esc(chart.leftTitle || "常见误区")}</span>
          <span class="cmp-col-good">${esc(chart.rightTitle || "更好做法")}</span>
        </div>
        <div class="cmp-list">
          ${rows.map((r) => `
            <div class="cmp-row">
              <div class="cmp-cell bad"><span class="cmp-tag">旧</span><span>${esc(r.left)}</span></div>
              <div class="cmp-cell good"><span class="cmp-tag">新</span><span>${esc(r.right)}</span></div>
            </div>
          `).join("")}
        </div>
        ${chart.footnote ? `<p class="chart-foot">${esc(chart.footnote)}</p>` : ""}
      </div>
    `;
  }

  function renderMiniChart(visual) {
    if (!visual) return "";
    const ch = visual.chart;
    if (ch && ch.type === "bars" && Array.isArray(ch.items) && ch.items.length) {
      const top = ch.items.slice(0, 3);
      const maxVal = Math.max(...top.map((x) => Math.abs(Number(x.value) || 0)), 1);
      return `
        <div class="mini-visual mini-bars">
          ${visual.card_stat ? `<div class="mini-stat-val mono">${esc(visual.card_stat.value)}</div>` : ""}
          <div class="mini-bar-rows">
            ${top.map((it) => {
              const pct = Math.max(8, Math.min(100, (Math.abs(Number(it.value) || 0) / maxVal) * 100));
              const shortLbl = String(it.label || "").replace(/（.*?）/g, "").slice(0, 14);
              return `
                <div class="mini-bar-item">
                  <div class="mini-bar-top"><span>${esc(shortLbl)}</span><span class="mono">${esc(it.display || it.value)}</span></div>
                  <div class="mini-bar-track"><div class="mini-bar-fill ${it.highlight ? "hi" : ""}" style="width:${pct.toFixed(1)}%"></div></div>
                </div>
              `;
            }).join("")}
          </div>
        </div>
      `;
    }
    if (visual.card_stat) {
      return `
        <div class="mini-visual mini-stat-box">
          <div class="mini-stat-big mono">${esc(visual.card_stat.value)}</div>
          <div class="mini-stat-lbl">${esc(visual.card_stat.label || "")}</div>
        </div>
      `;
    }
    return "";
  }

  function renderFullVisual(visual) {
    if (!visual) return "";
    const kpiHtml = renderKpis(visual.kpis);
    let chartHtml = "";
    if (visual.chart) {
      if (visual.chart.type === "bars") chartHtml = renderBars(visual.chart);
      else if (visual.chart.type === "compare") chartHtml = renderCompare(visual.chart);
    }
    return kpiHtml + chartHtml;
  }

  window.SBoxCharts = {
    renderMini: renderMiniChart,
    renderFull: renderFullVisual,
  };
})();
