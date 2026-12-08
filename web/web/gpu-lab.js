/* 30s Podcast Highlight Clips player for Inspiration Box detail view & GPU Lab wall. */
(function () {
  const PLAY_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><polygon points="7 5 19 12 7 19 7 5"/></svg>';
  const PAUSE_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><line x1="9" y1="5" x2="9" y2="19"/><line x1="15" y1="5" x2="15" y2="19"/></svg>';
  const CLIP_ICO = '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg>';

  let sharedAudio = null;
  let activeRow = null;

  function fmtSec(sec) {
    const n = Math.max(0, Math.round(Number(sec) || 0));
    return `${String(Math.floor(n / 60)).padStart(2, "0")}:${String(n % 60).padStart(2, "0")}`;
  }

  function esc(str) {
    return String(str || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  function renderQuoteHtml(raw, isDialogueClip) {
    const text = String(raw || "").trim();
    if (!text) return "";
    let lines = text.split(/\r?\n+/).map((s) => s.trim()).filter(Boolean);
    if (lines.length === 1 && isDialogueClip) {
      // Conservative fallback split for future raw single-line transcripts at clear Q&A turns
      const auto = text
        .replace(/([？?])(?=[^\s”」』）)])/g, "$1\n")
        .split(/\n+/)
        .map((s) => s.trim())
        .filter(Boolean);
      if (auto.length > 1) lines = auto;
    }
    const spRe = /^([AB]|主讲|搭档)[：:]\s*(.+)$/;
    const hasSpeaker = lines.some((l) => spRe.test(l));
    if (hasSpeaker) {
      const rows = lines.map((l) => {
        const m = l.match(spRe);
        if (!m) return `<div class="clip-turn"><span class="clip-line">${esc(l)}</span></div>`;
        const sp = m[1];
        const cls = (sp === "B" || sp === "搭档") ? "clip-sp sp-b lab-mono" : "clip-sp lab-mono";
        return `<div class="clip-turn"><span class="${cls}">${esc(sp)}</span><span class="clip-line">${esc(m[2])}</span></div>`;
      }).join("");
      return `<div class="clip-dialogue">${rows}</div>`;
    }
    if (lines.length > 1) {
      return `<div class="clip-dialogue">${lines.map((l) => `<div class="clip-turn"><span class="clip-line">${esc(l)}</span></div>`).join("")}</div>`;
    }
    return `<div class="clip-quote">${esc(text)}</div>`;
  }

  function resetRow(row) {
    if (!row) return;
    row.classList.remove("playing");
    const btn = row.querySelector(".clip-play-btn");
    if (btn) { btn.innerHTML = PLAY_SVG; btn.setAttribute("aria-label", "播放高光金句"); }
    const bar = row.querySelector(".clip-prog-bar");
    if (bar) bar.style.transform = "scaleX(0)";
  }

  function stopAll() {
    if (sharedAudio) {
      try { sharedAudio.pause(); sharedAudio.currentTime = 0; } catch (_) {}
    }
    resetRow(activeRow);
    activeRow = null;
  }

  function pausePageAudios() {
    if (window.SBoxPlayer) window.SBoxPlayer.pause();
    document.querySelectorAll("audio, video").forEach((el) => {
      if (el !== sharedAudio && !el.paused) { try { el.pause(); } catch (_) {} }
    });
  }

  function ensureAudio() {
    if (sharedAudio) return sharedAudio;
    sharedAudio = new Audio();
    sharedAudio.preload = "none";
    sharedAudio.addEventListener("timeupdate", () => {
      if (!activeRow || !sharedAudio.duration) return;
      const ratio = Math.max(0, Math.min(1, sharedAudio.currentTime / sharedAudio.duration));
      const bar = activeRow.querySelector(".clip-prog-bar");
      if (bar) bar.style.transform = `scaleX(${ratio.toFixed(4)})`;
    });
    sharedAudio.addEventListener("ended", () => { resetRow(activeRow); activeRow = null; });
    sharedAudio.addEventListener("error", () => { resetRow(activeRow); activeRow = null; });
    return sharedAudio;
  }

  function togglePlay(row, file) {
    const audio = ensureAudio();
    const src = `media/${encodeURIComponent(file)}`;
    if (activeRow === row && !audio.paused) {
      audio.pause();
      resetRow(row);
      activeRow = null;
      return;
    }
    pausePageAudios();
    if (activeRow && activeRow !== row) resetRow(activeRow);
    activeRow = row;
    row.classList.add("playing");
    const btn = row.querySelector(".clip-play-btn");
    if (btn) { btn.innerHTML = PAUSE_SVG; btn.setAttribute("aria-label", "暂停播放"); }
    if (!audio.src || !audio.src.endsWith(src)) audio.src = src;
    audio.currentTime = 0;
    audio.play().catch(() => { resetRow(row); activeRow = null; });
  }

  function buildClipRow(clip, opts) {
    const row = document.createElement("div");
    row.className = "clip-row";
    const start = Number(clip.start_sec);
    const end = Number(clip.end_sec);
    const dur = Number(clip.duration_sec) || (end > start ? Math.round(end - start) : 30);
    const rangeTxt = (clip.start_ts && clip.end_ts)
      ? `${clip.start_ts}-${clip.end_ts}`
      : (Number.isFinite(start) && Number.isFinite(end) && end > start ? `${fmtSec(start)}-${fmtSec(end)}` : `${dur}s`);
    const epHtml = opts && opts.runNumber
      ? `<div class="clip-meta-row"><a class="clip-ep-link" href="./#r${String(opts.runNumber).padStart(2, "0")}">R${String(opts.runNumber).padStart(2, "0")} · ${esc(opts.topic || "")}</a></div>`
      : "";
    const isDialogue = Boolean(clip.start_ts || (Number.isFinite(start) && Number.isFinite(end) && end > start));
    const quoteHtml = renderQuoteHtml(clip.quote, isDialogue);
    row.innerHTML = `
      <button type="button" class="clip-play-btn" aria-label="播放高光金句">${PLAY_SVG}</button>
      <div class="clip-body">
        <div class="clip-top">
          <span class="clip-title">${esc(clip.title || clip.label || clip.name || "30秒高光金句")}</span>
          <span class="clip-time lab-mono">${esc(rangeTxt)}</span>
        </div>
        ${quoteHtml}
        <div class="clip-prog"><div class="clip-prog-bar"></div></div>
        ${epHtml}
      </div>
    `;
    const btn = row.querySelector(".clip-play-btn");
    btn.addEventListener("click", () => { if (clip.file) togglePlay(row, clip.file); });
    return row;
  }

  function buildClipsCard(clips) {
    const sec = document.createElement("section");
    sec.className = "media-card";
    sec.innerHTML = `<div class="media-head"><div class="media-label">${CLIP_ICO} 30秒高光金句（${clips.length} 段）</div></div><div class="clip-list"></div>`;
    const list = sec.querySelector(".clip-list");
    clips.forEach((c) => list.appendChild(buildClipRow(c)));
    return sec;
  }

  window.addEventListener("hashchange", stopAll);
  window.SBoxGpuLab = { buildClipsCard, buildClipRow, stopAll, fmtSec };
})();
