(() => {
  'use strict';

  const THEMES = {
    light: {
      bg: '#faf7fd',
      grid: 'rgba(101, 67, 164, 0.065)',
      axis: 'rgba(73, 64, 79, 0.22)',
      axisText: '#68616f',
      clusterText: 'rgba(21, 18, 25, 0.42)',
      contourPosFill: 'rgba(138, 75, 24, 0.045)',
      contourPosLine: 'rgba(138, 75, 24, 0.26)',
      contourPosStrong: 'rgba(138, 75, 24, 0.44)',
      contourNegLine: 'rgba(159, 52, 93, 0.26)',
      linkAmbient: 'rgba(73, 64, 79, 0.09)',
      linkTaste: '#8a4b18',
      linkTasteHalo: 'rgba(138, 75, 24, 0.14)',
      linkLineage: '#6543a4',
      linkFallback: 'rgba(104, 97, 111, 0.52)',
      geodesicLine: '#6543a4',
      geodesicHalo: 'rgba(101, 67, 164, 0.16)',
      watchedFill: '#8a4b18',
      watchedStroke: '#faf7fd',
      unwatchedFill: '#fdfcfe',
      unwatchedStroke: '#68616f',
      topPickFill: '#6543a4',
      watchlistRing: '#21566d',
      selectedRing: '#6543a4',
      lensFill: 'rgba(101, 67, 164, 0.06)',
      lensStroke: 'rgba(101, 67, 164, 0.65)',
      posterBorder: '#bdb1cc',
      posterWatchedBorder: '#8a4b18',
      posterSelectedBorder: '#6543a4',
      posterBg: '#f5f1f8',
      posterShadow: 'rgba(21, 18, 25, 0.24)',
      posterHoverShadow: 'rgba(21, 18, 25, 0.38)',
      posterInnerBorder: 'rgba(15, 12, 20, 0.45)',
      labelBg: 'rgba(253, 252, 254, 0.95)',
      labelBorder: 'rgba(101, 67, 164, 0.30)',
      labelText: '#151219'
    },
    dark: {
      bg: '#111a24',
      grid: 'rgba(144, 198, 211, 0.06)',
      axis: 'rgba(144, 198, 211, 0.22)',
      axisText: '#a9bbc4',
      clusterText: 'rgba(208, 221, 229, 0.40)',
      contourPosFill: 'rgba(212, 162, 106, 0.06)',
      contourPosLine: 'rgba(212, 162, 106, 0.30)',
      contourPosStrong: 'rgba(212, 162, 106, 0.50)',
      contourNegLine: 'rgba(239, 180, 181, 0.30)',
      linkAmbient: 'rgba(144, 198, 211, 0.08)',
      linkTaste: '#d4a26a',
      linkTasteHalo: 'rgba(212, 162, 106, 0.16)',
      linkLineage: '#90c6d3',
      linkFallback: 'rgba(169, 187, 196, 0.45)',
      geodesicLine: '#90c6d3',
      geodesicHalo: 'rgba(144, 198, 211, 0.20)',
      watchedFill: '#d4a26a',
      watchedStroke: '#111a24',
      unwatchedFill: '#1a2634',
      unwatchedStroke: '#7b97a6',
      topPickFill: '#7eb5c4',
      watchlistRing: '#7dbfa3',
      selectedRing: '#90c6d3',
      lensFill: 'rgba(126, 181, 196, 0.08)',
      lensStroke: 'rgba(144, 198, 211, 0.72)',
      posterBorder: '#374e5e',
      posterWatchedBorder: '#d4a26a',
      posterSelectedBorder: '#90c6d3',
      posterBg: '#1a2634',
      posterShadow: 'rgba(2, 6, 14, 0.62)',
      posterHoverShadow: 'rgba(2, 6, 14, 0.84)',
      posterInnerBorder: 'rgba(4, 8, 16, 0.78)',
      labelBg: 'rgba(19, 28, 39, 0.94)',
      labelBorder: 'rgba(126, 181, 196, 0.42)',
      labelText: '#edf5f8'
    }
  };

  function safePosterUrl(raw) {
    if (!raw) return null;
    try {
      const origin = typeof location !== 'undefined' ? location.origin : 'https://kineto.test';
      const protocol = typeof location !== 'undefined' ? location.protocol : 'https:';
      const url = new URL(raw, origin);
      if (url.protocol !== 'https:' && !(url.origin === origin && url.protocol === protocol)) {
        return null;
      }
      return url.href;
    } catch (_) {
      return null;
    }
  }

  /**
   * Evaluate a continuous RBF preference scalar field over [-1.18, 1.18]^2
   * and extract marching-squares isoline segments for topographic taste contours.
   */
  function buildContourField(points, gridSize = 36) {
    const min = -1.18;
    const max = 1.18;
    const span = max - min;
    const step = span / (gridSize - 1);
    const values = new Float32Array(gridSize * gridSize);

    const sources = points.filter(p => Number.isFinite(p.x) && Number.isFinite(p.y));
    if (!sources.length) return {gridSize, min, max, step, values, levels: []};

    const sigma = 0.28;
    const invTwoSigma2 = 1 / (2 * sigma * sigma);

    for (let gy = 0; gy < gridSize; gy++) {
      const wy = min + gy * step;
      for (let gx = 0; gx < gridSize; gx++) {
        const wx = min + gx * step;
        let num = 0;
        let den = 0.35; // gentle neutral prior so empty regions relax to 0.5
        for (let i = 0; i < sources.length; i++) {
          const p = sources[i];
          const dx = wx - p.x;
          const dy = wy - p.y;
          const d2 = dx * dx + dy * dy;
          if (d2 > 0.72) continue;
          const w = Math.exp(-d2 * invTwoSigma2) * (p.is_watched ? 1.45 : 0.75);
          const signal = p.is_watched && Number.isFinite(p.rating) && p.rating > 0
            ? Math.max(0, Math.min(1, (p.rating - 1) / 4))
            : (Number.isFinite(p.rating_contrast) ? p.rating_contrast : 0.5);
          num += w * (signal - 0.5);
          den += w;
        }
        values[gy * gridSize + gx] = 0.5 + num / den;
      }
    }

    const thresholds = [
      {level: 0.58, kind: 'pos', strong: false},
      {level: 0.66, kind: 'pos', strong: false},
      {level: 0.74, kind: 'pos', strong: true},
      {level: 0.82, kind: 'pos', strong: true},
      {level: 0.38, kind: 'neg', strong: false},
      {level: 0.30, kind: 'neg', strong: true}
    ];

    const levels = thresholds.map(cfg => {
      const segments = [];
      const thr = cfg.level;
      for (let gy = 0; gy < gridSize - 1; gy++) {
        const y0 = min + gy * step;
        const y1 = y0 + step;
        for (let gx = 0; gx < gridSize - 1; gx++) {
          const x0 = min + gx * step;
          const x1 = x0 + step;
          const v00 = values[gy * gridSize + gx];
          const v10 = values[gy * gridSize + gx + 1];
          const v11 = values[(gy + 1) * gridSize + gx + 1];
          const v01 = values[(gy + 1) * gridSize + gx];

          const pts = [];
          const interp = (a, b, va, vb) => {
            const d = vb - va;
            const t = Math.abs(d) > 1e-6 ? (thr - va) / d : 0.5;
            return a + Math.max(0, Math.min(1, t)) * (b - a);
          };

          if ((v00 < thr) !== (v10 < thr)) pts.push([interp(x0, x1, v00, v10), y0]);
          if ((v10 < thr) !== (v11 < thr)) pts.push([x1, interp(y0, y1, v10, v11)]);
          if ((v11 < thr) !== (v01 < thr)) pts.push([interp(x1, x0, v11, v01), y1]);
          if ((v01 < thr) !== (v00 < thr)) pts.push([x0, interp(y1, y0, v01, v00)]);

          if (pts.length === 2) {
            segments.push(pts[0][0], pts[0][1], pts[1][0], pts[1][1]);
          } else if (pts.length === 4) {
            segments.push(pts[0][0], pts[0][1], pts[1][0], pts[1][1]);
            segments.push(pts[2][0], pts[2][1], pts[3][0], pts[3][1]);
          }
        }
      }
      return {...cfg, segments};
    }).filter(entry => entry.segments.length > 0);

    return {gridSize, min, max, step, values, levels};
  }

  /**
   * Query visible films within a circular Magnetic Lens in world space.
   */
  function queryMagneticLens(points, worldX, worldY, worldRadius, limit = 8) {
    const r2 = worldRadius * worldRadius;
    const inside = [];
    for (const pt of points) {
      const dx = pt.x - worldX;
      const dy = pt.y - worldY;
      const d2 = dx * dx + dy * dy;
      if (d2 <= r2) inside.push({node: pt.node, dist: Math.sqrt(d2)});
    }
    inside.sort((a, b) => a.dist - b.dist || a.node.id.localeCompare(b.node.id));
    return inside.slice(0, limit).map(entry => entry.node);
  }

  /**
   * Select non-overlapping poster tiles: key landmarks at macro zoom,
   * smoothly revealing all nearby posters as the user zooms in.
   */
  function selectLandmarkPosters(screenPoints, {
    width,
    height,
    zoom,
    selectedId,
    connectedSet,
    geodesicSet,
    topPickSet,
    posterW,
    posterH
  }) {
    const budget = zoom < 1.35 ? 16 : zoom < 2.4 ? 32 : zoom < 4.5 ? 56 : 84;
    const priority = [...screenPoints].sort((a, b) =>
      Number(b.node.id === selectedId) - Number(a.node.id === selectedId) ||
      Number(geodesicSet.has(b.node.id)) - Number(geodesicSet.has(a.node.id)) ||
      Number(connectedSet.has(b.node.id)) - Number(connectedSet.has(a.node.id)) ||
      Number(topPickSet.has(b.node.id)) - Number(topPickSet.has(a.node.id)) ||
      Number(b.node.is_watched && (b.node.rating || 0) >= 4.5) - Number(a.node.is_watched && (a.node.rating || 0) >= 4.5) ||
      (b.node.model_score || 0) - (a.node.model_score || 0) ||
      a.node.id.localeCompare(b.node.id)
    );

    const chosen = [];
    const boxes = [];
    const pad = zoom < 1.5 ? 10 : zoom < 3.5 ? 6 : 4;
    const overlaps = (a, b) => a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;

    for (const pt of priority) {
      if (chosen.length >= budget) break;
      const id = pt.node.id;
      const isSpecial = id === selectedId || geodesicSet.has(id) || connectedSet.has(id);
      if (selectedId && !isSpecial && zoom < 1.9) continue;
      if (!safePosterUrl(pt.node.poster)) continue;
      if (pt.sx < -posterW || pt.sx > width + posterW || pt.sy < -posterH || pt.sy > height + posterH) continue;

      const scale = id === selectedId ? 1.32 : geodesicSet.has(id) ? 1.12 : 1.0;
      const hw = (posterW * scale) / 2 + pad;
      const hh = (posterH * scale) / 2 + pad;
      const box = {left: pt.sx - hw, right: pt.sx + hw, top: pt.sy - hh, bottom: pt.sy + hh};
      if (!isSpecial && boxes.some(other => overlaps(box, other))) continue;
      boxes.push(box);
      chosen.push({...pt, w: posterW * scale, h: posterH * scale});
    }
    return chosen;
  }

  function createObservatory(canvas, callbacks = {}) {
    if (!canvas || typeof canvas.getContext !== 'function') return {supported: false};
    const ctx = canvas.getContext('2d');
    if (!ctx) return {supported: false};

    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
    let themeName = document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
    let palette = THEMES[themeName];

    let allNodes = [];
    let visibleNodes = [];
    let allLinks = [];
    let clusters = [];
    let projMeta = {};
    let projectionMode = 'manifold';
    let semaxisCoords = null;
    let semaxisMeta = null;

    let selectedId = null;
    let connectedSet = new Set();
    let geodesicIds = [];
    let topPickSet = new Set();
    let showContours = true;
    let lensEnabled = true;

    const animPos = new Map(); // id -> {x, y, tx, ty}
    const hoverAnim = new Map(); // id -> 0..1 smooth hover lift progress
    let contourField = null;
    let contourDirty = true;

    const cam = {cx: 0, cy: 0, zoom: 1};
    const camTarget = {cx: 0, cy: 0, zoom: 1};
    let width = 800;
    let height = 540;
    let dpr = 1;

    let pointerScreen = null;
    let hoveredId = null;
    let lensLastKey = '';
    let rafId = null;
    let destroyed = false;
    let lastTime = performance.now();

    const imageCache = new Map();

    function getPosterImage(url) {
      if (!url) return null;
      if (imageCache.has(url)) return imageCache.get(url);
      const entry = {img: new Image(), loaded: false, failed: false};
      entry.img.decoding = 'async';
      entry.img.onload = () => { entry.loaded = true; };
      entry.img.onerror = () => { entry.failed = true; };
      entry.img.src = url;
      imageCache.set(url, entry);
      return entry;
    }

    function targetCoordFor(node) {
      if (projectionMode === 'semaxis' && semaxisCoords && semaxisCoords[node.id]) {
        return semaxisCoords[node.id];
      }
      const c = node.coords || {};
      const pair = c[projectionMode] || c.manifold || c.pca || [0, 0];
      return [Number(pair[0]) || 0, Number(pair[1]) || 0];
    }

    function baseScale() {
      return Math.min(width, height) * 0.41;
    }

    function worldToScreen(wx, wy) {
      const s = baseScale() * cam.zoom;
      return [width / 2 + (wx - cam.cx) * s, height / 2 - (wy - cam.cy) * s];
    }

    function screenToWorld(sx, sy) {
      const s = baseScale() * cam.zoom;
      return [cam.cx + (sx - width / 2) / s, cam.cy - (sy - height / 2) / s];
    }

    function syncTargets(snap = false) {
      for (const node of allNodes) {
        const [tx, ty] = targetCoordFor(node);
        const existing = animPos.get(node.id);
        if (!existing || snap || reducedMotion.matches) {
          animPos.set(node.id, {x: tx, y: ty, tx, ty});
        } else {
          existing.tx = tx;
          existing.ty = ty;
        }
      }
      contourDirty = true;
    }

    function recomputeContours() {
      const pts = visibleNodes.map(node => {
        const pos = animPos.get(node.id) || {tx: 0, ty: 0};
        return {
          x: pos.tx,
          y: pos.ty,
          is_watched: node.is_watched,
          rating: node.rating,
          rating_contrast: node.rating_contrast
        };
      });
      contourField = buildContourField(pts, 38);
      contourDirty = false;
    }

    function fitOverview(instant = false) {
      camTarget.cx = 0;
      camTarget.cy = 0;
      camTarget.zoom = 1;
      if (instant || reducedMotion.matches) Object.assign(cam, camTarget);
    }

    function flyToNode(id, neighborIds = []) {
      const pos = animPos.get(id);
      if (!pos) return;
      let minX = pos.tx, maxX = pos.tx, minY = pos.ty, maxY = pos.ty;
      for (const nid of neighborIds) {
        const np = animPos.get(nid);
        if (!np) continue;
        minX = Math.min(minX, np.tx); maxX = Math.max(maxX, np.tx);
        minY = Math.min(minY, np.ty); maxY = Math.max(maxY, np.ty);
      }
      const span = Math.max(0.18, Math.hypot(maxX - minX, maxY - minY));
      camTarget.cx = pos.tx * 0.72 + ((minX + maxX) / 2) * 0.28;
      camTarget.cy = pos.ty * 0.72 + ((minY + maxY) / 2) * 0.28;
      camTarget.zoom = Math.max(1.8, Math.min(6.0, 1.35 / span));
      if (reducedMotion.matches) Object.assign(cam, camTarget);
    }

    function flyToCluster(clusterId) {
      const members = visibleNodes.filter(n => (n.cluster_id || 'cluster-0') === clusterId);
      if (!members.length) return;
      let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
      for (const m of members) {
        const p = animPos.get(m.id);
        if (!p) continue;
        minX = Math.min(minX, p.tx); maxX = Math.max(maxX, p.tx);
        minY = Math.min(minY, p.ty); maxY = Math.max(maxY, p.ty);
      }
      if (!Number.isFinite(minX)) return;
      camTarget.cx = (minX + maxX) / 2;
      camTarget.cy = (minY + maxY) / 2;
      const span = Math.max(0.45, Math.max(maxX - minX, maxY - minY));
      camTarget.zoom = Math.max(1.25, Math.min(3.0, 1.45 / span));
      if (reducedMotion.matches) Object.assign(cam, camTarget);
    }

    function zoomBy(factor, anchorScreen = null) {
      const nextZoom = Math.max(0.65, Math.min(28.0, camTarget.zoom * factor));
      if (anchorScreen) {
        const [wx, wy] = screenToWorld(anchorScreen[0], anchorScreen[1]);
        const ratio = camTarget.zoom / nextZoom;
        camTarget.cx = wx - (wx - camTarget.cx) * ratio;
        camTarget.cy = wy - (wy - camTarget.cy) * ratio;
      }
      camTarget.zoom = nextZoom;
      if (reducedMotion.matches) Object.assign(cam, camTarget);
    }

    function resize() {
      const rect = canvas.getBoundingClientRect();
      width = Math.max(280, Math.round(rect.width || canvas.clientWidth || 800));
      height = Math.max(280, Math.round(rect.height || canvas.clientHeight || 520));
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
    }

    function pickNodeAt(sx, sy) {
      let bestId = null;
      let bestD2 = 24 * 24;
      for (const node of visibleNodes) {
        const pos = animPos.get(node.id);
        if (!pos) continue;
        const [px, py] = worldToScreen(pos.x, pos.y);
        const d2 = (px - sx) ** 2 + (py - sy) ** 2;
        if (d2 < bestD2) {
          bestD2 = d2;
          bestId = node.id;
        }
      }
      return bestId;
    }

    function updateMagneticLens() {
      if (!lensEnabled || selectedId || !pointerScreen) {
        if (lensLastKey !== '') {
          lensLastKey = '';
          callbacks.onLens?.(null);
        }
        return;
      }
      const [wx, wy] = screenToWorld(pointerScreen[0], pointerScreen[1]);
      const screenR = 68;
      const worldR = screenR / (baseScale() * cam.zoom);
      const pts = visibleNodes.map(node => {
        const pos = animPos.get(node.id) || {x: 0, y: 0};
        return {node, x: pos.x, y: pos.y};
      });
      const matches = queryMagneticLens(pts, wx, wy, worldR, 7);
      const key = matches.map(m => m.id).join(',');
      if (key !== lensLastKey) {
        lensLastKey = key;
        callbacks.onLens?.(matches.length ? matches : null);
      }
    }

    function drawAxesAndGrid() {
      ctx.save();
      // Subtle drafting grid
      ctx.strokeStyle = palette.grid;
      ctx.lineWidth = 1;
      for (const tick of [-1, -0.5, 0, 0.5, 1]) {
        const [sx] = worldToScreen(tick, 0);
        const [, sy] = worldToScreen(0, tick);
        ctx.beginPath(); ctx.moveTo(sx, 0); ctx.lineTo(sx, height); ctx.stroke();
        ctx.beginPath(); ctx.moveTo(0, sy); ctx.lineTo(width, sy); ctx.stroke();
      }

      // Origin crosshair & semantic pole captions for axis-meaningful projections
      if (projectionMode !== 'manifold') {
        const [ox, oy] = worldToScreen(0, 0);
        ctx.strokeStyle = palette.axis;
        ctx.lineWidth = 1;
        ctx.setLineDash([4, 4]);
        ctx.beginPath(); ctx.moveTo(ox, 16); ctx.lineTo(ox, height - 16); ctx.stroke();
        ctx.beginPath(); ctx.moveTo(16, oy); ctx.lineTo(width - 16, oy); ctx.stroke();
        ctx.setLineDash([]);
      }

      ctx.fillStyle = palette.axisText;
      ctx.font = '600 11px "Courier New", monospace';
      if (projectionMode === 'pca') {
        const [v1, v2] = projMeta.pca_variance || [0, 0];
        const poles = projMeta.pca_poles || {};
        ctx.textAlign = 'left';
        ctx.fillText('← ' + (poles.x_neg?.title || 'PC1−').slice(0, 22), 14, height / 2 - 8);
        ctx.textAlign = 'right';
        ctx.fillText((poles.x_pos?.title || 'PC1+').slice(0, 22) + ' →', width - 14, height / 2 - 8);
        ctx.textAlign = 'center';
        ctx.fillText('PC1 (' + v1 + '% var)', width - 74, height - 14);
        ctx.fillText('↑ ' + (poles.y_pos?.title || 'PC2+').slice(0, 24) + ' · PC2 (' + v2 + '%)', width / 2, 22);
        ctx.fillText('↓ ' + (poles.y_neg?.title || 'PC2−').slice(0, 24), width / 2, height - 14);
      } else if (projectionMode === 'semaxis' && semaxisMeta?.poles) {
        const p = semaxisMeta.poles;
        ctx.textAlign = 'left';
        ctx.fillText('← ' + p.x_neg.title.slice(0, 22), 14, height / 2 - 8);
        ctx.textAlign = 'right';
        ctx.fillText(p.x_pos.title.slice(0, 22) + ' →', width - 14, height / 2 - 8);
        ctx.textAlign = 'center';
        ctx.fillText('↑ ' + p.y_pos.title.slice(0, 24), width / 2, 22);
        ctx.fillText('↓ ' + p.y_neg.title.slice(0, 24), width / 2, height - 14);
      } else if (projectionMode === 'preference') {
        const prefAxes = projMeta.model?.preference_axes || {};
        const quads = prefAxes.quadrants || {};
        ctx.textAlign = 'right';
        ctx.fillText(prefAxes.x_label || 'MODEL TASTE SCORE →', width - 14, height - 14);
        ctx.textAlign = 'left';
        ctx.fillText(prefAxes.y_label || '↑ DISLIKE SIMILARITY', 14, 22);
        ctx.fillStyle = palette.clusterText;
        ctx.font = '700 10px "Courier New", monospace';
        if (quads.br) { ctx.textAlign = 'right'; ctx.fillText(quads.br, width - 16, height - 34); }
        if (quads.tr) { ctx.textAlign = 'right'; ctx.fillText(quads.tr, width - 16, 38); }
        if (quads.bl) { ctx.textAlign = 'left'; ctx.fillText(quads.bl, 16, height - 34); }
        if (quads.tl) { ctx.textAlign = 'left'; ctx.fillText(quads.tl, 16, 38); }
      } else if (cam.zoom < 2.2) {
        // Subtle macro cluster captions on the manifold
        ctx.fillStyle = palette.clusterText;
        ctx.font = '700 10px "Courier New", monospace';
        ctx.textAlign = 'center';
        for (const cluster of clusters) {
          const members = visibleNodes.filter(n => (n.cluster_id || 'cluster-0') === cluster.id);
          if (members.length < 2) continue;
          let cx = 0, cy = 0;
          for (const m of members) {
            const p = animPos.get(m.id) || {x: 0, y: 0};
            cx += p.x; cy += p.y;
          }
          const [sx, sy] = worldToScreen(cx / members.length, cy / members.length);
          if (sx > 40 && sx < width - 40 && sy > 28 && sy < height - 28) {
            ctx.fillText(cluster.label.toUpperCase(), sx, sy - 24);
          }
        }
      }
      ctx.restore();
    }

    function drawContours() {
      if (!showContours || !contourField || !contourField.levels.length) return;
      ctx.save();
      for (const layer of contourField.levels) {
        ctx.strokeStyle = layer.kind === 'neg'
          ? palette.contourNegLine
          : layer.strong ? palette.contourPosStrong : palette.contourPosLine;
        ctx.lineWidth = layer.strong ? 1.35 : 0.9;
        if (layer.kind === 'neg') ctx.setLineDash([3, 3]);
        else ctx.setLineDash([]);
        ctx.beginPath();
        const segs = layer.segments;
        for (let i = 0; i < segs.length; i += 4) {
          const [x1, y1] = worldToScreen(segs[i], segs[i + 1]);
          const [x2, y2] = worldToScreen(segs[i + 2], segs[i + 3]);
          ctx.moveTo(x1, y1);
          ctx.lineTo(x2, y2);
        }
        ctx.stroke();
      }
      ctx.restore();
    }

    function drawLinksAndGeodesic() {
      const visSet = new Set(visibleNodes.map(n => n.id));
      const focusId = selectedId || (!lensEnabled ? hoveredId : null);

      ctx.save();
      // Highlighted typed connections for focused film (no ambient k-NN cobwebs)
      if (focusId && visSet.has(focusId)) {
        const a = animPos.get(focusId);
        if (a) {
          const [x1, y1] = worldToScreen(a.x, a.y);
          for (const link of allLinks) {
            const other = link.source === focusId ? link.target : link.target === focusId ? link.source : null;
            if (!other || !visSet.has(other)) continue;
            if (selectedId && !connectedSet.has(other)) continue;
            const b = animPos.get(other);
            if (!b) continue;
            const [x2, y2] = worldToScreen(b.x, b.y);
            const mx = (x1 + x2) / 2 - (y2 - y1) * 0.08;
            const my = (y1 + y2) / 2 + (x2 - x1) * 0.08;

            if (link.kind === 'taste') {
              ctx.setLineDash([]);
              ctx.strokeStyle = palette.linkTasteHalo;
              ctx.lineWidth = 5.5;
              ctx.beginPath();
              ctx.moveTo(x1, y1);
              ctx.quadraticCurveTo(mx, my, x2, y2);
              ctx.stroke();

              ctx.strokeStyle = palette.linkTaste;
              ctx.lineWidth = 2.1;
              ctx.beginPath();
              ctx.moveTo(x1, y1);
              ctx.quadraticCurveTo(mx, my, x2, y2);
              ctx.stroke();
            } else if (link.kind === 'director' || link.kind === 'lineage') {
              ctx.setLineDash([6, 4]);
              ctx.strokeStyle = palette.linkLineage;
              ctx.lineWidth = 1.8;
              ctx.beginPath();
              ctx.moveTo(x1, y1);
              ctx.quadraticCurveTo(mx, my, x2, y2);
              ctx.stroke();
            } else {
              ctx.setLineDash([2, 3]);
              ctx.strokeStyle = palette.linkFallback;
              ctx.lineWidth = 1.3;
              ctx.beginPath();
              ctx.moveTo(x1, y1);
              ctx.quadraticCurveTo(mx, my, x2, y2);
              ctx.stroke();
            }
          }
          ctx.setLineDash([]);
        }
      }

      // Active SLERP Geodesic trajectory across the manifold
      if (geodesicIds.length >= 2) {
        const pts = geodesicIds
          .map(id => animPos.get(id))
          .filter(Boolean)
          .map(p => worldToScreen(p.x, p.y));
        if (pts.length >= 2) {
          ctx.strokeStyle = palette.geodesicHalo;
          ctx.lineWidth = 7;
          ctx.lineCap = 'round';
          ctx.lineJoin = 'round';
          ctx.beginPath();
          pts.forEach(([x, y], i) => (i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y)));
          ctx.stroke();

          ctx.strokeStyle = palette.geodesicLine;
          ctx.lineWidth = 2.2;
          ctx.setLineDash([6, 4]);
          ctx.beginPath();
          pts.forEach(([x, y], i) => (i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y)));
          ctx.stroke();
          ctx.setLineDash([]);
        }
      }
      ctx.restore();
    }

    function drawNodesAndPosters() {
      const geodesicSet = new Set(geodesicIds);
      const screenPoints = visibleNodes.map(node => {
        const pos = animPos.get(node.id) || {x: 0, y: 0};
        const [sx, sy] = worldToScreen(pos.x, pos.y);
        return {node, sx, sy};
      });

      const posterW = cam.zoom < 1.3 ? 28 : cam.zoom < 2.2 ? 36 : 42;
      const posterH = Math.round(posterW * 1.5);
      const posterItems = selectLandmarkPosters(screenPoints, {
        width,
        height,
        zoom: cam.zoom,
        selectedId,
        connectedSet,
        geodesicSet,
        topPickSet,
        posterW,
        posterH
      });
      const posterIdSet = new Set(posterItems.map(p => p.node.id));

      // Draw non-poster nodes cleanly
      ctx.save();
      for (const {node, sx, sy} of screenPoints) {
        if (sx < -20 || sx > width + 20 || sy < -20 || sy > height + 20) continue;
        if (posterIdSet.has(node.id)) continue;

        const isSel = node.id === selectedId;
        const isConn = connectedSet.has(node.id) || geodesicSet.has(node.id);
        const dimmed = Boolean(selectedId) && !isSel && !isConn;
        ctx.globalAlpha = dimmed ? 0.22 : 1;

        if (node.is_watchlist) {
          ctx.strokeStyle = palette.watchlistRing;
          ctx.lineWidth = 1.2;
          ctx.setLineDash([2, 2]);
          ctx.beginPath();
          ctx.arc(sx, sy, 8.5, 0, Math.PI * 2);
          ctx.stroke();
          ctx.setLineDash([]);
        }

        if (node.is_watched) {
          const r = (node.rating || 0) >= 4.5 ? 5.6 : 4.5;
          ctx.fillStyle = palette.watchedFill;
          ctx.strokeStyle = palette.watchedStroke;
          ctx.lineWidth = 1.4;
          ctx.beginPath();
          ctx.moveTo(sx, sy - r);
          ctx.lineTo(sx + r, sy);
          ctx.lineTo(sx, sy + r);
          ctx.lineTo(sx - r, sy);
          ctx.closePath();
          ctx.fill();
          ctx.stroke();
        } else {
          const r = topPickSet.has(node.id) ? 5.0 : 3.8;
          ctx.fillStyle = topPickSet.has(node.id) ? palette.topPickFill : palette.unwatchedFill;
          ctx.strokeStyle = topPickSet.has(node.id) ? palette.watchedStroke : palette.unwatchedStroke;
          ctx.lineWidth = 1.4;
          ctx.beginPath();
          ctx.arc(sx, sy, r, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();
        }
      }
      ctx.restore();

      // Draw crisp non-overlapping poster tiles in reverse priority so focused/hovered film stays on top
      const orderedPosters = posterItems.slice();
      if (hoveredId) {
        const hoverIdx = orderedPosters.findIndex(item => item.node.id === hoveredId);
        if (hoverIdx > 0) {
          const [hoveredItem] = orderedPosters.splice(hoverIdx, 1);
          orderedPosters.unshift(hoveredItem);
        } else if (hoverIdx === -1) {
          const hoveredPt = screenPoints.find(pt => pt.node.id === hoveredId);
          if (hoveredPt) {
            const dotW = Math.max(posterW, 40);
            const dotH = Math.round(dotW * 1.5);
            orderedPosters.unshift({...hoveredPt, w: dotW, h: dotH, isDotHover: true});
          }
        }
      }

      ctx.save();
      const captionsToDraw = [];
      for (let i = orderedPosters.length - 1; i >= 0; i--) {
        const item = orderedPosters[i];
        const {node, sx, sy, w, h, isDotHover} = item;
        const isSel = node.id === selectedId;
        const isHovered = node.id === hoveredId;
        const isGeo = geodesicSet.has(node.id);
        const hAmt = hoverAnim.get(node.id) || 0;
        const scale = isDotHover
          ? 0.72 + 0.40 * hAmt
          : 1 + (isSel ? 0.04 : 0) + 0.12 * hAmt;
        const pw = Math.round(w * scale);
        const ph = Math.round(h * scale);
        const liftY = Math.round(2 * hAmt);
        let x = Math.round(sx - pw / 2);
        let y = Math.round(sy - ph / 2) - liftY;
        if (isDotHover) {
          x = Math.max(4, Math.min(width - pw - 4, x));
          y = Math.max(4, Math.min(height - ph - 28, y));
        }

        ctx.save();
        if (isDotHover) {
          ctx.globalAlpha = Math.min(1, 0.25 + 0.75 * hAmt);
        }

        // Subtle resting drop shadow, deeper when hovered or selected
        ctx.save();
        ctx.shadowColor = isHovered || isSel ? palette.posterHoverShadow : palette.posterShadow;
        ctx.shadowBlur = isSel ? 16 : 9 + 10 * hAmt;
        ctx.shadowOffsetX = 0;
        ctx.shadowOffsetY = isSel ? 5 : 3 + 4 * hAmt;
        ctx.fillStyle = palette.posterBg;
        ctx.fillRect(x, y, pw, ph);
        ctx.restore();

        const url = safePosterUrl(node.poster);
        const imgEntry = getPosterImage(url);
        if (imgEntry && imgEntry.loaded && !imgEntry.failed) {
          ctx.drawImage(imgEntry.img, x, y, pw, ph);
        } else if (isDotHover) {
          ctx.fillStyle = palette.axisText;
          ctx.font = '700 10px "Courier New", monospace';
          ctx.textAlign = 'center';
          ctx.fillText((node.title || '?').slice(0, 2).toUpperCase(), x + pw / 2, y + ph / 2 + 4);
        }

        // Crisp 1px dark inner border inside the poster artwork
        ctx.strokeStyle = palette.posterInnerBorder;
        ctx.lineWidth = 1;
        ctx.strokeRect(x + 0.5, y + 0.5, pw - 1, ph - 1);

        // Outer state frame
        ctx.strokeStyle = isSel || isHovered
          ? palette.posterSelectedBorder
          : isGeo
            ? palette.geodesicLine
            : node.is_watched
              ? palette.posterWatchedBorder
              : palette.posterBorder;
        ctx.lineWidth = isSel ? 2.25 : (isHovered || isGeo) ? 1.75 : 1;
        ctx.strokeRect(x - 0.5, y - 0.5, pw + 1, ph + 1);

        if (node.is_watched) {
          ctx.fillStyle = palette.watchedFill;
          ctx.fillRect(x + 1, y + 1, 13, 12);
          ctx.fillStyle = '#ffffff';
          ctx.font = '700 8px "Courier New", monospace';
          ctx.textAlign = 'center';
          ctx.fillText(node.rating ? String(Math.round(node.rating)) : '✓', x + 7.5, y + 10);
        }
        ctx.restore();

        if (isSel || isHovered) {
          const capX = isDotHover ? Math.round(x + pw / 2) : sx;
          captionsToDraw.push({node, sx: capX, y, h: ph});
        }
      }

      // Draw focused/hovered title captions last so they are never occluded
      for (const {node, sx, y, h} of captionsToDraw) {
        const text = node.title.length > 28 ? node.title.slice(0, 26) + '…' : node.title;
        ctx.font = '600 11px Inter, system-ui, sans-serif';
        const tw = Math.ceil(ctx.measureText(text).width) + 12;
        const bx = Math.max(4, Math.min(width - tw - 4, Math.round(sx - tw / 2)));
        const by = Math.min(height - 23, y + h + 5);
        ctx.fillStyle = palette.labelBg;
        ctx.strokeStyle = palette.labelBorder;
        ctx.lineWidth = 1;
        ctx.fillRect(bx, by, tw, 19);
        ctx.strokeRect(bx, by, tw, 19);
        ctx.fillStyle = palette.labelText;
        ctx.textAlign = 'center';
        ctx.fillText(text, bx + tw / 2, by + 13);
      }
      ctx.restore();
    }

    function drawMagneticLens() {
      if (!lensEnabled || selectedId || !pointerScreen) return;
      const [sx, sy] = pointerScreen;
      const r = 68;
      ctx.save();
      ctx.fillStyle = palette.lensFill;
      ctx.strokeStyle = palette.lensStroke;
      ctx.lineWidth = 1.25;
      ctx.beginPath();
      ctx.arc(sx, sy, r, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();

      // Subtle crosshair ticks on the loupe perimeter
      ctx.beginPath();
      ctx.moveTo(sx - r - 4, sy); ctx.lineTo(sx - r + 5, sy);
      ctx.moveTo(sx + r - 5, sy); ctx.lineTo(sx + r + 4, sy);
      ctx.moveTo(sx, sy - r - 4); ctx.lineTo(sx, sy - r + 5);
      ctx.moveTo(sx, sy + r - 5); ctx.lineTo(sx, sy + r + 4);
      ctx.stroke();
      ctx.restore();
    }

    function renderFrame(now) {
      if (destroyed) return;
      rafId = requestAnimationFrame(renderFrame);
      const dt = Math.min(0.05, Math.max(0.001, (now - lastTime) / 1000));
      lastTime = now;

      const ease = reducedMotion.matches ? 1 : 1 - Math.exp(-9.5 * dt);
      cam.cx += (camTarget.cx - cam.cx) * ease;
      cam.cy += (camTarget.cy - cam.cy) * ease;
      cam.zoom += (camTarget.zoom - cam.zoom) * ease;

      for (const pos of animPos.values()) {
        pos.x += (pos.tx - pos.x) * ease;
        pos.y += (pos.ty - pos.y) * ease;
      }

      const hoverEase = reducedMotion.matches ? 1 : 1 - Math.exp(-16 * dt);
      if (hoveredId && !hoverAnim.has(hoveredId)) hoverAnim.set(hoveredId, 0);
      for (const [id, val] of hoverAnim.entries()) {
        const target = id === hoveredId ? 1 : 0;
        const next = val + (target - val) * hoverEase;
        if (target === 0 && next < 0.004) hoverAnim.delete(id);
        else hoverAnim.set(id, next);
      }

      if (contourDirty) recomputeContours();

      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.fillStyle = palette.bg;
      ctx.fillRect(0, 0, width, height);

      drawAxesAndGrid();
      drawContours();
      drawLinksAndGeodesic();
      drawNodesAndPosters();
      drawMagneticLens();
    }

    // Pointer / touch pan, pinch-zoom, click-to-lock, shift-click-to-bridge, hover lens
    const pointers = new Map();
    let pointerMoved = false;
    let lastPinchDist = null;

    function localCoords(event) {
      const rect = canvas.getBoundingClientRect();
      return [event.clientX - rect.left, event.clientY - rect.top];
    }

    canvas.addEventListener('pointerdown', event => {
      if (event.button !== 0 && event.pointerType !== 'touch') return;
      if (!pointers.size) pointerMoved = false;
      const [sx, sy] = localCoords(event);
      pointers.set(event.pointerId, {sx, sy, startX: sx, startY: sy});
      lastPinchDist = null;
      try { canvas.setPointerCapture(event.pointerId); } catch (_) {}
    });

    canvas.addEventListener('pointermove', event => {
      const [sx, sy] = localCoords(event);
      if (pointers.has(event.pointerId)) {
        const prev = pointers.get(event.pointerId);
        const dx = sx - prev.sx;
        const dy = sy - prev.sy;
        if (Math.hypot(sx - prev.startX, sy - prev.startY) > 5) pointerMoved = true;
        pointers.set(event.pointerId, {...prev, sx, sy});

        if (pointers.size === 2) {
          pointerMoved = true;
          const pts = [...pointers.values()];
          const dist = Math.hypot(pts[0].sx - pts[1].sx, pts[0].sy - pts[1].sy);
          const mid = [(pts[0].sx + pts[1].sx) / 2, (pts[0].sy + pts[1].sy) / 2];
          if (lastPinchDist !== null && dist > 1) zoomBy(dist / lastPinchDist, mid);
          lastPinchDist = dist;
        } else if (pointers.size === 1) {
          const s = baseScale() * cam.zoom;
          camTarget.cx -= dx / s;
          camTarget.cy += dy / s;
          if (reducedMotion.matches) Object.assign(cam, camTarget);
        }
        return;
      }

      if (event.pointerType === 'mouse') {
        pointerScreen = [sx, sy];
        const hit = pickNodeAt(sx, sy);
        if (hit && hit !== hoveredId) {
          const hitNode = visibleNodes.find(n => n.id === hit);
          if (hitNode && !safePosterUrl(hitNode.poster)) {
            callbacks.onHoverNode?.(hitNode);
          }
        }
        hoveredId = hit;
        canvas.style.cursor = hit ? 'pointer' : (lensEnabled && !selectedId ? 'crosshair' : 'grab');
        updateMagneticLens();
      }
    });

    function endPointer(event) {
      const had = pointers.has(event.pointerId);
      pointers.delete(event.pointerId);
      if (pointers.size < 2) lastPinchDist = null;
      if (had && !pointerMoved && event.type === 'pointerup') {
        const [sx, sy] = localCoords(event);
        const hit = pickNodeAt(sx, sy);
        if (hit) {
          if (event.shiftKey && selectedId && hit !== selectedId) {
            callbacks.onBridge?.(selectedId, hit);
          } else {
            callbacks.onSelect?.(hit);
          }
        } else if (selectedId) {
          callbacks.onSelect?.(null);
        } else if (event.pointerType === 'touch' && lensEnabled) {
          pointerScreen = [sx, sy];
          updateMagneticLens();
        }
      }
    }

    canvas.addEventListener('pointerup', endPointer);
    canvas.addEventListener('pointercancel', event => { pointerMoved = true; endPointer(event); });
    canvas.addEventListener('pointerleave', () => {
      pointerScreen = null;
      hoveredId = null;
      updateMagneticLens();
    });
    canvas.addEventListener('wheel', event => {
      event.preventDefault();
      const factor = Math.exp(-Math.max(-120, Math.min(120, event.deltaY)) * 0.0036);
      zoomBy(factor, localCoords(event));
    }, {passive: false});

    const themeObserver = new MutationObserver(() => {
      themeName = document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
      palette = THEMES[themeName];
    });
    themeObserver.observe(document.documentElement, {attributes: true, attributeFilter: ['data-theme']});

    resize();
    rafId = requestAnimationFrame(renderFrame);

    return {
      supported: true,
      setData({nodes, links, clusters: nextClusters, projection}) {
        allNodes = nodes || [];
        visibleNodes = allNodes;
        allLinks = links || [];
        clusters = nextClusters || [];
        projMeta = projection || {};
        syncTargets(true);
        fitOverview(true);
      },
      setState({visible, selected, connected, geodesic, topPicks, contours, lens}) {
        const visChanged = visible && visible.length !== visibleNodes.length;
        visibleNodes = visible || allNodes;
        selectedId = selected || null;
        connectedSet = new Set(connected || []);
        geodesicIds = geodesic || [];
        topPickSet = new Set(topPicks || []);
        if (typeof contours === 'boolean') showContours = contours;
        if (typeof lens === 'boolean') lensEnabled = lens;
        if (visChanged) contourDirty = true;
        if (selectedId) {
          lensLastKey = '';
        }
      },
      setProjection(mode, customCoords = null, customMeta = null) {
        projectionMode = mode;
        if (customCoords) semaxisCoords = customCoords;
        if (customMeta) semaxisMeta = customMeta;
        syncTargets(false);
        fitOverview(false);
      },
      flyToNode,
      flyToCluster,
      fitOverview: () => fitOverview(false),
      zoom: factor => zoomBy(factor),
      resize,
      destroy() {
        destroyed = true;
        if (rafId) cancelAnimationFrame(rafId);
        themeObserver.disconnect();
      }
    };
  }

  const api = {
    create: createObservatory,
    buildContourField,
    queryMagneticLens,
    selectLandmarkPosters,
    safePosterUrl
  };

  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (typeof window !== 'undefined') window.KinetoObservatory = api;
})();
