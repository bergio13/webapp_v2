(() => {
  'use strict';

  const Observatory = typeof window !== 'undefined' && window.KinetoObservatory
    ? window.KinetoObservatory
    : (typeof require === 'function' ? require('./discover_observatory.js') : null);

  const genresOf = node => String(node.genres || '').split(',').map(s => s.trim()).filter(Boolean);

  function filterNodes(nodes, media, genre, query, scope = 'all') {
    const needle = query.trim().toLowerCase();
    return nodes.filter(node =>
      (media === 'all' || node.is_tv === (media === 'tv')) &&
      (scope === 'all' || node.is_watched === (scope === 'watched')) &&
      (!genre || genresOf(node).some(value => value.toLowerCase() === genre.toLowerCase())) &&
      (!needle || [node.title, node.director].join(' ').toLowerCase().includes(needle))
    );
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = {
      filterNodes,
      buildContourField: Observatory?.buildContourField,
      queryMagneticLens: Observatory?.queryMagneticLens,
      selectLandmarkPosters: Observatory?.selectLandmarkPosters,
      safePosterUrl: Observatory?.safePosterUrl
    };
  }
  if (typeof document === 'undefined') return;

  const get = id => document.getElementById('discover-' + id);
  const root = document.getElementById('discover');
  if (!root) return;

  const canvas = get('map');
  const recView = get('recommendations-view');
  const scopesGroup = get('scopes');
  const results = get('results');
  const status = get('status');
  const workspace = get('map-workspace');
  const selection = get('selection');
  const search = get('search');
  const genre = get('genre');
  const disliked = get('disliked-toggle');
  const filters = get('filters');
  const filterCount = get('filter-count');
  const mobilePicks = get('mobile-picks');
  const panelMode = get('panel-mode');
  const modelBadge = get('model-badge');
  const semaxisBar = get('semaxis-bar');
  const geodesicTray = get('geodesic-tray');
  const geodesicTitle = get('geodesic-title');
  const geodesicStrip = get('geodesic-strip');

  const stacked = window.matchMedia('(max-width: 820px)');
  if (filters) filters.open = false;

  let data = {nodes: [], links: [], clusters: [], projection: {}, coverage: {}};
  let visible = [];
  let selected = null;
  let previousSelected = null;
  let lensNodes = null;
  let projectionMode = 'manifold';
  let semaxisCoords = null;
  let semaxisMeta = null;
  let geodesicData = null;
  let bridgePickerOpen = false;
  let circuitOpen = false;
  let mutedAnchors = new Set();
  let mutedFeatures = new Set();
  let counterfactualResult = null;
  let contoursOn = true;
  let lensOn = true;
  let recMode = 'ranked';
  let media = 'all';
  let scope = 'all';
  let view = 'map';
  let requestId = 0;
  let showDisliked = false;
  let loading = false;
  let failed = false;
  let controller = null;
  let hasVisibleLinks = false;
  let obs = null;
  const pendingFeedback = new Set();
  const pendingQuickRate = new Set();
  let quickRateOpenId = null;
  const catalogRecsCache = new Map();
  let catalogRecsController = null;
  const posterLookups = new Map(); // node.id -> 'pending' | 'done' | url
  const posterQueue = [];
  let posterInFlight = 0;
  const MAX_POSTER_CONCURRENCY = 4;

  function isRealPosterUrl(url) {
    if (!url) return false;
    const safe = Observatory ? Observatory.safePosterUrl(url) : null;
    if (!safe) return false;
    return !/placeholder\.com|placehold\.co/i.test(safe);
  }

  function pumpPosterQueue() {
    while (posterInFlight < MAX_POSTER_CONCURRENCY && posterQueue.length) {
      const task = posterQueue.shift();
      if (!task) break;
      posterInFlight += 1;
      const params = new URLSearchParams({title: task.node.title || ''});
      if (task.node.year) params.set('year', String(task.node.year));
      if (task.node.director) params.set('director', String(task.node.director));
      fetch('/api/movie_details?' + params.toString())
        .then(resp => (resp.ok ? resp.json() : null))
        .then(details => {
          const resolved = details?.poster;
          if (isRealPosterUrl(resolved)) {
            task.node.poster = resolved;
            posterLookups.set(task.node.id, resolved);
            task.callbacks.forEach(fn => fn(resolved));
            syncObservatory();
          } else {
            posterLookups.set(task.node.id, 'done');
          }
        })
        .catch(() => { posterLookups.set(task.node.id, 'done'); })
        .finally(() => {
          posterInFlight -= 1;
          pumpPosterQueue();
        });
    }
  }

  function hydrateMissingPoster(node, onResolved) {
    // Only fetch when poster is genuinely missing (never bypass rejected unsafe URLs)
    if (!node || node.poster || !node.title || typeof IntersectionObserver === 'undefined') return;
    const state = posterLookups.get(node.id);
    if (state === 'done') return;
    if (typeof state === 'string' && state !== 'pending') {
      node.poster = state;
      onResolved(state);
      return;
    }
    const existing = posterQueue.find(t => t.node.id === node.id);
    if (existing) {
      existing.callbacks.push(onResolved);
      return;
    }
    if (state === 'pending') return;
    posterLookups.set(node.id, 'pending');
    posterQueue.push({node, callbacks: [onResolved]});
    pumpPosterQueue();
  }

  const posterObserver = typeof IntersectionObserver !== 'undefined'
    ? new IntersectionObserver(entries => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        posterObserver.unobserve(entry.target);
        const slot = entry.target._posterHydrate;
        if (slot) slot();
      }
    }, {rootMargin: '220px'})
    : null;

  function element(tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined) el.textContent = text;
    return el;
  }

  function button(className, label, action) {
    const el = element('button', className, label);
    el.type = 'button';
    el.addEventListener('click', action);
    return el;
  }

  function csrfToken() {
    return document.querySelector('meta[name="csrf-token"]')?.content || '';
  }

  function posterUrl(node) {
    return Observatory ? Observatory.safePosterUrl(node?.poster) : null;
  }

  function image(node, className) {
    const url = posterUrl(node);
    if (!url) return null;
    const img = element('img', className);
    img.src = url;
    img.alt = '';
    img.loading = 'lazy';
    img.addEventListener('error', () => img.remove(), {once: true});
    return img;
  }

  function attachHydratedPoster(container, node, className = '', prepend = false) {
    const existing = image(node, className);
    if (existing) {
      if (prepend) container.prepend(existing);
      else container.append(existing);
      return;
    }
    if (!node || node.poster) return;
    const loadNow = () => hydrateMissingPoster(node, () => {
      if (!container.isConnected || container.querySelector('img')) return;
      const fresh = image(node, className);
      if (fresh) {
        if (prepend) container.prepend(fresh);
        else container.append(fresh);
      }
    });
    if (posterObserver) {
      container._posterHydrate = loadNow;
      posterObserver.observe(container);
    } else {
      loadNow();
    }
  }

  function notice(title = '', copy = '', action = '') {
    get('notice').hidden = !title;
    get('notice-title').textContent = title;
    get('notice-copy').textContent = copy;
    for (const name of ['retry', 'clear', 'use-grid']) {
      get(name).hidden = action !== name;
    }
  }

  function openDetails(node) {
    if (typeof window.openMovieDrawer === 'function') {
      window.openMovieDrawer({
        title: node.title,
        year: node.year,
        director: node.director,
        poster: node.poster,
        tmdb_id: node.tmdb_id,
        is_tv: node.is_tv
      });
    }
  }

  function linkBetween(idA, idB) {
    if (!idA || !idB) return null;
    return data.links.find(l =>
      (l.source === idA && l.target === idB) || (l.source === idB && l.target === idA)
    ) || null;
  }

  function linkKindPriority(kind) {
    if (kind === 'taste') return 3;
    if (kind === 'director') return 2;
    if (kind === 'lineage') return 1;
    return 0;
  }

  function neighbors(id) {
    const ids = new Set(visible.map(n => n.id));
    const linkMap = new Map();
    for (const link of data.links) {
      const other = link.source === id ? link.target : link.target === id ? link.source : null;
      if (other && ids.has(other)) linkMap.set(other, link);
    }
    const all = visible
      .filter(node => linkMap.has(node.id))
      .map(node => ({node, link: linkMap.get(node.id)}))
      .sort((a, b) =>
        linkKindPriority(b.link.kind) - linkKindPriority(a.link.kind) ||
        (b.link.weight || 0) - (a.link.weight || 0) ||
        a.node.id.localeCompare(b.node.id)
      );
    const taste = all.filter(item => item.link.kind === 'taste').slice(0, 4);
    const lineage = all.filter(item => item.link.kind === 'director' || item.link.kind === 'lineage').slice(0, 4);
    const fallback = all.filter(item => !['taste', 'director', 'lineage'].includes(item.link.kind));
    const primary = [...taste, ...lineage];
    if (primary.length >= 6 || !fallback.length) return primary;
    return [...primary, ...fallback.slice(0, Math.max(0, 6 - primary.length))];
  }

  function topPicks() {
    return view === 'map' && scope !== 'watched' && !data.preview
      ? visible.filter(node => !node.is_watched).slice(0, 3)
      : [];
  }

  function feedback(node) {
    const group = element('div', 'discover-feedback');
    if (!data.preview || !node.feedback_key) return group;
    for (const [answer, label] of [['interested', 'Interested'], ['not_interested', 'Not interested']]) {
      const control = button('', label, async () => {
        if (pendingFeedback.has(node.feedback_key)) return;
        pendingFeedback.add(node.feedback_key);
        group.querySelectorAll('button').forEach(el => { el.disabled = true; });
        try {
          const response = await fetch('/api/discover/local-preview', {
            method: 'POST',
            headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrfToken()},
            body: JSON.stringify({key: node.feedback_key, answer})
          });
          if (!response.ok) throw new Error('Feedback failed');
          await load();
        } catch (_) {
          status.textContent = 'Could not save feedback. Please try again.';
        } finally {
          pendingFeedback.delete(node.feedback_key);
          group.querySelectorAll('button').forEach(el => { el.disabled = false; });
          renderSelection();
          if (view === 'grid') renderGrid();
        }
      });
      control.disabled = pendingFeedback.has(node.feedback_key);
      control.setAttribute('aria-pressed', String(node.feedback === answer));
      group.append(control);
    }
    return group;
  }

  const QUICK_RATE_TIERS = [
    {rating: 1, label: 'Trash'},
    {rating: 2, label: 'Skippable'},
    {rating: 3, label: 'Mid'},
    {rating: 4, label: 'Great'},
    {rating: 5, label: 'Masterpiece'}
  ];

  function normalizeSentimentLevel(raw) {
    let lvl = Number(raw);
    if (!Number.isFinite(lvl) || lvl <= 0) return null;
    if (lvl > 5) lvl = Math.ceil(lvl / 2);
    return Math.max(1, Math.min(5, Math.round(lvl)));
  }

  function sentimentLabel(raw) {
    const lvl = normalizeSentimentLevel(raw);
    const hit = QUICK_RATE_TIERS.find(t => t.rating === lvl);
    return hit ? hit.label : '';
  }

  function svgEl(tag, attrs = {}) {
    const ns = 'http://www.w3.org/2000/svg';
    const node = typeof document.createElementNS === 'function'
      ? document.createElementNS(ns, tag)
      : document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
    return node;
  }

  function sentimentSvg(rawLevel) {
    const lvl = normalizeSentimentLevel(rawLevel) || 3;
    const svg = svgEl('svg', {viewBox: '0 0 24 24', 'aria-hidden': 'true', class: 'discover-sentiment-svg'});
    if (lvl === 1) {
      svg.append(
        svgEl('path', {d: 'M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z'}),
        svgEl('line', {x1: 12, y1: 9, x2: 12, y2: 13}),
        svgEl('line', {x1: 12, y1: 17, x2: 12.01, y2: 17})
      );
    } else if (lvl === 2) {
      svg.append(
        svgEl('path', {d: 'M10 15v4a3 3 0 0 0 3 3l4-9V2H5.72a2 2 0 0 0-2 1.7l-1.38 9a2 2 0 0 0 2 2.3zm7-13h3a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2h-3'})
      );
    } else if (lvl === 3) {
      svg.append(
        svgEl('circle', {cx: 12, cy: 12, r: 9}),
        svgEl('line', {x1: 8, y1: 12, x2: 16, y2: 12})
      );
    } else if (lvl === 4) {
      svg.append(
        svgEl('path', {d: 'M14 9V5a3 3 0 0 0-3-3l-4 9v11h11.28a2 2 0 0 0 2-1.7l1.38-9a2 2 0 0 0-2-2.3zM7 22H4a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2h3'})
      );
    } else {
      svg.append(
        svgEl('path', {d: 'M2 4l3 12h14l3-12-6 7-4-5-4 5-6-7z'})
      );
    }
    return svg;
  }

  async function submitQuickRate(node, rating) {
    if (!node || pendingQuickRate.has(node.id)) return;
    pendingQuickRate.add(node.id);
    if (view === 'grid') renderGrid();
    else renderSelection();
    const label = sentimentLabel(rating);
    status.textContent = 'Saving ' + node.title + ' (' + label + ')…';
    try {
      const resp = await fetch('/api/discover/quick_rate', {
        method: 'POST',
        headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrfToken()},
        body: JSON.stringify({
          id: node.id,
          title: node.title,
          year: node.year,
          director: node.director,
          genres: node.genres,
          poster: posterUrl(node) || '',
          is_tv: Boolean(node.is_tv),
          rating
        })
      });
      if (!resp.ok) throw new Error('Quick rate failed');
      quickRateOpenId = null;
      const direction = rating >= 4
        ? 'pulling similar films closer…'
        : (rating <= 2 ? 'pushing similar films down…' : 'recalculating your space…');
      status.textContent = 'Logged ' + node.title + ' (' + label + ') — ' + direction;
      await load();
    } catch {
      status.textContent = 'Could not save your rating. Try again.';
      if (view === 'grid') renderGrid();
      else renderSelection();
    } finally {
      pendingQuickRate.delete(node.id);
    }
  }

  function renderQuickRateStrip(node, compact = false) {
    const strip = element('div', 'discover-quick-rate' + (compact ? ' is-compact' : ''));
    strip.setAttribute('role', 'group');
    strip.setAttribute('aria-label', 'Rate ' + node.title);
    const saving = pendingQuickRate.has(node.id);
    const currentLvl = node.is_watched ? normalizeSentimentLevel(node.rating) : null;
    const row = element('div', 'discover-quick-rate-row');
    for (const tier of QUICK_RATE_TIERS) {
      const isCurrent = currentLvl === tier.rating;
      const btn = button(
        'discover-rate-btn is-level-' + tier.rating + (isCurrent ? ' is-active' : ''),
        '',
        () => submitQuickRate(node, tier.rating)
      );
      btn.append(sentimentSvg(tier.rating));
      btn.title = tier.label;
      btn.setAttribute('aria-label', 'Rate ' + node.title + ' ' + tier.label);
      btn.disabled = saving;
      row.append(btn);
    }
    strip.append(row);
    return strip;
  }

  function tags(node) {
    const group = element('div', 'discover-tags');
    group.append(element('span', 'discover-tag', node.is_watched ? 'Watched' : 'To discover'));
    if (node.is_tv) group.append(element('span', 'discover-tag', 'Series'));
    if (node.is_watchlist) group.append(element('span', 'discover-tag', 'In watchlist'));
    if (node.is_watched && node.rating) {
      const lvl = normalizeSentimentLevel(node.rating);
      if (lvl) {
        const tag = element('span', 'discover-tag discover-sentiment-inline');
        tag.append(sentimentSvg(lvl), document.createTextNode(sentimentLabel(lvl)));
        group.append(tag);
      }
    }
    const cluster = (data.clusters || []).find(c => c.id === node.cluster_id);
    if (cluster) group.append(element('span', 'discover-tag', cluster.label));
    return group;
  }

  function neighborButton(node, {isPick = false, link = null} = {}) {
    const control = button(isPick ? 'discover-neighbor discover-pick' : 'discover-neighbor', '', () => {
      if (isPick && !hasVisibleLinks) openDetails(node);
      else {
        select(node.id);
        if (isPick) selection.querySelector('h2')?.focus();
      }
    });
    const poster = image(node);
    if (poster) control.append(poster);
    else if (!node.poster) {
      hydrateMissingPoster(node, () => {
        if (!control.isConnected || control.querySelector('img')) return;
        const fresh = image(node);
        if (fresh) control.prepend(fresh);
      });
    }
    const text = element('span', '', node.title);
    const watchStatus = node.is_watched
      ? ('Watched' + (sentimentLabel(node.rating) ? ' · ' + sentimentLabel(node.rating) : ''))
      : (node.is_watchlist ? 'In watchlist' : 'To discover');
    text.append(element('small', '', [node.year, watchStatus].filter(Boolean).join(' · ')));
    const reasonText = link?.reason || (isPick && node.reason && node.reason !== 'Explore this title' ? node.reason : '');
    if (reasonText) text.append(element('small', 'discover-pick-reason', reasonText));
    const arrow = element('i', 'fa-solid fa-arrow-right');
    arrow.setAttribute('aria-hidden', 'true');
    control.append(text, arrow);
    return control;
  }

  async function runGeodesic(sourceId, targetId) {
    if (!sourceId || !targetId || sourceId === targetId) return;
    status.textContent = 'Computing spherical geodesic (SLERP)…';
    try {
      const url = '/api/discover/geodesic?from=' + encodeURIComponent(sourceId) +
        '&to=' + encodeURIComponent(targetId) + '&steps=7';
      const resp = await fetch(url);
      if (!resp.ok) throw new Error('Geodesic unavailable');
      const payload = await resp.json();
      geodesicData = payload;
      bridgePickerOpen = false;
      renderGeodesic();
      renderSelection();
      syncObservatory();
      obs?.resize();
      status.textContent = 'SLERP bridge ready (' + payload.angular_distance_deg + '° arc, ' +
        payload.waypoints.length + ' films).';
    } catch (_) {
      status.textContent = 'Could not compute geodesic bridge for those films.';
    }
  }

  function clearGeodesic() {
    geodesicData = null;
    if (geodesicTray) geodesicTray.hidden = true;
    syncObservatory();
  }

  function renderGeodesic() {
    if (!geodesicTray || !geodesicStrip || !geodesicTitle) return;
    if (!geodesicData || !Array.isArray(geodesicData.waypoints) || !geodesicData.waypoints.length) {
      geodesicTray.hidden = true;
      return;
    }
    const pts = geodesicData.waypoints;
    const first = pts[0], last = pts[pts.length - 1];
    geodesicTitle.replaceChildren(
      document.createTextNode('SLERP GEODESIC · '),
      element('span', '', first.title + ' → ' + last.title),
      document.createTextNode(' · ' + geodesicData.angular_distance_deg + '° arc (cos ' + geodesicData.cosine_similarity + ')')
    );
    geodesicStrip.replaceChildren();
    pts.forEach((wp, idx) => {
      const isEndpoint = idx === 0 || idx === pts.length - 1;
      const card = button('discover-geo-card' + (isEndpoint ? ' is-endpoint' : ''), '', () => {
        if (visible.some(n => n.id === wp.id)) select(wp.id);
        else openDetails(wp);
      });
      const top = element('div', 'discover-geo-t');
      top.append(
        element('span', '', 't=' + Number(wp.t).toFixed(2)),
        element('span', '', wp.is_watched ? 'WATCHED' : 'DISCOVER')
      );
      card.append(top);
      const poster = image(wp);
      if (poster) card.append(poster);
      card.append(
        element('strong', '', wp.title),
        element('small', '', [wp.year, Math.round((wp.similarity_to_arc || 0) * 100) + '% on arc'].filter(Boolean).join(' · '))
      );
      geodesicStrip.append(card);
    });
    geodesicTray.hidden = false;
  }

  async function applySemAxis() {
    const xNeg = get('semaxis-xneg')?.value;
    const xPos = get('semaxis-xpos')?.value;
    const yNeg = get('semaxis-yneg')?.value;
    const yPos = get('semaxis-ypos')?.value;
    if (!xNeg || !xPos || !yNeg || !yPos) return;
    status.textContent = 'Projecting catalog onto custom SemAxis linear probes…';
    try {
      const resp = await fetch('/api/discover/semaxis', {
        method: 'POST',
        headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrfToken()},
        body: JSON.stringify({
          x_neg: xNeg,
          x_pos: xPos,
          y_neg: yNeg,
          y_pos: yPos,
          node_ids: data.nodes.map(n => n.id)
        })
      });
      if (!resp.ok) throw new Error('SemAxis failed');
      const payload = await resp.json();
      semaxisCoords = payload.coords;
      semaxisMeta = payload;
      const ortho = get('semaxis-ortho');
      if (ortho) ortho.textContent = 'cos(uₓ, uᵧ) = ' + payload.axis_cosine;
      obs?.setProjection('semaxis', semaxisCoords, semaxisMeta);
      status.textContent = 'Projected onto ' + payload.poles.x_neg.title + ' ↔ ' + payload.poles.x_pos.title + '.';
    } catch (_) {
      status.textContent = 'Select distinct embedded films for SemAxis poles.';
    }
  }

  function populateSemAxisSelectors() {
    const embedded = data.nodes.filter(n => n.has_embedding);
    const selects = ['semaxis-xneg', 'semaxis-xpos', 'semaxis-yneg', 'semaxis-ypos'].map(get);
    if (!selects.every(Boolean)) return;
    for (const sel of selects) {
      sel.replaceChildren();
      for (const node of embedded) {
        const opt = element('option', '', node.title + (node.year ? ' (' + node.year + ')' : ''));
        opt.value = node.id;
        sel.append(opt);
      }
    }
    const preset = data.projection?.semaxis_presets?.[0];
    if (preset) {
      selects[0].value = preset.x_neg;
      selects[1].value = preset.x_pos;
      selects[2].value = preset.y_neg;
      selects[3].value = preset.y_pos;
    } else if (embedded.length >= 4) {
      selects[0].value = embedded[0].id;
      selects[1].value = embedded[1].id;
      selects[2].value = embedded[2].id;
      selects[3].value = embedded[3].id;
    }
  }

  async function runCounterfactual(nodeId) {
    if (!mutedAnchors.size && !mutedFeatures.size) {
      counterfactualResult = null;
      renderSelection();
      return;
    }
    status.textContent = 'Evaluating counterfactual ablation…';
    try {
      const resp = await fetch('/api/discover/counterfactual', {
        method: 'POST',
        headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrfToken()},
        body: JSON.stringify({
          focus_id: nodeId,
          muted_anchors: [...mutedAnchors],
          muted_features: [...mutedFeatures]
        })
      });
      if (!resp.ok) throw new Error('Counterfactual failed');
      counterfactualResult = await resp.json();
      status.textContent = 'Counterfactual evaluated (Δscore ' +
        (counterfactualResult.focus.delta_score >= 0 ? '+' : '') +
        counterfactualResult.focus.delta_score + ').';
      renderSelection();
    } catch (_) {
      status.textContent = 'Could not evaluate counterfactual ablation.';
    }
  }

  function renderCircuitInspector(node) {
    const details = element('details', 'discover-circuit-panel');
    details.open = circuitOpen;
    details.addEventListener('toggle', () => { circuitOpen = details.open; });

    const activeScore = counterfactualResult?.focus?.id === node.id
      ? counterfactualResult.focus.ablated_score
      : (node.model_score ?? 0);

    const summary = element('summary', '');
    summary.append(
      element('span', '', 'Inspect Circuit · Attribution'),
      element('span', 'discover-circuit-score', 'f(x) = ' + Number(activeScore).toFixed(3))
    );
    details.append(summary);

    const body = element('div', 'discover-circuit-body');
    const attrs = counterfactualResult?.focus?.id === node.id
      ? counterfactualResult.focus.attributions
      : (node.attributions || []);

    const waterfall = element('div', 'discover-waterfall');
    if (!attrs.length) {
      waterfall.append(element('p', 'discover-meta', 'No active non-zero circuit units for this film.'));
    } else {
      const maxAbs = Math.max(0.05, ...attrs.map(a => Math.abs(a.contribution)));
      for (const attr of attrs) {
        const row = element('div', 'discover-attr-row');
        const isPos = attr.contribution >= 0;
        const meta = element('div', 'discover-attr-meta');
        meta.append(
          element('span', 'discover-attr-label', attr.label + ' (' + attr.value + ')'),
          element('span', 'discover-attr-val ' + (isPos ? 'is-pos' : 'is-neg'),
            (isPos ? '+' : '') + attr.contribution.toFixed(3))
        );
        const track = element('div', 'discover-attr-track');
        const bar = element('span', 'discover-attr-bar ' + (isPos ? 'is-pos' : 'is-neg'));
        const pct = Math.max(3, Math.min(48, (Math.abs(attr.contribution) / maxAbs) * 48));
        bar.setAttribute('style', 'width:' + pct.toFixed(1) + '%');
        track.append(bar);
        row.append(meta, track);
        waterfall.append(row);
      }
    }
    body.append(waterfall);

    // Counterfactual ablation controls (watched anchors + signal groups)
    const abBox = element('div', 'discover-ablation-box');
    abBox.append(element('div', 'discover-ablation-heading', 'Counterfactual Ablation (Click to Mute)'));
    const checks = element('div', 'discover-ablation-checks');

    for (const anchor of (node.nearest_anchors || [])) {
      const isMuted = mutedAnchors.has(anchor.id);
      const btn = button(
        'discover-ablation-toggle' + (isMuted ? ' is-muted' : ''),
        anchor.title + ' (' + Math.round(anchor.similarity * 100) + '%)',
        () => {
          if (mutedAnchors.has(anchor.id)) mutedAnchors.delete(anchor.id);
          else mutedAnchors.add(anchor.id);
          runCounterfactual(node.id);
        }
      );
      btn.setAttribute('aria-pressed', String(isMuted));
      checks.append(btn);
    }

    for (const [groupKey, label] of [['semantic', 'Embeddings'], ['genre', 'Genre'], ['director', 'Director'], ['recency', 'Recency']]) {
      const isMuted = mutedFeatures.has(groupKey);
      const btn = button(
        'discover-ablation-toggle' + (isMuted ? ' is-muted' : ''),
        label,
        () => {
          if (mutedFeatures.has(groupKey)) mutedFeatures.delete(groupKey);
          else mutedFeatures.add(groupKey);
          runCounterfactual(node.id);
        }
      );
      btn.setAttribute('aria-pressed', String(isMuted));
      checks.append(btn);
    }
    abBox.append(checks);

    if (counterfactualResult?.focus?.id === node.id) {
      const f = counterfactualResult.focus;
      const sign = f.delta_score >= 0 ? '+' : '';
      const banner = element('div', 'discover-delta-banner',
        'Score ' + f.baseline_score.toFixed(3) + ' → ' + f.ablated_score.toFixed(3) +
        ' (Δ ' + sign + f.delta_score.toFixed(3) + ') · Rank #' + f.baseline_rank + ' → #' + f.ablated_rank);
      abBox.append(banner, button('discover-text-button', 'Reset intervention', () => {
        mutedAnchors.clear();
        mutedFeatures.clear();
        counterfactualResult = null;
        renderSelection();
      }));
    }

    body.append(abBox);
    details.append(body);
    return details;
  }

  function renderSelection() {
    selection.replaceChildren();
    const node = visible.find(item => item.id === selected);

    // 1. Live Magnetic Lens preview when unlocked & sweeping the space
    if (!node && Array.isArray(lensNodes) && lensNodes.length) {
      if (panelMode) panelMode.textContent = 'MAGNETIC LENS · ' + lensNodes.length + ' IN REGION';
      selection.append(
        element('h2', '', 'Inside the lens'),
        element('p', 'discover-panel-copy', 'Click any film below or on the map to lock it, inspect its circuit, or bridge across space.')
      );
      for (const item of lensNodes) selection.append(neighborButton(item));
      return;
    }

    // 2. Overview state
    if (!node) {
      if (panelMode) panelMode.textContent = 'LATENT OBSERVATORY';
      const picks = topPicks();
      if (picks.length && !stacked.matches) {
        selection.append(element('h3', 'discover-starters-heading', 'Top recommendations'));
        for (const item of picks) selection.append(neighborButton(item, {isPick: true}));
      }
      if ((data.clusters || []).length) {
        selection.append(element('h3', 'discover-starters-heading', 'Semantic neighborhoods'));
        for (const cluster of data.clusters) {
          const members = visible.filter(item => (item.cluster_id || 'cluster-0') === cluster.id);
          if (!members.length) continue;
          const row = button('discover-cluster-choice', '', () => obs?.flyToCluster(cluster.id));
          row.append(element('span', '', cluster.label), element('small', '', String(members.length)));
          selection.append(row);
        }
      }
      if (data.preview || scope === 'watched') {
        const starters = visible.filter(item => item.is_watched).slice(0, 4);
        const list = starters.length ? starters : visible.slice(0, 4);
        if (list.length) {
          selection.append(element('h3', 'discover-starters-heading', 'Start with a landmark'));
          for (const item of list) selection.append(neighborButton(item));
        }
      }
      return;
    }

    // 3. Focused film state (Progressive Disclosure: Everyday surface + Expandable Circuit Inspector)
    if (panelMode) panelMode.textContent = 'LOCKED FILM';

    const hero = element('div', 'discover-hud-hero');
    const poster = image(node, 'discover-panel-poster');
    if (poster) hero.append(poster);
    else if (!node.poster) {
      hydrateMissingPoster(node, () => {
        if (!hero.isConnected || hero.querySelector('img')) return;
        const fresh = image(node, 'discover-panel-poster');
        if (fresh) hero.prepend(fresh);
      });
    }
    const metaCol = element('div', 'discover-hud-meta-col');
    const statusPill = element('span', 'discover-status-pill ' + (node.is_watched ? 'is-watched' : 'is-discover'));
    if (node.is_watched) {
      const lvl = normalizeSentimentLevel(node.rating);
      statusPill.append(document.createTextNode('Watched'));
      if (lvl) {
        const inline = element('span', 'discover-sentiment-inline');
        inline.append(document.createTextNode(' · '), sentimentSvg(lvl), document.createTextNode(sentimentLabel(lvl)));
        statusPill.append(inline);
      }
    } else {
      statusPill.textContent = 'To discover';
    }
    metaCol.append(statusPill);
    const heading = element('h2', '', node.title);
    heading.tabIndex = -1;
    metaCol.append(
      heading,
      element('p', 'discover-meta', [node.year, node.director].filter(Boolean).join(' · ')),
      element('p', 'discover-meta', node.genres)
    );
    hero.append(metaCol);
    selection.append(hero);

    const related = neighbors(node.id);
    const incoming = previousSelected && previousSelected !== node.id ? linkBetween(previousSelected, node.id) : null;
    const prevTitle = incoming ? data.nodes.find(n => n.id === previousSelected)?.title : null;
    const reasonText = incoming && prevTitle
      ? (incoming.reason || 'Nearest latent neighbor')
      : (!node.is_watched && node.reason && node.reason !== 'Explore this title')
        ? node.reason
        : (node.nearest_anchors?.[0]
          ? 'Close to ' + node.nearest_anchors[0].title + ' (' + Math.round(node.nearest_anchors[0].similarity * 100) + '% cosine similarity)'
          : null);

    if (reasonText) {
      const box = element('div', 'discover-reason-box');
      box.append(
        element('span', 'discover-reason-label', incoming && prevTitle ? 'FROM ' + prevTitle : 'WHY IT FITS'),
        element('p', 'discover-reason-text', reasonText)
      );
      selection.append(box);
    }

    selection.append(tags(node));

    const actions = element('div', 'discover-hud-actions');
    actions.append(
      button('discover-button discover-details', 'View details ↗', () => openDetails(node)),
      button('discover-button', 'Bridge to… ↔', () => {
        bridgePickerOpen = !bridgePickerOpen;
        renderSelection();
      }),
      button(
        'discover-button discover-seen-btn' + (quickRateOpenId === node.id ? ' is-active' : ''),
        node.is_watched ? 'Edit rating' : 'Seen it?',
        () => {
          quickRateOpenId = quickRateOpenId === node.id ? null : node.id;
          renderSelection();
        }
      )
    );
    selection.append(actions);

    if (quickRateOpenId === node.id) {
      selection.append(renderQuickRateStrip(node, false));
    }

    if (bridgePickerOpen) {
      const picker = element('div', 'discover-bridge-picker');
      picker.append(element('label', '', 'SLERP Geodesic Destination'));
      const row = element('div', 'discover-bridge-row');
      const sel = element('select', '');
      sel.setAttribute('aria-label', 'Bridge destination film');
      const candidates = data.nodes.filter(n => n.id !== node.id && n.has_embedding);
      for (const cand of candidates) {
        const opt = element('option', '', cand.title + (cand.year ? ' (' + cand.year + ')' : ''));
        opt.value = cand.id;
        sel.append(opt);
      }
      row.append(sel, button('discover-button', 'Go', () => runGeodesic(node.id, sel.value)));
      picker.append(row);
      selection.append(picker);
    }

    selection.append(feedback(node));

    // Researcher-grade progressive disclosure panel
    if (node.attributions?.length || node.nearest_anchors?.length) {
      selection.append(renderCircuitInspector(node));
    }

    const list = element('div', 'discover-neighbors');
    const tasteLinks = related.filter(r => r.link?.kind === 'taste');
    const lineageLinks = related.filter(r => r.link?.kind === 'director' || r.link?.kind === 'lineage');
    const otherLinks = related.filter(r => !['taste', 'director', 'lineage'].includes(r.link?.kind));

    const appendGroup = (label, items, modClass) => {
      if (!items.length) return;
      const heading = element('h3', 'discover-link-heading' + (modClass ? ' ' + modClass : ''));
      if (modClass) heading.append(element('b', 'discover-link-swatch'));
      heading.append(document.createTextNode(label + ' (' + items.length + ')'));
      list.append(heading);
      for (const {node: other, link} of items) list.append(neighborButton(other, {link}));
    };

    if (!related.length) {
      list.append(
        element('h3', '', 'Connections (0)'),
        element('p', 'discover-meta', 'No links in this filter view. Clear filters to restore connections.')
      );
    } else {
      appendGroup(node.is_watched ? 'Discoveries unlocked' : 'Taste anchors', tasteLinks, 'is-taste');
      appendGroup('Creative lineage', lineageLinks, 'is-lineage');
      appendGroup('Close on manifold', otherLinks, '');
    }
    list.append(button('discover-text-button', '← Back to overview', () => select(null)));
    selection.append(list);
  }

  function normalizeCatalogRec(item) {
    const isTv = Boolean(item.is_tv || item.tv_show === 1 || item.tv_show === true || item.tv_show === '1');
    const id = item.tmdb_id
      ? (isTv ? 'tv:' : 'movie:') + item.tmdb_id
      : (isTv ? 'tv:' : 'movie:') + String(item.title || '').toLowerCase().replace(/[^a-z0-9]/g, '') + ':' + String(item.year || '').slice(0, 4);
    let poster = String(item.poster || '').trim();
    if (!poster && typeof item.poster_path === 'string' && item.poster_path.startsWith('/')) {
      poster = 'https://image.tmdb.org/t/p/w500' + item.poster_path;
    }
    return {
      id,
      title: item.title || item.movie || 'Untitled',
      year: item.year || item.p_year || '',
      director: item.director || '',
      genres: item.genres || item.genre || '',
      poster,
      tmdb_id: item.tmdb_id || null,
      is_tv: isTv,
      is_watched: false,
      is_watchlist: Boolean(item.is_watchlist),
      reason: item.reason || '',
      model_score: typeof item.model_score === 'number' ? item.model_score : 0,
      nearest_anchors: [],
      _catalogOnly: true
    };
  }

  function maybeFetchCatalogRecs(baseCount) {
    if (view !== 'grid' || loading || failed || data.preview) return;
    if (recMode === 'watchlist' || search.value.trim()) return;
    if (!genre.value && media === 'all') return;
    if (baseCount >= 12) return;
    const cacheKey = media + '|' + genre.value;
    if (catalogRecsCache.has(cacheKey)) return;
    catalogRecsCache.set(cacheKey, []);
    if (catalogRecsController) catalogRecsController.abort();
    catalogRecsController = typeof AbortController !== 'undefined' ? new AbortController() : null;
    const params = new URLSearchParams({media_type: media, limit: '40'});
    if (genre.value) params.set('genre', genre.value);
    fetch('/api/discover/recommendations?' + params.toString(), {
      signal: catalogRecsController ? catalogRecsController.signal : undefined
    })
      .then(resp => (resp && resp.ok ? resp.json() : null))
      .then(payload => {
        if (!payload || !Array.isArray(payload.items)) return;
        const normalized = payload.items.map(normalizeCatalogRec);
        catalogRecsCache.set(cacheKey, normalized);
        if (view === 'grid' && (media + '|' + genre.value) === cacheKey) update();
      })
      .catch(() => {});
  }

  function recommendedItems() {
    if (recMode === 'watchlist') {
      const merged = [];
      const seen = new Set();
      for (const item of (data.watchlist_nodes || [])) {
        if (!item.is_watched && !seen.has(item.id)) {
          seen.add(item.id);
          merged.push(item);
        }
      }
      for (const item of data.nodes) {
        if (!item.is_watched && item.is_watchlist && !seen.has(item.id)) {
          seen.add(item.id);
          merged.push(item);
        }
      }
      return filterNodes(merged, media, genre.value, search.value, 'unwatched');
    }

    let base = filterNodes(data.nodes, media, genre.value, search.value, 'unwatched');
    if (!data.preview && !search.value.trim() && (genre.value || media !== 'all')) {
      const extra = catalogRecsCache.get(media + '|' + genre.value);
      if (Array.isArray(extra) && extra.length) {
        const seenIds = new Set(data.nodes.map(n => n.id));
        const merged = [...base];
        for (const item of extra) {
          if (!seenIds.has(item.id)) {
            seenIds.add(item.id);
            merged.push(item);
          }
        }
        base = merged;
      }
    }
    if (recMode === 'closest') {
      return [...base].sort((a, b) => {
        const fA = typeof a.familiarity_score === 'number' ? a.familiarity_score : (a.nearest_anchors?.[0]?.similarity || 0);
        const fB = typeof b.familiarity_score === 'number' ? b.familiarity_score : (b.nearest_anchors?.[0]?.similarity || 0);
        return (fB - fA) || ((b.model_score || 0) - (a.model_score || 0)) || String(a.title || '').localeCompare(String(b.title || ''));
      });
    }
    if (recMode === 'serendipity') {
      return [...base].sort((a, b) => {
        const sA = typeof a.serendipity_score === 'number'
          ? a.serendipity_score
          : ((a.model_score || 0) - 0.55 * (a.nearest_anchors?.[0]?.similarity || 0));
        const sB = typeof b.serendipity_score === 'number'
          ? b.serendipity_score
          : ((b.model_score || 0) - 0.55 * (b.nearest_anchors?.[0]?.similarity || 0));
        return (sB - sA) || String(a.title || '').localeCompare(String(b.title || ''));
      });
    }
    return base;
  }

  function renderGrid() {
    results.replaceChildren();
    const list = recommendedItems();
    list.forEach((node, index) => {
      const card = element('article', 'discover-card');
      const open = button('discover-card-open', '', () => openDetails(node));
      open.setAttribute('aria-label', 'View ' + node.title + ' details');
      const poster = element('span', 'discover-poster', 'No poster');
      attachHydratedPoster(poster, node, '', false);
      poster.append(element('span', 'discover-rank-badge', '#' + (index + 1)));
      if (node.is_watchlist) poster.append(element('span', 'discover-wl-badge', 'Watchlist'));
      open.append(poster, element('h2', '', node.title));

      card.append(
        open,
        element('p', 'discover-meta', [node.year, node.director].filter(Boolean).join(' · ')),
        element('p', 'discover-meta', node.genres)
      );

      const rationale = (node.reason && node.reason !== 'Explore this title')
        ? node.reason
        : (node.nearest_anchors?.[0]
          ? 'Close to ' + node.nearest_anchors[0].title + ' (' + Math.round(node.nearest_anchors[0].similarity * 100) + '%)'
          : '');
      if (rationale) card.append(element('p', 'discover-card-reason', rationale));

      const footer = element('div', 'discover-card-footer');
      footer.append(button('', 'Details', () => openDetails(node)));
      if (!node._catalogOnly && node.in_map !== false) {
        const locateBtn = button('', 'Locate ↗', () => {
          if (scope === 'watched') {
            scope = 'all';
            document.querySelectorAll('.discover-scopes button').forEach(el =>
              el.setAttribute('aria-pressed', String(el.dataset.scope === 'all'))
            );
          }
          setView('map');
          select(node.id);
        });
        locateBtn.setAttribute('aria-label', 'Locate ' + node.title + ' in Observatory');
        footer.append(locateBtn);
      }
      const seenBtn = button(
        'discover-seen-btn' + (quickRateOpenId === node.id ? ' is-active' : ''),
        'Seen it?',
        () => {
          quickRateOpenId = quickRateOpenId === node.id ? null : node.id;
          renderGrid();
        }
      );
      seenBtn.setAttribute('aria-expanded', String(quickRateOpenId === node.id));
      seenBtn.setAttribute('aria-label', 'Mark ' + node.title + ' as watched and rate');
      footer.append(seenBtn);
      card.append(footer);
      if (quickRateOpenId === node.id) {
        card.append(renderQuickRateStrip(node, true));
      }
      card.append(feedback(node));
      results.append(card);
    });
  }

  function syncObservatory() {
    if (!obs || !obs.supported) return;
    const connected = selected ? neighbors(selected).map(item => item.node.id) : [];
    const geodesic = geodesicData?.waypoints ? geodesicData.waypoints.map(w => w.id) : [];
    obs.setState({
      visible,
      selected,
      connected,
      geodesic,
      topPicks: topPicks().map(n => n.id),
      contours: contoursOn,
      lens: lensOn
    });
  }

  function select(id) {
    previousSelected = selected;
    selected = id || null;
    bridgePickerOpen = false;
    quickRateOpenId = null;
    mutedAnchors.clear();
    mutedFeatures.clear();
    counterfactualResult = null;
    if (!selected) {
      lensNodes = null;
      obs?.fitOverview();
    } else {
      lensNodes = null;
      obs?.flyToNode(selected, neighbors(selected).map(i => i.node.id));
    }
    syncObservatory();
    renderSelection();
    const node = visible.find(item => item.id === selected);
    status.textContent = node
      ? node.title + ' selected. ' + neighbors(selected).length + ' latent neighbors in view.'
      : '';
  }

  function setProjection(mode) {
    if (!['manifold', 'pca', 'semaxis', 'preference'].includes(mode)) return;
    projectionMode = mode;
    root.dataset.projection = mode;
    document.querySelectorAll('.discover-projections button').forEach(el =>
      el.setAttribute('aria-pressed', String(el.dataset.projection === mode))
    );
    if (semaxisBar) semaxisBar.hidden = mode !== 'semaxis';
    if (mode === 'semaxis') {
      if (semaxisCoords) obs?.setProjection('semaxis', semaxisCoords, semaxisMeta);
      else applySemAxis();
    } else {
      obs?.setProjection(mode);
    }
  }

  function update() {
    visible = filterNodes(data.nodes, media, genre.value, search.value, scope);
    if (selected && !visible.some(node => node.id === selected)) {
      selected = null;
      counterfactualResult = null;
    }

    const ids = new Set(visible.map(node => node.id));
    hasVisibleLinks = data.links.some(link => ids.has(link.source) && ids.has(link.target));
    const watched = visible.filter(node => node.is_watched).length;
    const recs = recommendedItems();
    if (scopesGroup) scopesGroup.hidden = view === 'grid';

    const noun = visible.length === 1 ? 'title' : 'titles';
    if (view === 'grid') {
      const wlCount = recs.filter(n => n.is_watchlist).length;
      get('count').textContent = recs.length + ' ranked ' + (recs.length === 1 ? 'recommendation' : 'recommendations') +
        (wlCount ? ' · ' + wlCount + ' in watchlist' : '');
    } else {
      get('count').textContent = visible.length + ' ' + noun + ' · ' + watched + ' watched · ' + (visible.length - watched) + ' to discover';
    }

    workspace.hidden = view !== 'map' || !visible.length || !data.links.length;
    if (recView) recView.hidden = view !== 'grid' || !recs.length;
    results.hidden = view !== 'grid' || !recs.length;
    status.textContent = loading ? 'Loading your latent space…' : '';
    notice();

    const activeEmpty = view === 'grid' ? !recs.length : !visible.length;
    if (failed) {
      notice('Your latent observatory is temporarily unavailable.', 'Please try again in a moment.', 'retry');
    } else if (!loading && activeEmpty) {
      notice(
        data.nodes.length ? 'No titles match these filters.' : 'Your next discovery is on its way.',
        data.nodes.length ? 'Try another title, director, format, or genre.' : 'No recommendations are available right now. Try again shortly.',
        data.nodes.length ? 'clear' : 'retry'
      );
    } else if (!loading && view === 'map' && !hasVisibleLinks) {
      if (data.links.length) status.textContent = 'No connections with these filters. Clear filters or switch to Recommendations.';
      else notice('No connections in this view.', 'You can still browse ranked recommendations.', 'use-grid');
    }

    const filterTotal = Number(Boolean(genre.value)) + Number(view === 'map' && scope !== 'all');
    filterCount.hidden = !filterTotal;
    filterCount.textContent = filterTotal ? String(filterTotal) : '';
    if (filters?.classList) filters.classList.toggle('has-active', filterTotal > 0);
    const filterFooter = get('filter-footer');
    if (filterFooter) filterFooter.hidden = !filterTotal;

    root.dataset.view = view;
    root.dataset.projection = projectionMode;
    document.querySelectorAll('.discover-views button').forEach(el =>
      el.setAttribute('aria-pressed', String(el.dataset.view === view))
    );

    const picks = stacked.matches ? topPicks() : [];
    const morePicks = get('more-picks');
    mobilePicks.hidden = !picks.length;
    get('picks-list').replaceChildren(...picks.slice(0, 1).map(node => neighborButton(node, {isPick: true})));
    morePicks.hidden = picks.length < 2;
    if (morePicks.hidden) morePicks.open = false;
    get('extra-picks').replaceChildren(...picks.slice(1).map(node => neighborButton(node, {isPick: true})));

    renderSelection();
    if (view === 'grid') {
      renderGrid();
      maybeFetchCatalogRecs(recs.length);
    }
    if (!workspace.hidden) syncObservatory();
  }

  function setView(value) {
    view = value;
    update();
    if (view === 'map') obs?.resize();
  }

  async function load() {
    const id = ++requestId;
    if (controller) controller.abort();
    controller = new AbortController();
    loading = true;
    failed = false;
    root.setAttribute('aria-busy', 'true');
    update();
    try {
      const response = await fetch('/api/discover/map?show_disliked=' + (showDisliked ? '1' : '0'), {
        signal: controller.signal
      });
      if (!response.ok) throw new Error('Map unavailable');
      const payload = await response.json();
      if (id !== requestId) return;
      if (!Array.isArray(payload.nodes) || !Array.isArray(payload.links)) throw new Error('Invalid map');
      data = payload;
      catalogRecsCache.clear();
      semaxisCoords = null;
      semaxisMeta = null;
      clearGeodesic();

      if (modelBadge && data.projection?.model?.schema) {
        modelBadge.textContent = data.projection.model.schema;
      }
      populateSemAxisSelectors();
      obs?.setData({
        nodes: data.nodes,
        links: data.links,
        clusters: data.clusters || [],
        projection: data.projection || {}
      });

      const value = genre.value;
      genre.replaceChildren(element('option', '', 'All genres'));
      genre.firstChild.value = '';
      const genres = [...new Set(data.nodes.flatMap(genresOf))].sort((a, b) => a.localeCompare(b));
      for (const name of genres) {
        const option = element('option', '', name);
        option.value = name;
        genre.append(option);
      }
      genre.value = genres.includes(value) ? value : '';
      disliked.hidden = !data.preview;

      const coverageEl = get('coverage');
      if (coverageEl) coverageEl.textContent = '';
      failed = false;
    } catch (error) {
      if (id !== requestId || error.name === 'AbortError') return;
      failed = true;
      data = {nodes: [], links: [], clusters: [], projection: {}, coverage: {}};
      selected = null;
      get('coverage').textContent = '';
    } finally {
      if (id === requestId) {
        loading = false;
        root.setAttribute('aria-busy', 'false');
        update();
        obs?.resize();
      }
    }
  }

  // Initialize Observatory canvas
  if (Observatory && canvas) {
    obs = Observatory.create(canvas, {
      onSelect: id => select(id),
      onBridge: (srcId, dstId) => runGeodesic(srcId, dstId),
      onHoverNode: node => {
        if (node && !node.poster) hydrateMissingPoster(node, () => syncObservatory());
      },
      onLens: nodes => {
        if (selected) return;
        lensNodes = nodes;
        renderSelection();
      }
    });
  }

  // Wire UI controls
  document.querySelectorAll('.discover-formats button').forEach(control => control.addEventListener('click', () => {
    media = control.dataset.media;
    document.querySelectorAll('.discover-formats button').forEach(el =>
      el.setAttribute('aria-pressed', String(el === control))
    );
    update();
  }));

  document.querySelectorAll('.discover-views button').forEach(control => control.addEventListener('click', () => {
    setView(control.dataset.view);
  }));

  document.querySelectorAll('.discover-projections button').forEach(control => control.addEventListener('click', () => {
    setProjection(control.dataset.projection);
  }));

  document.querySelectorAll('.discover-scopes button').forEach(control => control.addEventListener('click', () => {
    scope = control.dataset.scope;
    document.querySelectorAll('.discover-scopes button').forEach(el =>
      el.setAttribute('aria-pressed', String(el === control))
    );
    update();
  }));

  document.querySelectorAll('.discover-rec-modes button').forEach(control => control.addEventListener('click', () => {
    recMode = control.dataset.recMode;
    document.querySelectorAll('.discover-rec-modes button').forEach(el =>
      el.setAttribute('aria-pressed', String(el === control))
    );
    update();
  }));

  stacked.addEventListener('change', update);
  search.addEventListener('input', update);
  genre.addEventListener('change', update);

  get('semaxis-apply')?.addEventListener('click', applySemAxis);
  get('geodesic-close')?.addEventListener('click', clearGeodesic);
  get('lens-toggle')?.addEventListener('click', () => {
    lensOn = !lensOn;
    get('lens-toggle').setAttribute('aria-pressed', String(lensOn));
    if (!lensOn) { lensNodes = null; renderSelection(); }
    syncObservatory();
  });
  get('zoom-in').addEventListener('click', () => obs?.zoom(1.45));
  get('zoom-out').addEventListener('click', () => obs?.zoom(0.68));
  get('fit').addEventListener('click', () => select(null));
  get('retry').addEventListener('click', load);
  get('use-grid').addEventListener('click', () => setView('grid'));
  get('clear').addEventListener('click', () => {
    search.value = '';
    genre.value = '';
    media = 'all';
    scope = 'all';
    recMode = 'ranked';
    document.querySelectorAll('.discover-formats button').forEach(el =>
      el.setAttribute('aria-pressed', String(el.dataset.media === 'all'))
    );
    document.querySelectorAll('.discover-scopes button').forEach(el =>
      el.setAttribute('aria-pressed', String(el.dataset.scope === 'all'))
    );
    document.querySelectorAll('.discover-rec-modes button').forEach(el =>
      el.setAttribute('aria-pressed', String(el.dataset.recMode === 'ranked'))
    );
    update();
    obs?.fitOverview();
  });

  get('filters-reset')?.addEventListener('click', () => {
    genre.value = '';
    scope = 'all';
    document.querySelectorAll('.discover-scopes button').forEach(el =>
      el.setAttribute('aria-pressed', String(el.dataset.scope === 'all'))
    );
    update();
  });

  if (typeof document.addEventListener === 'function' && filters) {
    document.addEventListener('click', event => {
      if (filters.open && !filters.contains(event.target)) {
        filters.open = false;
      }
    });
    document.addEventListener('keydown', event => {
      if (event.key === 'Escape' && filters.open) {
        filters.open = false;
        filters.querySelector('summary')?.focus();
      }
    });
  }

  disliked.addEventListener('click', () => {
    showDisliked = !showDisliked;
    disliked.setAttribute('aria-pressed', String(showDisliked));
    disliked.textContent = showDisliked ? 'Hide not interested' : 'Show not interested';
    load();
  });

  canvas.addEventListener('keydown', event => {
    if (event.key === 'Escape' || event.key === 'Home') { event.preventDefault(); select(null); }
    else if (event.key === '+' || event.key === '=') { event.preventDefault(); obs?.zoom(1.3); }
    else if (event.key === '-') { event.preventDefault(); obs?.zoom(0.76); }
  });

  if (typeof ResizeObserver !== 'undefined') {
    new ResizeObserver(() => obs?.resize()).observe(canvas);
  } else {
    window.addEventListener('resize', () => obs?.resize());
  }

  load();
})();
