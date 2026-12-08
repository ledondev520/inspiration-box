/* Persistent Global Podcast Engine: 60fps GPU Progress Bar, Zero-Thrash State Sync, Hover/Detail Audio Prewarm & RSS Sheet. */
(function () {
  const POS_KEY = "sbox_audio_pos_v1";
  const AUTO_KEY = "sbox_audio_autoplay_v1";
  const SPD_KEY = "sbox_audio_speed_v1";
  const SPEEDS = [1, 1.25, 1.5, 2];

  const ICO = {
    play: '<polygon points="6 4 20 12 6 20 6 4"/>',
    pause: '<line x1="8" y1="5" x2="8" y2="19"/><line x1="16" y1="5" x2="16" y2="19"/>',
    next: '<polygon points="5 4 15 12 5 20 5 4"/><line x1="19" y1="5" x2="19" y2="19"/>',
    repeat: '<polyline points="17 1 21 5 17 9"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/><polyline points="7 23 3 19 7 15"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/>',
    close: '<line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>',
    audio: '<path d="M3 18v-6a9 9 0 0 1 18 0v6"/><path d="M21 19a2 2 0 0 1-2 2h-1a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2h3zM3 19a2 2 0 0 0 2 2h1a2 2 0 0 0 2-2v-3a2 2 0 0 0-2-2H3z"/>',
    ext: '<path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/>',
    rss: '<path d="M4 11a9 9 0 0 1 9 9"/><path d="M4 4a16 16 0 0 1 16 16"/><circle cx="5" cy="19" r="1.5" fill="currentColor"/>',
    share: '<circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><line x1="8.59" y1="13.51" x2="15.42" y2="17.49"/><line x1="15.41" y1="6.51" x2="8.59" y2="10.49"/>',
  };

  function svg(name, size) {
    const s = size || 16;
    return `<svg viewBox="0 0 24 24" width="${s}" height="${s}" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICO[name] || ""}</svg>`;
  }

  function esc(str) {
    return String(str || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  function mediaUrl(rel) {
    if (window.SBoxPrefetch && window.SBoxPrefetch.mediaUrl) return window.SBoxPrefetch.mediaUrl(rel);
    const clean = String(rel || "").trim().replace(/^\/+/, "").replace(/^media\//, "");
    return clean ? "media/" + clean.split("/").filter(Boolean).map(encodeURIComponent).join("/") : "";
  }

  function fmtTime(sec) {
    const n = Math.max(0, Math.floor(Number(sec) || 0));
    const h = Math.floor(n / 3600);
    const m = Math.floor((n % 3600) / 60);
    const s = n % 60;
    return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}` : `${m}:${String(s).padStart(2, "0")}`;
  }

  let posMapCache = null;
  function loadPosMap() {
    if (!posMapCache) {
      try { posMapCache = JSON.parse(localStorage.getItem(POS_KEY) || "{}") || {}; } catch (_) { posMapCache = {}; }
    }
    return posMapCache;
  }
  function savePos(key, sec) {
    const m = loadPosMap();
    if (sec <= 3) delete m[key];
    else m[key] = Math.floor(sec);
    const flush = () => { try { localStorage.setItem(POS_KEY, JSON.stringify(m)); } catch (_) {} };
    if (window.SBoxCache) window.SBoxCache.scheduleWrite("audio_pos", flush, 700);
    else flush();
  }

  const audio = document.createElement("audio");
  audio.id = "sbox-global-audio";
  audio.preload = "metadata";
  audio.className = "hidden";
  document.body.appendChild(audio);

  const preAudio = document.createElement("audio");
  preAudio.preload = "metadata";
  preAudio.className = "hidden";
  document.body.appendChild(preAudio);
  let prewarmedKey = "";

  function isSaveData() {
    return Boolean(navigator.connection && navigator.connection.saveData);
  }
  function prewarmAudioTrack(track) {
    if (!track || !track.file || isSaveData() || prewarmedKey === track.key) return;
    prewarmedKey = track.key;
    try {
      preAudio.src = mediaUrl(track.file);
      preAudio.load();
    } catch (_) {}
  }

  const st = {
    queue: [],
    byRun: new Map(),
    current: null,
    role: "owner",
    autoplay: localStorage.getItem(AUTO_KEY) !== "0",
    speed: Number(localStorage.getItem(SPD_KEY) || "1") || 1,
    onNavigateRun: null,
    onToast: null,
    onShareEpisode: null,
    onPlayAudio: null,
    detailBinding: null,
    rssCache: null,
    rssCacheRole: "",
  };
  if (!SPEEDS.includes(st.speed)) st.speed = 1;
  audio.playbackRate = st.speed;

  const bar = document.createElement("div");
  bar.id = "mini-player";
  bar.className = "mini-player hidden";
  bar.setAttribute("role", "region");
  bar.setAttribute("aria-label", "悬浮播客播放器");
  bar.innerHTML = `
    <div class="mp-prog-track" id="mp-prog-track"><div class="mp-prog-fill" id="mp-prog-fill"></div></div>
    <div class="mp-row">
      <button type="button" class="mp-info" id="mp-jump" title="跳转到本期播客">
        <span class="mp-top"><span class="mp-tag mono" id="mp-tag">#00</span><span class="mp-title" id="mp-title"></span></span>
        <span class="mp-time mono" id="mp-time">0:00 / 0:00</span>
      </button>
      <div class="mp-acts">
        <button type="button" class="mp-btn primary" id="mp-play" aria-label="播放/暂停">${svg("play", 17)}</button>
        <button type="button" class="mp-btn" id="mp-next" title="下一期" aria-label="下一期">${svg("next", 17)}</button>
        <button type="button" class="mp-btn ${st.autoplay ? "active" : ""}" id="mp-auto" title="自动连播" aria-label="自动连播">${svg("repeat", 16)}</button>
        <button type="button" class="mp-spd mono" id="mp-spd" title="切换倍速">${st.speed}x</button>
        <button type="button" class="mp-btn" id="mp-close" title="关闭播放器" aria-label="关闭播放器">${svg("close", 17)}</button>
      </div>
    </div>
  `;
  document.body.appendChild(bar);

  const mp = {
    track: bar.querySelector("#mp-prog-track"),
    fill: bar.querySelector("#mp-prog-fill"),
    jump: bar.querySelector("#mp-jump"),
    tag: bar.querySelector("#mp-tag"),
    title: bar.querySelector("#mp-title"),
    time: bar.querySelector("#mp-time"),
    play: bar.querySelector("#mp-play"),
    next: bar.querySelector("#mp-next"),
    auto: bar.querySelector("#mp-auto"),
    spd: bar.querySelector("#mp-spd"),
    close: bar.querySelector("#mp-close"),
  };

  let lastCardPlayingRun = null;
  let lastMpPlaying = null;
  let lastMpKey = "";
  let lastTimeTxt = "";

  function updateCardPlayBtn(rn, playing) {
    if (rn === null || rn === undefined) return;
    document.querySelectorAll(`button[data-play-run="${rn}"]`).forEach((btn) => {
      btn.classList.toggle("playing", playing);
      btn.innerHTML = svg(playing ? "pause" : "audio", 16);
    });
  }

  function syncCardBadges(forceAll) {
    const activeRun = (st.current && !audio.paused) ? st.current.runNumber : null;
    if (!forceAll && activeRun === lastCardPlayingRun) return;
    if (lastCardPlayingRun !== null && lastCardPlayingRun !== activeRun) {
      updateCardPlayBtn(lastCardPlayingRun, false);
    }
    if (activeRun !== null) {
      updateCardPlayBtn(activeRun, true);
    } else if (forceAll) {
      document.querySelectorAll("button[data-play-run].playing").forEach((btn) => {
        btn.classList.remove("playing");
        btn.innerHTML = svg("audio", 16);
      });
    }
    lastCardPlayingRun = activeRun;
  }

  function syncDetailProgressOnly() {
    const b = st.detailBinding;
    if (!b || !st.current || st.current.key !== b.key) return;
    const dur = Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : (b.item.durationSec || 0);
    const cur = audio.currentTime || 0;
    const curTxt = fmtTime(cur);
    if (b._lastCur !== curTxt) { b._lastCur = curTxt; b.curEl.textContent = curTxt; }
    const durTxt = fmtTime(dur);
    if (b._lastDur !== durTxt) { b._lastDur = durTxt; b.durEl.textContent = durTxt; b.rangeEl.max = String(Math.max(1, Math.round(dur))); }
    b.rangeEl.value = String(Math.min(Math.round(dur || 1), Math.round(cur)));
  }

  function syncDetailUI() {
    const b = st.detailBinding;
    if (!b) return;
    const isCur = Boolean(st.current && st.current.key === b.key);
    const playing = isCur && !audio.paused;
    if (b._lastPlaying !== playing) {
      b._lastPlaying = playing;
      b.playBtn.innerHTML = svg(playing ? "pause" : "play", 18);
      b.playBtn.setAttribute("aria-label", playing ? "暂停播客" : "播放播客");
    }
    const dur = isCur && Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : (b.item.durationSec || 0);
    const cur = isCur ? (audio.currentTime || 0) : (loadPosMap()[b.key] || 0);
    b.curEl.textContent = fmtTime(cur);
    b.durEl.textContent = fmtTime(dur);
    b.rangeEl.max = String(Math.max(1, Math.round(dur)));
    b.rangeEl.value = String(Math.min(Math.round(dur || 1), Math.round(cur)));
    b._lastCur = b.curEl.textContent;
    b._lastDur = b.durEl.textContent;
    b.spdBtns.forEach((btn) => btn.classList.toggle("active", Number(btn.dataset.spd) === st.speed));
    b.autoBtn.classList.toggle("active", st.autoplay);
  }

  // Hot path called at ~4Hz on timeupdate: ZERO innerHTML writes, ZERO querySelectorAll, GPU transform only
  function syncProgressUI() {
    const cur = st.current;
    if (!cur) return;
    const dur = Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : (cur.durationSec || 0);
    const ct = audio.currentTime || 0;
    const ratio = dur > 0 ? Math.max(0, Math.min(1, ct / dur)) : 0;
    mp.fill.style.transform = `scaleX(${ratio.toFixed(4)})`;
    const tTxt = `${fmtTime(ct)} / ${fmtTime(dur)}`;
    if (tTxt !== lastTimeTxt) { lastTimeTxt = tTxt; mp.time.textContent = tTxt; }
    syncDetailProgressOnly();
  }

  function syncMiniUI(forceCardScan) {
    const cur = st.current;
    const visible = Boolean(cur);
    bar.classList.toggle("hidden", !visible);
    document.body.classList.toggle("has-mini-player", visible);
    if (!cur) {
      lastMpKey = "";
      lastMpPlaying = null;
      syncCardBadges(Boolean(forceCardScan));
      syncDetailUI();
      return;
    }
    if (lastMpKey !== cur.key) {
      lastMpKey = cur.key;
      mp.tag.textContent = cur.runNumber > 0 ? `#${String(cur.runNumber).padStart(2, "0")}` : "半程";
      mp.title.textContent = cur.title;
    }
    const isPlaying = !audio.paused;
    if (lastMpPlaying !== isPlaying) {
      lastMpPlaying = isPlaying;
      mp.play.innerHTML = svg(isPlaying ? "pause" : "play", 17);
    }
    mp.auto.classList.toggle("active", st.autoplay);
    mp.spd.textContent = `${st.speed}x`;
    syncProgressUI();
    syncCardBadges(Boolean(forceCardScan));
    syncDetailUI();
  }

  function syncPositionState() {
    if (!("mediaSession" in navigator) || typeof navigator.mediaSession.setPositionState !== "function") return;
    if (!st.current) return;
    const dur = Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : 0;
    if (dur <= 0) return;
    const pos = Math.max(0, Math.min(dur, Number(audio.currentTime) || 0));
    const rate = Number(audio.playbackRate) || st.speed || 1;
    try { navigator.mediaSession.setPositionState({ duration: dur, playbackRate: rate, position: pos }); } catch (_) {}
  }

  function buildMediaArtwork(track) {
    const list = [];
    const fallbackWebp = new URL("podcast-cover.webp", location.href).href;
    if (track && track.poster) {
      const pUrl = new URL(track.poster, location.href).href;
      const mime = /\.webp$/i.test(track.poster) ? "image/webp" : /\.jpe?g$/i.test(track.poster) ? "image/jpeg" : "image/png";
      list.push({ src: pUrl, sizes: "1280x720", type: mime });
    }
    list.push({ src: fallbackWebp, sizes: "640x640", type: "image/webp" });
    return list;
  }

  function updateMediaSession() {
    if (!("mediaSession" in navigator) || !st.current) return;
    try {
      const isGuest = st.role === "guest";
      navigator.mediaSession.metadata = new MediaMetadata({
        title: st.current.title,
        artist: isGuest ? "灵感盒 · 精选播客" : "灵感盒 · 私人播客",
        album: st.current.runNumber > 0 ? `第 ${st.current.runNumber} 期` : "半程 18 期大串烧",
        artwork: buildMediaArtwork(st.current),
      });
      navigator.mediaSession.playbackState = audio.paused ? "paused" : "playing";
      navigator.mediaSession.setActionHandler("play", () => audio.play().catch(() => {}));
      navigator.mediaSession.setActionHandler("pause", () => audio.pause());
      navigator.mediaSession.setActionHandler("seekbackward", () => seekBy(-15));
      navigator.mediaSession.setActionHandler("seekforward", () => seekBy(30));
      navigator.mediaSession.setActionHandler("seekto", (details) => {
        if (!details || typeof details.seekTime !== "number" || !Number.isFinite(details.seekTime)) return;
        const dur = Number.isFinite(audio.duration) ? audio.duration : (st.current && st.current.durationSec) || 0;
        const target = Math.max(0, Math.min(dur || 1e9, details.seekTime));
        if (details.fastSeek && typeof audio.fastSeek === "function") {
          try { audio.fastSeek(target); } catch (_) { audio.currentTime = target; }
        } else {
          audio.currentTime = target;
        }
        syncProgressUI();
        syncPositionState();
      });
      navigator.mediaSession.setActionHandler("nexttrack", () => playNext(true));
      navigator.mediaSession.setActionHandler("previoustrack", () => playPrev());
      syncPositionState();
    } catch (_) {}
  }

  function pauseOthers() {
    if (window.SBoxGpuLab) window.SBoxGpuLab.stopAll();
    document.querySelectorAll("video").forEach((v) => { if (!v.paused) { try { v.pause(); } catch (_) {} } });
  }

  function loadTrack(track, autoPlay) {
    if (!track || !track.file) return;
    const same = st.current && st.current.key === track.key;
    st.current = track;
    const targetSrc = mediaUrl(track.file);
    if (!same || !audio.src || !audio.src.endsWith(targetSrc)) {
      audio.src = targetSrc;
      audio.playbackRate = st.speed;
      const saved = loadPosMap()[track.key] || 0;
      const onMeta = () => {
        if (saved > 5 && Number.isFinite(audio.duration) && saved < audio.duration - 12) {
          try { audio.currentTime = saved; } catch (_) {}
        }
        syncMiniUI();
      };
      audio.addEventListener("loadedmetadata", onMeta, { once: true });
    }
    if (autoPlay) {
      pauseOthers();
      audio.playbackRate = st.speed;
      audio.play().catch(() => {});
    }
    updateMediaSession();
    syncMiniUI();
  }

  function togglePlayTrack(track) {
    if (st.current && st.current.key === track.key) {
      if (audio.paused) { pauseOthers(); audio.play().catch(() => {}); }
      else audio.pause();
      syncMiniUI();
      return;
    }
    loadTrack(track, true);
  }

  function playRun(runNumber) {
    const tr = st.byRun.get(Number(runNumber));
    if (tr) togglePlayTrack(tr);
  }

  function prewarmRun(runNumber) {
    const tr = st.byRun.get(Number(runNumber));
    if (tr && (!st.current || st.current.key !== tr.key)) prewarmAudioTrack(tr);
  }

  function seekBy(delta) {
    if (!st.current) return;
    const dur = Number.isFinite(audio.duration) ? audio.duration : (st.current.durationSec || 0);
    audio.currentTime = Math.max(0, Math.min(dur || 1e9, (audio.currentTime || 0) + delta));
    syncProgressUI();
  }

  function setSpeed(spd) {
    st.speed = spd;
    audio.playbackRate = spd;
    try { localStorage.setItem(SPD_KEY, String(spd)); } catch (_) {}
    syncMiniUI();
  }

  function toggleAutoplay() {
    st.autoplay = !st.autoplay;
    try { localStorage.setItem(AUTO_KEY, st.autoplay ? "1" : "0"); } catch (_) {}
    syncMiniUI();
    if (st.onToast) st.onToast(st.autoplay ? "已开启播完自动连播" : "已关闭自动连播");
  }

  function playNext(manual) {
    if (!st.queue.length || !st.current) return;
    const idx = st.queue.findIndex((x) => x.key === st.current.key);
    const nxt = st.queue[idx >= 0 ? (idx + 1) % st.queue.length : 0];
    if (!nxt) return;
    loadTrack(nxt, true);
    if (st.onToast) st.onToast(`${manual ? "切到" : "自动连播"} #${String(nxt.runNumber).padStart(2, "0")}`);
  }

  function playPrev() {
    if (!st.queue.length || !st.current) return;
    const idx = st.queue.findIndex((x) => x.key === st.current.key);
    const prev = st.queue[idx >= 0 ? (idx - 1 + st.queue.length) % st.queue.length : 0];
    if (prev) loadTrack(prev, true);
  }

  function closePlayer() {
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
    st.current = null;
    if ("mediaSession" in navigator) {
      try { navigator.mediaSession.playbackState = "none"; } catch (_) {}
    }
    syncMiniUI(true);
  }

  let lastSaveTs = 0;
  let lastPosStateTs = 0;
  audio.addEventListener("timeupdate", () => {
    syncProgressUI();
    const now = Date.now();
    if (st.current && now - lastSaveTs > 4000) {
      lastSaveTs = now;
      savePos(st.current.key, audio.currentTime || 0);
    }
    if (st.current && now - lastPosStateTs >= 5000) {
      lastPosStateTs = now;
      syncPositionState();
      if (st.autoplay && st.queue.length > 1 && Number.isFinite(audio.duration) && audio.duration > 60 && (audio.duration - (audio.currentTime || 0)) <= 45) {
        const idx = st.queue.findIndex((x) => x.key === st.current.key);
        const nxt = st.queue[idx >= 0 ? (idx + 1) % st.queue.length : 0];
        if (nxt && nxt.key !== st.current.key) prewarmAudioTrack(nxt);
      }
    }
  });
  audio.addEventListener("play", () => {
    pauseOthers();
    if (st.current && st.current.runNumber > 0 && st.onPlayAudio) st.onPlayAudio(st.current.runNumber);
    if ("mediaSession" in navigator) {
      try { navigator.mediaSession.playbackState = "playing"; } catch (_) {}
    }
    syncMiniUI();
    syncPositionState();
  });
  audio.addEventListener("pause", () => {
    if (st.current) savePos(st.current.key, audio.currentTime || 0);
    if ("mediaSession" in navigator) {
      try { navigator.mediaSession.playbackState = "paused"; } catch (_) {}
    }
    syncMiniUI();
    syncPositionState();
  });
  audio.addEventListener("loadedmetadata", () => { syncMiniUI(); syncPositionState(); });
  audio.addEventListener("seeked", () => { syncProgressUI(); syncPositionState(); });
  audio.addEventListener("ratechange", () => { syncPositionState(); });
  audio.addEventListener("ended", () => {
    if (st.current) savePos(st.current.key, 0);
    if (st.autoplay && st.queue.length > 1) playNext(false);
    else syncMiniUI();
  });

  mp.play.addEventListener("click", () => { if (st.current) togglePlayTrack(st.current); });
  mp.next.addEventListener("click", () => playNext(true));
  mp.auto.addEventListener("click", toggleAutoplay);
  mp.spd.addEventListener("click", () => {
    const i = SPEEDS.indexOf(st.speed);
    setSpeed(SPEEDS[(i + 1) % SPEEDS.length]);
  });
  mp.close.addEventListener("click", closePlayer);
  mp.jump.addEventListener("click", () => {
    if (st.current && st.current.runNumber > 0 && st.onNavigateRun) st.onNavigateRun(st.current.runNumber);
  });
  mp.track.addEventListener("click", (ev) => {
    if (!st.current || !Number.isFinite(audio.duration) || audio.duration <= 0) return;
    const rect = mp.track.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
    audio.currentTime = ratio * audio.duration;
    syncProgressUI();
  });

  function setQueue(items, midterm) {
    const q = [];
    const byRun = new Map();
    if (midterm && midterm.audio && midterm.audio.file) {
      q.push({
        key: "midterm",
        runNumber: 0,
        title: midterm.title || "半程 18 期跨期大串烧",
        file: midterm.audio.file,
        durationSec: Number(midterm.audio.duration_sec) || 0,
        driveUrl: midterm.audio.drive_url || "",
      });
    }
    const sorted = (items || []).slice().sort((a, b) => Number(b.run_number) - Number(a.run_number));
    for (const it of sorted) {
      if (it.audio && it.audio.file) {
        const v = it.visual || {};
        const tr = {
          key: `r${it.run_number}`,
          runNumber: Number(it.run_number),
          title: v.short_title || it.topic || `第 ${it.run_number} 期`,
          file: it.audio.file,
          durationSec: Number(it.audio.duration_sec) || 0,
          driveUrl: it.audio.drive_url || "",
          poster: (it.video && it.video.poster) ? mediaUrl(it.video.poster) : (it.cover ? mediaUrl(it.cover) : ""),
        };
        q.push(tr);
        byRun.set(tr.runNumber, tr);
      }
    }
    st.queue = q;
    st.byRun = byRun;
    syncCardBadges(true);
  }

  function mountDetailCard(it, opts) {
    const track = {
      key: `r${it.run_number}`,
      runNumber: Number(it.run_number),
      title: (it.visual && it.visual.short_title) || it.topic || `第 ${it.run_number} 期`,
      file: it.audio.file,
      durationSec: Number(it.audio.duration_sec) || 0,
      driveUrl: it.audio.drive_url || "",
      poster: (it.video && it.video.poster) ? mediaUrl(it.video.poster) : (it.cover ? mediaUrl(it.cover) : ""),
    };
    const showShare = Boolean(opts && opts.canShare && st.onShareEpisode);
    const sec = document.createElement("section");
    sec.className = "media-card";
    sec.id = "audio-card";
    sec.innerHTML = `
      <div class="media-head">
        <div class="media-label">${svg("audio", 16)} 通勤播客${track.durationSec ? " · " + fmtTime(track.durationSec) : ""}</div>
        <div class="pod-head-acts">
          ${track.driveUrl ? `<a class="ext-link" href="${esc(track.driveUrl)}" target="_blank" rel="noopener noreferrer">原音频 ${svg("ext", 13)}</a>` : ""}
          ${showShare ? `<button type="button" class="icon-btn pod-share-btn" data-pod-share title="分享本期播客" aria-label="分享本期播客">${svg("share", 16)}</button>` : ""}
        </div>
      </div>
      <div class="pod-inline">
        <div class="pod-main-row">
          <button type="button" class="pod-play-lg" data-pod-play aria-label="播放播客">${svg("play", 18)}</button>
          <div class="pod-scrub-wrap">
            <input type="range" class="pod-range" min="0" max="${Math.max(1, track.durationSec)}" value="0" aria-label="播放进度">
            <div class="pod-times mono"><span data-pod-cur>0:00</span><span data-pod-dur>${fmtTime(track.durationSec)}</span></div>
          </div>
        </div>
        <div class="audio-controls">
          <div class="seg-group">
            ${SPEEDS.map((s) => `<button type="button" class="seg-btn ${st.speed === s ? "active" : ""}" data-spd="${s}">${s}x</button>`).join("")}
          </div>
          <div style="display:flex;gap:6px;align-items:center;">
            <button type="button" class="pod-auto-pill ${st.autoplay ? "active" : ""}" data-pod-auto>${svg("repeat", 13)} 连播</button>
            <button type="button" class="btn-subtle" data-seek="-15">-15s</button>
            <button type="button" class="btn-subtle" data-seek="30">+30s</button>
          </div>
        </div>
      </div>
    `;
    const playBtn = sec.querySelector("[data-pod-play]");
    const rangeEl = sec.querySelector(".pod-range");
    const curEl = sec.querySelector("[data-pod-cur]");
    const durEl = sec.querySelector("[data-pod-dur]");
    const spdBtns = Array.from(sec.querySelectorAll("[data-spd]"));
    const autoBtn = sec.querySelector("[data-pod-auto]");

    st.detailBinding = { key: track.key, item: track, playBtn, rangeEl, curEl, durEl, spdBtns, autoBtn };

    if (!isSaveData()) {
      const src = mediaUrl(track.file);
      if (!st.current) {
        if (!audio.src || !audio.src.endsWith(src)) { audio.src = src; audio.preload = "metadata"; }
      } else if (st.current.key !== track.key && audio.paused) {
        prewarmAudioTrack(track);
      }
    }

    playBtn.addEventListener("click", () => togglePlayTrack(track));
    const podShareBtn = sec.querySelector("[data-pod-share]");
    if (podShareBtn && st.onShareEpisode) {
      podShareBtn.addEventListener("click", () => st.onShareEpisode(track.runNumber, "audio"));
    }
    rangeEl.addEventListener("input", () => {
      const val = Number(rangeEl.value) || 0;
      if (!st.current || st.current.key !== track.key) loadTrack(track, false);
      try { audio.currentTime = val; } catch (_) {}
      syncProgressUI();
    });
    spdBtns.forEach((btn) => btn.addEventListener("click", () => setSpeed(Number(btn.dataset.spd))));
    autoBtn.addEventListener("click", toggleAutoplay);
    sec.querySelectorAll("[data-seek]").forEach((btn) => btn.addEventListener("click", () => {
      if (!st.current || st.current.key !== track.key) loadTrack(track, false);
      seekBy(Number(btn.dataset.seek));
    }));

    syncDetailUI();
    return sec;
  }

  function clearDetailBinding() {
    st.detailBinding = null;
  }

  async function openRssSheet(apiFn, copyFn, toastFn, roleOverride) {
    try {
      const reqRole = roleOverride || st.role || "owner";
      if (!st.rssCache || st.rssCacheRole !== reqRole) {
        const r = await apiFn("api/rss-link");
        const j = await r.json();
        if (!r.ok || !j.enabled || !j.feed_url) { toastFn("播客订阅暂未开启"); return; }
        st.rssCache = j;
        st.rssCacheRole = j.role || reqRole;
      }
      const { feed_url, apple_url, episode_count } = st.rssCache;
      const isGuest = st.rssCacheRole === "guest" || reqRole === "guest";
      const sheetTitle = isGuest ? "订阅灵感盒播客" : "私人播客订阅";
      const hintText = isGuest
        ? "点 Apple Podcasts 可一键订阅；使用小宇宙或泛用型播客，复制上方链接后在「搜索 / 通过 URL 关注节目」粘贴即可自动追更。"
        : "iOS 跳转后会在后台静默添加，请到播客「资料库 → 节目」查看「灵感盒」；小宇宙或其它播客点复制链接后粘贴关注。";

      let bd = document.getElementById("rss-sheet-backdrop");
      if (!bd) {
        bd = document.createElement("div");
        bd.id = "rss-sheet-backdrop";
        bd.className = "sheet-backdrop";
        bd.innerHTML = `
          <div class="bottom-sheet" role="dialog" aria-modal="true" aria-label="播客订阅源">
            <div class="sheet-handle" aria-hidden="true"></div>
            <div class="sheet-head">
              <h3>${svg("rss", 16)} <span id="rss-sheet-title-txt"></span> <span class="rss-ep-badge mono" id="rss-ep-count"></span></h3>
              <button type="button" class="icon-btn" data-rss-close aria-label="关闭">${svg("close", 17)}</button>
            </div>
            <div class="rss-url-box" id="rss-url-text"></div>
            <div class="rss-actions">
              <button type="button" class="btn-primary" data-rss-copy>复制订阅链接</button>
              <a class="btn-subtle" style="justify-content:center;" data-rss-apple href="#">Apple Podcasts</a>
              <button type="button" class="btn-subtle rss-xyz-btn" data-rss-xyz>小宇宙订阅</button>
            </div>
            <div class="rss-hint" id="rss-apple-hint"></div>
          </div>
        `;
        document.body.appendChild(bd);
        bd.addEventListener("click", (ev) => { if (ev.target === bd) bd.classList.add("hidden"); });
        bd.querySelector("[data-rss-close]").addEventListener("click", () => bd.classList.add("hidden"));
        bd.querySelector("[data-rss-copy]").addEventListener("click", async () => {
          await copyFn(st.rssCache.feed_url);
          toastFn("已复制订阅链接，可在播客「通过 URL 关注节目」粘贴");
          bd.classList.add("hidden");
        });
        bd.querySelector("[data-rss-apple]").addEventListener("click", () => {
          try { copyFn(st.rssCache.feed_url); } catch (_) {}
          toastFn("已触发 Apple Podcasts 并备份复制链接");
        });
        bd.querySelector("[data-rss-xyz]").addEventListener("click", async () => {
          try { await copyFn(st.rssCache.feed_url); } catch (_) {}
          toastFn("已复制 RSS 链接：打开小宇宙 → 搜索栏粘贴即可订阅");
          bd.classList.add("hidden");
        });
      }
      bd.querySelector(".bottom-sheet").setAttribute("aria-label", sheetTitle);
      const titleSpan = bd.querySelector("#rss-sheet-title-txt");
      if (titleSpan) titleSpan.textContent = sheetTitle;
      const hintEl = bd.querySelector("#rss-apple-hint");
      if (hintEl) hintEl.textContent = hintText;
      bd.querySelector("#rss-url-text").textContent = feed_url;
      const epEl = bd.querySelector("#rss-ep-count");
      if (epEl) epEl.textContent = episode_count ? `${episode_count} 期` : "";
      bd.querySelector("[data-rss-apple]").setAttribute("href", apple_url);
      bd.classList.remove("hidden");
    } catch (err) {
      if (err.message !== "auth_required") toastFn("获取订阅链接失败");
    }
  }

  window.SBoxPlayer = {
    configure(opts) {
      st.onNavigateRun = opts.onNavigateRun || null;
      st.onToast = opts.onToast || null;
      st.onShareEpisode = opts.onShareEpisode || null;
      st.onPlayAudio = opts.onPlayAudio || null;
    },
    setRole(role) {
      const next = role === "guest" ? "guest" : "owner";
      if (st.role !== next) {
        st.role = next;
        st.rssCache = null;
        st.rssCacheRole = "";
      }
    },
    clearRssCache() {
      st.rssCache = null;
      st.rssCacheRole = "";
    },
    setQueue,
    mountDetailCard,
    clearDetailBinding,
    playRun,
    prewarmRun,
    pause: () => audio.pause(),
    isPlayingRun: (rn) => Boolean(st.current && !audio.paused && st.current.runNumber === Number(rn)),
    openRssSheet,
    getAudio: () => audio,
  };
})();
