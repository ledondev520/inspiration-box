/* Single-Episode Share Poster (750x1000 Editorial Card + Pure-JS ISO 18004 QR Code + Native WeChat/iOS Sheet). */
(function () {
  /* === Compact ISO/IEC 18004 QR Encoder (Byte Mode, EC Level M, Versions 1-10) === */
  const GF_EXP = new Uint8Array(512);
  const GF_LOG = new Uint8Array(256);
  (function initGF() {
    let x = 1;
    for (let i = 0; i < 255; i++) {
      GF_EXP[i] = x;
      GF_LOG[x] = i;
      x <<= 1;
      if (x & 0x100) x ^= 0x11d;
    }
    for (let i = 255; i < 512; i++) GF_EXP[i] = GF_EXP[i - 255];
  })();

  function gfMul(a, b) { return (a && b) ? GF_EXP[GF_LOG[a] + GF_LOG[b]] : 0; }

  function rsGenPoly(deg) {
    let poly = [1];
    for (let i = 0; i < deg; i++) {
      const next = new Array(poly.length + 1).fill(0);
      const factor = GF_EXP[i];
      for (let j = 0; j < poly.length; j++) {
        next[j] ^= poly[j];
        next[j + 1] ^= gfMul(poly[j], factor);
      }
      poly = next;
    }
    return poly;
  }

  function rsCompute(data, ecLen) {
    const gen = rsGenPoly(ecLen);
    const rem = new Uint8Array(ecLen);
    for (let i = 0; i < data.length; i++) {
      const factor = data[i] ^ rem[0];
      for (let j = 0; j < ecLen - 1; j++) rem[j] = rem[j + 1] ^ gfMul(gen[j + 1], factor);
      rem[ecLen - 1] = gfMul(gen[ecLen], factor);
    }
    return rem;
  }

  // [ver, ecPerBlock, g1Blocks, g1Data, g2Blocks, g2Data, alignCenters]
  const QR_SPEC_M = [
    [1, 10, 1, 16, 0, 0, []],
    [2, 16, 1, 28, 0, 0, [6, 18]],
    [3, 26, 1, 44, 0, 0, [6, 22]],
    [4, 18, 2, 32, 0, 0, [6, 26]],
    [5, 24, 2, 43, 0, 0, [6, 30]],
    [6, 16, 4, 27, 0, 0, [6, 34]],
    [7, 18, 4, 31, 0, 0, [6, 22, 38]],
    [8, 22, 2, 38, 2, 39, [6, 24, 42]],
    [9, 22, 3, 36, 2, 37, [6, 26, 46]],
    [10, 26, 4, 43, 1, 44, [6, 28, 50]],
  ];

  function utf8Bytes(str) {
    if (typeof TextEncoder !== "undefined") return Array.from(new TextEncoder().encode(str));
    return Array.from(unescape(encodeURIComponent(str)), (c) => c.charCodeAt(0));
  }

  function bchFormatM(mask) {
    const d = mask & 7; // EC Level M = 00
    let r = d << 10;
    for (let i = 4; i >= 0; i--) if (r & (1 << (i + 10))) r ^= 0x537 << i;
    return ((d << 10) | r) ^ 0x5412;
  }

  function bchVersion(ver) {
    let r = ver << 12;
    for (let i = 5; i >= 0; i--) if (r & (1 << (i + 12))) r ^= 0x1f25 << i;
    return (ver << 12) | r;
  }

  function maskBit(mask, r, c) {
    switch (mask) {
      case 0: return ((r + c) & 1) === 0;
      case 1: return (r & 1) === 0;
      case 2: return (c % 3) === 0;
      case 3: return ((r + c) % 3) === 0;
      case 4: return (((r >> 1) + Math.floor(c / 3)) & 1) === 0;
      case 5: return ((r * c) % 2 + (r * c) % 3) === 0;
      case 6: return ((((r * c) % 2) + ((r * c) % 3)) & 1) === 0;
      default: return ((((r + c) % 2) + ((r * c) % 3)) & 1) === 0;
    }
  }

  function penaltyScore(grid, n) {
    let score = 0;
    for (let r = 0; r < n; r++) {
      let run = 1;
      for (let c = 1; c < n; c++) {
        if (grid[r][c] === grid[r][c - 1]) {
          if (++run === 5) score += 3;
          else if (run > 5) score += 1;
        } else run = 1;
      }
    }
    for (let c = 0; c < n; c++) {
      let run = 1;
      for (let r = 1; r < n; r++) {
        if (grid[r][c] === grid[r - 1][c]) {
          if (++run === 5) score += 3;
          else if (run > 5) score += 1;
        } else run = 1;
      }
    }
    for (let r = 0; r < n - 1; r++) {
      for (let c = 0; c < n - 1; c++) {
        const v = grid[r][c];
        if (v === grid[r][c + 1] && v === grid[r + 1][c] && v === grid[r + 1][c + 1]) score += 3;
      }
    }
    let dark = 0;
    for (let r = 0; r < n; r++) for (let c = 0; c < n; c++) if (grid[r][c]) dark++;
    score += Math.floor(Math.abs((dark * 100) / (n * n) - 50) / 5) * 10;
    return score;
  }

  function encodeQR(text) {
    const bytes = utf8Bytes(String(text || ""));
    let spec = null;
    for (const s of QR_SPEC_M) {
      const cap = s[2] * s[3] + s[4] * s[5];
      const hdrBytes = s[0] >= 10 ? 3 : 2; // 4-bit mode + 8/16-bit len + 4-bit term ~= 2 or 3 bytes
      if (bytes.length + hdrBytes <= cap) { spec = s; break; }
    }
    if (!spec) throw new Error("qr_text_too_long");
    const [ver, ecLen, g1B, g1D, g2B, g2D, align] = spec;
    const totalData = g1B * g1D + g2B * g2D;
    const n = ver * 4 + 17;

    // 1. Build data bit stream (Byte mode 0100)
    const bits = [];
    const pushBits = (val, len) => { for (let i = len - 1; i >= 0; i--) bits.push((val >> i) & 1); };
    pushBits(4, 4);
    pushBits(bytes.length, ver >= 10 ? 16 : 8);
    for (const b of bytes) pushBits(b, 8);
    for (let i = 0; i < 4 && bits.length < totalData * 8; i++) bits.push(0);
    while (bits.length % 8 !== 0) bits.push(0);
    const dataCw = [];
    for (let i = 0; i < bits.length; i += 8) {
      let v = 0;
      for (let j = 0; j < 8; j++) v = (v << 1) | bits[i + j];
      dataCw.push(v);
    }
    const pads = [0xec, 0x11];
    for (let pi = 0; dataCw.length < totalData; pi++) dataCw.push(pads[pi & 1]);

    // 2. Split into RS blocks & interleave
    const dBlocks = [];
    const eBlocks = [];
    let off = 0;
    for (let i = 0; i < g1B; i++) { const sl = dataCw.slice(off, off + g1D); off += g1D; dBlocks.push(sl); eBlocks.push(rsCompute(sl, ecLen)); }
    for (let i = 0; i < g2B; i++) { const sl = dataCw.slice(off, off + g2D); off += g2D; dBlocks.push(sl); eBlocks.push(rsCompute(sl, ecLen)); }
    const maxD = Math.max(g1D, g2D);
    const finalBits = [];
    for (let i = 0; i < maxD; i++) {
      for (const blk of dBlocks) if (i < blk.length) for (let b = 7; b >= 0; b--) finalBits.push((blk[i] >> b) & 1);
    }
    for (let i = 0; i < ecLen; i++) {
      for (const eb of eBlocks) for (let b = 7; b >= 0; b--) finalBits.push((eb[i] >> b) & 1);
    }

    // 3. Place function patterns
    const base = Array.from({ length: n }, () => new Uint8Array(n));
    const isFunc = Array.from({ length: n }, () => new Uint8Array(n));
    const setF = (r, c, v) => { if (r >= 0 && r < n && c >= 0 && c < n) { base[r][c] = v ? 1 : 0; isFunc[r][c] = 1; } };

    const drawFinder = (tr, tc) => {
      for (let dr = -1; dr <= 7; dr++) {
        for (let dc = -1; dc <= 7; dc++) {
          const on = (dr >= 0 && dr <= 6 && dc >= 0 && dc <= 6) &&
            (dr === 0 || dr === 6 || dc === 0 || dc === 6 || (dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4));
          setF(tr + dr, tc + dc, on ? 1 : 0);
        }
      }
    };
    drawFinder(0, 0);
    drawFinder(0, n - 7);
    drawFinder(n - 7, 0);

    for (let i = 8; i < n - 8; i++) {
      setF(6, i, (i & 1) === 0 ? 1 : 0);
      setF(i, 6, (i & 1) === 0 ? 1 : 0);
    }

    for (const ar of align) {
      for (const ac of align) {
        if ((ar === 6 && ac === 6) || (ar === 6 && ac === n - 7) || (ar === n - 7 && ac === 6)) continue;
        for (let dr = -2; dr <= 2; dr++) {
          for (let dc = -2; dc <= 2; dc++) {
            const d = Math.max(Math.abs(dr), Math.abs(dc));
            setF(ar + dr, ac + dc, d !== 1 ? 1 : 0);
          }
        }
      }
    }

    // Reserve format & dark module
    for (let i = 0; i <= 8; i++) {
      if (!isFunc[8][i]) setF(8, i, 0);
      if (!isFunc[i][8]) setF(i, 8, 0);
    }
    for (let i = n - 8; i < n; i++) {
      setF(8, i, 0);
      if (i > n - 8) setF(i, 8, 0);
    }
    setF(4 * ver + 9, 8, 1);

    if (ver >= 7) {
      const vb = bchVersion(ver);
      for (let i = 0; i < 18; i++) {
        const bit = (vb >> i) & 1;
        const a = Math.floor(i / 3), b = n - 11 + (i % 3);
        setF(b, a, bit);
        setF(a, b, bit);
      }
    }

    // 4. Place data bits in upward/downward zigzag
    let bi = 0;
    for (let right = n - 1; right >= 1; right -= 2) {
      if (right === 6) right = 5;
      const upward = (((right + 1) >> 1) & 1) === 0;
      for (let step = 0; step < n; step++) {
        const r = upward ? (n - 1 - step) : step;
        for (let j = 0; j < 2; j++) {
          const c = right - j;
          if (!isFunc[r][c]) {
            base[r][c] = bi < finalBits.length ? finalBits[bi++] : 0;
          }
        }
      }
    }

    // 5. Evaluate 8 masks & pick lowest penalty
    let bestGrid = null;
    let bestScore = Infinity;
    for (let m = 0; m < 8; m++) {
      const g = base.map((row, r) => {
        const out = new Uint8Array(row);
        for (let c = 0; c < n; c++) if (!isFunc[r][c] && maskBit(m, r, c)) out[c] ^= 1;
        return out;
      });
      const fb = bchFormatM(m);
      const r8c = [0, 1, 2, 3, 4, 5, 7, 8];
      const c8r = [7, 5, 4, 3, 2, 1, 0];
      for (let i = 0; i < 8; i++) g[8][r8c[i]] = (fb >> (14 - i)) & 1;
      for (let i = 0; i < 7; i++) g[c8r[i]][8] = (fb >> (6 - i)) & 1;
      for (let i = 0; i < 7; i++) g[n - 1 - i][8] = (fb >> (14 - i)) & 1;
      for (let i = 0; i < 8; i++) g[8][n - 8 + i] = (fb >> (7 - i)) & 1;
      const sc = penaltyScore(g, n);
      if (sc < bestScore) { bestScore = sc; bestGrid = g; }
    }
    return { size: n, grid: bestGrid };
  }

  /* === 750x1000 Editorial Share Poster Canvas Renderer === */
  function roundRectPath(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  }

  function wrapLines(ctx, text, maxW, maxLines) {
    const clean = String(text || "").replace(/\s+/g, " ").trim();
    if (!clean) return [];
    const lines = [];
    let cur = "";
    for (const ch of Array.from(clean)) {
      const cand = cur + ch;
      if (ctx.measureText(cand).width > maxW && cur) {
        lines.push(cur);
        if (lines.length >= maxLines) {
          lines[maxLines - 1] = lines[maxLines - 1].slice(0, -1) + "...";
          return lines;
        }
        cur = ch;
      } else {
        cur = cand;
      }
    }
    if (cur) lines.push(cur);
    return lines;
  }

  function loadImage(src) {
    return new Promise((resolve) => {
      if (!src) { resolve(null); return; }
      const img = new Image();
      img.onload = () => resolve(img);
      img.onerror = () => resolve(null);
      img.src = src;
    });
  }

  async function renderPosterCanvas(it, shareUrl, opts) {
    const H = window.SBoxHelpers || {};
    const PILLAR_LABEL = H.PILLAR_LABEL || { money: "副业收钱", ai: "AI 与提效", decision: "决策算账", sport: "耐力运动" };
    const fmtDur = H.fmtDur || ((s) => (s > 0 ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}` : ""));
    const v = it.visual || {};
    const pillar = PILLAR_LABEL[v.pillar] || "精选拆解";
    const title = String(v.short_title || it.topic || `第 ${it.run_number} 期`).trim();
    const stat = (v.card_stat && typeof v.card_stat === "object" && v.card_stat.value) ? v.card_stat : null;
    const rawHook = String(v.share_hook || "").trim();
    const fyOne = String(v.for_you_one || "").trim();
    const rawSum = String(it.summary || "").replace(/\s+/g, " ").trim();
    const summary = rawHook || (fyOne.length >= 28 ? fyOne : (rawSum || fyOne));
    const actions = Array.isArray(v.for_you) ? v.for_you.slice(0, 3) : [];
    const audioDur = (it.audio && it.audio.duration_sec) ? fmtDur(it.audio.duration_sec) : "";
    const videoDur = (it.video && it.video.duration_sec) ? fmtDur(it.video.duration_sec) : "";
    const flowImg = it.flow_media && Array.isArray(it.flow_media.images) && it.flow_media.images[0] && it.flow_media.images[0].file;
    const coverFile = it.cover || flowImg || (it.video && it.video.poster) || (Array.isArray(it.images) && it.images[0] && it.images[0].file) || "";
    const slideCoverFile = (it.slides && Array.isArray(it.slides.pages) && it.slides.pages[0] && it.slides.pages[0].file) || "";
    const mUrl = (f) => (H.mediaUrl ? H.mediaUrl(f) : `media/${encodeURIComponent(f)}`);
    let img = coverFile ? await loadImage(mUrl(coverFile)) : null;
    if (img && img.naturalHeight > img.naturalWidth * 1.1 && slideCoverFile) {
      const slideImg = await loadImage(mUrl(slideCoverFile));
      if (slideImg && slideImg.naturalWidth >= slideImg.naturalHeight) img = slideImg;
    }

    const W = 750, HT = 1000;
    const canvas = document.createElement("canvas");
    canvas.width = W;
    canvas.height = HT;
    const ctx = canvas.getContext("2d");
    const fontSans = '-apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif';

    // Outer warm paper background + clean inner editorial card
    ctx.fillStyle = "#f2f1ec";
    ctx.fillRect(0, 0, W, HT);
    roundRectPath(ctx, 28, 28, W - 56, HT - 56, 28);
    ctx.fillStyle = "#ffffff";
    ctx.fill();
    ctx.strokeStyle = "#e4e3dc";
    ctx.lineWidth = 2;
    ctx.stroke();

    // Header: Brand mark + title + episode badge
    const padX = 64;
    ctx.strokeStyle = "#1d4d3a";
    ctx.lineWidth = 2.6;
    roundRectPath(ctx, padX, 62, 30, 30, 7);
    ctx.stroke();
    roundRectPath(ctx, padX + 8, 70, 14, 14, 3);
    ctx.fillStyle = "rgba(29, 77, 58, 0.14)";
    ctx.fill();
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(padX + 15, 77, 2.5, 0, Math.PI * 2);
    ctx.fillStyle = "#1d4d3a";
    ctx.fill();

    ctx.fillStyle = "#171717";
    ctx.font = `600 24px ${fontSans}`;
    ctx.textBaseline = "middle";
    ctx.fillText("灵感盒", padX + 42, 78);

    const badgeText = `第 ${it.run_number} 期 · ${pillar}`;
    ctx.font = `600 20px ${fontSans}`;
    const bw = ctx.measureText(badgeText).width + 28;
    roundRectPath(ctx, W - padX - bw, 58, bw, 38, 19);
    ctx.fillStyle = "#eef4f1";
    ctx.fill();
    ctx.fillStyle = "#1d4d3a";
    ctx.fillText(badgeText, W - padX - bw + 14, 78);

    // Visual Stage (622 x 308)
    const stageX = padX, stageY = 118, stageW = W - padX * 2, stageH = 308;
    ctx.save();
    roundRectPath(ctx, stageX, stageY, stageW, stageH, 20);
    ctx.clip();
    if (img && img.naturalWidth > 0) {
      const scale = Math.max(stageW / img.naturalWidth, stageH / img.naturalHeight);
      const dw = img.naturalWidth * scale;
      const dh = img.naturalHeight * scale;
      ctx.drawImage(img, stageX + (stageW - dw) / 2, stageY + (stageH - dh) / 2, dw, dh);
      const grad = ctx.createLinearGradient(0, stageY + stageH - 104, 0, stageY + stageH);
      grad.addColorStop(0, "rgba(0,0,0,0)");
      grad.addColorStop(1, "rgba(0,0,0,0.42)");
      ctx.fillStyle = grad;
      ctx.fillRect(stageX, stageY + stageH - 104, stageW, 104);
    } else {
      ctx.fillStyle = "#f4f6f3";
      ctx.fillRect(stageX, stageY, stageW, stageH);
      ctx.fillStyle = "#1d4d3a";
      ctx.font = `600 18px ${fontSans}`;
      ctx.textBaseline = "top";
      ctx.fillText("本期核心看点", stageX + 30, stageY + 24);
      const pts = actions.length ? actions : [summary || title];
      let py = stageY + 62;
      ctx.font = `500 21px ${fontSans}`;
      pts.slice(0, 3).forEach((line, idx) => {
        const wrapped = wrapLines(ctx, line, stageW - 96, 2);
        ctx.fillStyle = "#1d4d3a";
        ctx.fillText(`0${idx + 1}`, stageX + 30, py);
        ctx.fillStyle = "#222220";
        wrapped.forEach((wl) => {
          ctx.fillText(wl, stageX + 70, py);
          py += 30;
        });
        py += 10;
      });
    }
    ctx.restore();

    roundRectPath(ctx, stageX, stageY, stageW, stageH, 20);
    ctx.strokeStyle = "#e4e3dc";
    ctx.lineWidth = 1.5;
    ctx.stroke();

    // Media pill inside visual corner
    const mediaTag = (opts && opts.focus === "audio" && audioDur)
      ? `通勤播客 · ${audioDur}`
      : (audioDur ? `通勤播客 · ${audioDur}` : (videoDur ? `精讲短片 · ${videoDur}` : "深度拆解"));
    ctx.font = `600 19px ${fontSans}`;
    const mw = ctx.measureText(mediaTag).width + 26;
    roundRectPath(ctx, stageX + 18, stageY + stageH - 50, mw, 36, 18);
    ctx.fillStyle = img ? "rgba(18, 22, 20, 0.78)" : "#1d4d3a";
    ctx.fill();
    ctx.fillStyle = "#ffffff";
    ctx.textBaseline = "middle";
    ctx.fillText(mediaTag, stageX + 31, stageY + stageH - 32);

    // Title
    ctx.textBaseline = "top";
    ctx.fillStyle = "#141413";
    ctx.font = `700 34px ${fontSans}`;
    const titleLines = wrapLines(ctx, title, stageW, 2);
    let ty = stageY + stageH + 26;
    for (const line of titleLines) {
      ctx.fillText(line, padX, ty);
      ty += 45;
    }

    // Hardcore Data Highlight Strip (card_stat)
    const divY = 754;
    if (stat) {
      const statVal = String(stat.value || "").trim();
      const statLbl = String(stat.label || "").trim();
      const boxY = ty + 10;
      const boxH = 52;
      roundRectPath(ctx, padX, boxY, stageW, boxH, 12);
      ctx.fillStyle = "#eef4f1";
      ctx.fill();
      ctx.strokeStyle = "#d4e3db";
      ctx.lineWidth = 1.2;
      ctx.stroke();
      roundRectPath(ctx, padX, boxY, 5, boxH, 3);
      ctx.fillStyle = "#1d4d3a";
      ctx.fill();

      ctx.textBaseline = "middle";
      ctx.fillStyle = "#1d4d3a";
      ctx.font = `700 22px ${fontSans}`;
      const valMaxW = stageW * 0.44;
      let valTxt = statVal;
      while (ctx.measureText(valTxt).width > valMaxW && valTxt.length > 4) valTxt = valTxt.slice(0, -1);
      if (valTxt !== statVal) valTxt += "...";
      const valW = ctx.measureText(valTxt).width;
      ctx.fillText(valTxt, padX + 18, boxY + boxH / 2 + 1);

      if (statLbl) {
        ctx.fillStyle = "#3f5349";
        ctx.font = `500 18px ${fontSans}`;
        const lblX = padX + 18 + valW + 14;
        const lblMaxW = padX + stageW - 14 - lblX;
        if (lblMaxW > 80) {
          const lblLines = wrapLines(ctx, statLbl, lblMaxW, 1);
          if (lblLines[0]) ctx.fillText(lblLines[0], lblX, boxY + boxH / 2 + 1);
        }
      }
      ty = boxY + boxH + 18;
    } else {
      ty += 12;
    }

    // Golden Share Hook Paragraph (auto-fitted cleanly above divider)
    ctx.textBaseline = "top";
    ctx.fillStyle = "#383834";
    ctx.font = `400 23px ${fontSans}`;
    const lineH = 35;
    const availH = (divY - 16) - ty;
    const maxHookLines = Math.max(2, Math.min(4, Math.floor(availH / lineH)));
    const sumLines = wrapLines(ctx, summary || "打开即可直接收听播客、查看信息图与核心拆解。", stageW, maxHookLines);
    for (const line of sumLines) {
      ctx.fillText(line, padX, ty);
      ty += lineH;
    }

    // Divider
    ctx.strokeStyle = "#e8e7e1";
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(padX, divY);
    ctx.lineTo(W - padX, divY);
    ctx.stroke();

    // Bottom QR Footer
    const qr = encodeQR(shareUrl);
    const qrBox = 164;
    const qrQuiet = 10;
    const modPx = Math.floor((qrBox - qrQuiet * 2) / qr.size);
    const actualQr = modPx * qr.size;
    const qrX = W - padX - qrBox;
    const qrY = divY + 24;

    roundRectPath(ctx, qrX, qrY, qrBox, qrBox, 14);
    ctx.fillStyle = "#ffffff";
    ctx.fill();
    ctx.strokeStyle = "#e4e3dc";
    ctx.lineWidth = 1.5;
    ctx.stroke();

    const startX = qrX + Math.floor((qrBox - actualQr) / 2);
    const startY = qrY + Math.floor((qrBox - actualQr) / 2);
    ctx.fillStyle = "#111111";
    for (let r = 0; r < qr.size; r++) {
      for (let c = 0; c < qr.size; c++) {
        if (qr.grid[r][c]) ctx.fillRect(startX + c * modPx, startY + r * modPx, modPx, modPx);
      }
    }

    // Left footer prompt
    ctx.fillStyle = "#141413";
    ctx.font = `700 26px ${fontSans}`;
    ctx.fillText("长按识别二维码", padX, qrY + 20);
    ctx.fillStyle = "#52524e";
    ctx.font = `400 21px ${fontSans}`;
    const cta = audioDur ? "免登录直接听播客 · 看完整拆解" : "免登录直达本期 · 看图卡与交互";
    ctx.fillText(cta, padX, qrY + 62);
    ctx.fillStyle = "#8a8982";
    ctx.font = `500 18px ${fontSans}`;
    ctx.fillText("example.com/box · 只读分享", padX, qrY + 114);

    return canvas;
  }

  /* === Share Bottom Sheet Controller === */
  let curShareUrl = "";
  let curShareText = "";
  let curPosterBlob = null;
  let curPosterObjUrl = "";
  let curPosterFilename = "inspiration-box-share.png";
  let sheetBound = false;

  function revokePosterUrl() {
    if (curPosterObjUrl) {
      try { URL.revokeObjectURL(curPosterObjUrl); } catch (_) {}
      curPosterObjUrl = "";
    }
  }

  function ensureSheetBound(showToast, copyText, icon) {
    if (sheetBound) return;
    sheetBound = true;
    const bd = document.getElementById("share-sheet-backdrop");
    const closeBtn = document.getElementById("share-sheet-close");
    const sendBtn = document.getElementById("share-poster-send");
    const copyBtn = document.getElementById("share-link-copy");
    if (!bd) return;
    if (closeBtn && icon) closeBtn.innerHTML = icon("trash", 17);
    const close = () => {
      bd.classList.add("hidden");
      bd.setAttribute("aria-hidden", "true");
    };
    closeBtn?.addEventListener("click", close);
    bd.addEventListener("click", (ev) => { if (ev.target === bd) close(); });
    window.addEventListener("keydown", (ev) => { if (ev.key === "Escape" && !bd.classList.contains("hidden")) close(); });

    sendBtn?.addEventListener("click", async () => {
      if (!curPosterBlob) return;
      try {
        const file = new File([curPosterBlob], curPosterFilename, { type: "image/png" });
        if (navigator.canShare && navigator.canShare({ files: [file] })) {
          await navigator.share({ files: [file], title: "灵感盒分享" });
          return;
        }
      } catch (err) {
        if (err && err.name === "AbortError") return;
      }
      const u = URL.createObjectURL(curPosterBlob);
      const a = document.createElement("a");
      a.href = u;
      a.download = curPosterFilename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(u), 3000);
      if (showToast) showToast("海报已保存，可直接发微信");
    });

    copyBtn?.addEventListener("click", async () => {
      if (!curShareUrl) return;
      try {
        await copyText(curShareText || curShareUrl);
        if (showToast) showToast("已复制推荐语和直达链接");
      } catch (_) {
        if (showToast) showToast("复制失败，请重试");
      }
    });
  }

  function buildShortShareUrl(runNumber, shareToken, focus) {
    const baseDir = location.pathname.endsWith("/") ? location.pathname : location.pathname.replace(/[^/]*$/, "");
    const q = new URLSearchParams({ t: shareToken });
    if (focus === "audio") q.set("focus", "audio");
    return `${location.origin}${baseDir}s/${runNumber}?${q.toString()}`;
  }

  async function openShareSheet(it, ctx) {
    const { getShareToken, showToast, copyText, icon, focus } = ctx || {};
    ensureSheetBound(showToast, copyText, icon);
    const bd = document.getElementById("share-sheet-backdrop");
    const titleEl = document.getElementById("share-sheet-title");
    const imgEl = document.getElementById("share-poster-img");
    const loadingEl = document.getElementById("share-poster-loading");
    if (!bd || !imgEl) return;

    let tok = "";
    try { tok = await getShareToken(); } catch (_) {}
    if (!tok) {
      if (showToast) showToast("分享功能未开启");
      return;
    }

    const v = it.visual || {};
    const stitle = String(v.short_title || it.topic || `第 ${it.run_number} 期`).trim();
    const one = String(v.share_hook || v.for_you_one || it.summary || "").trim();
    curShareUrl = buildShortShareUrl(it.run_number, tok, focus);
    curShareText = `《${stitle}》\n${one ? one + "\n" : ""}${curShareUrl}`;
    curPosterFilename = `灵感盒-第${String(it.run_number).padStart(2, "0")}期.png`;
    curPosterBlob = null;

    if (titleEl) titleEl.textContent = focus === "audio" ? `分享第 ${it.run_number} 期播客` : `分享第 ${it.run_number} 期`;
    imgEl.classList.add("hidden");
    if (loadingEl) loadingEl.classList.remove("hidden");
    bd.classList.remove("hidden");
    bd.setAttribute("aria-hidden", "false");

    try {
      const canvas = await renderPosterCanvas(it, curShareUrl, { focus });
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
      if (!blob) throw new Error("blob_failed");
      revokePosterUrl();
      curPosterBlob = blob;
      curPosterObjUrl = URL.createObjectURL(blob);
      imgEl.src = curPosterObjUrl;
      imgEl.alt = `${stitle} 分享海报`;
      imgEl.classList.remove("hidden");
      if (loadingEl) loadingEl.classList.add("hidden");
    } catch (_) {
      if (loadingEl) loadingEl.textContent = "海报生成失败，可直接复制下方链接";
    }
  }

  function closeShareSheet() {
    const bd = document.getElementById("share-sheet-backdrop");
    if (!bd) return;
    bd.classList.add("hidden");
    bd.setAttribute("aria-hidden", "true");
  }

  window.SBoxShare = {
    encodeQR,
    renderPosterCanvas,
    buildShortShareUrl,
    openShareSheet,
    closeShareSheet,
  };
})();
