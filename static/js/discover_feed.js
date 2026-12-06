(() => {
  'use strict';
  const genresOf = node => String(node.genres || '').split(',').map(s => s.trim()).filter(Boolean);
  function filterNodes(nodes, media, genre, query, scope = 'all') {
    const needle = query.trim().toLowerCase();
    return nodes.filter(node => (media === 'all' || node.is_tv === (media === 'tv')) &&
      (scope === 'all' || node.is_watched === (scope === 'watched')) &&
      (!genre || genresOf(node).some(value => value.toLowerCase() === genre.toLowerCase())) &&
      (!needle || [node.title, node.director].join(' ').toLowerCase().includes(needle)));
  }
  function layoutGraph(nodes, links, clusters = []) {
    const metadata = new Map(clusters.map(cluster => [cluster.id, cluster])), grouped = new Map();
    for (const node of [...nodes].sort((a, b) => a.id.localeCompare(b.id))) {
      const id = node.cluster_id || 'cluster-0';
      if (!grouped.has(id)) grouped.set(id, []);
      grouped.get(id).push(node);
    }
    const groups = [...grouped].sort(([a], [b]) => a.localeCompare(b)).map(([id, members], i) => ({
      id, label: metadata.get(id)?.label || 'Film neighborhood',
      representative: metadata.get(id)?.representative || members[0].id,
      members, color: i % 8, radius: 60 + 26 * Math.sqrt(members.length)
    }));
    const largest = Math.max(0, ...groups.map(group => group.radius));
    const orbit = groups.length < 2 ? 0 : (2 * largest + 110) / (2 * Math.sin(Math.PI / groups.length));
    const points = [];
    groups.forEach((group, i) => {
      const angle = -Math.PI / 2 + i * Math.PI * 2 / groups.length;
      group.x = Math.cos(angle) * orbit; group.y = Math.sin(angle) * orbit;
      group.members.forEach((node, j) => {
        const distance = (group.radius - 35) * Math.sqrt((j + .5) / group.members.length);
        points.push({id: node.id, cluster: group.id, x: group.x + Math.cos(j * 2.399963) * distance,
          y: group.y + Math.sin(j * 2.399963) * distance, dx: 0, dy: 0});
      });
    });
    const byId = new Map(points.map(point => [point.id, point]));
    const byGroup = new Map(groups.map(group => [group.id, group]));
    const edges = links.map(link => ({a: byId.get(link.source), b: byId.get(link.target), weight: link.weight}))
      .filter(edge => edge.a && edge.b);
    // Settle each neighborhood once; filtering and exploration keep its landmarks fixed.
    for (let step = 0; step < 160; step++) {
      for (const point of points) {
        const group = byGroup.get(point.cluster);
        point.dx = (group.x - point.x) * .012; point.dy = (group.y - point.y) * .012;
      }
      for (let i = 0; i < points.length; i++) {
        for (let j = i + 1; j < points.length; j++) {
          const a = points[i], b = points[j], x = a.x - b.x, y = a.y - b.y;
          if (a.cluster !== b.cluster) continue;
          const distance = Math.max(1, Math.hypot(x, y)), force = 1700 / (distance * distance);
          a.dx += x / distance * force; a.dy += y / distance * force;
          b.dx -= x / distance * force; b.dy -= y / distance * force;
        }
      }
      for (const {a, b, weight} of edges) {
        if (a.cluster !== b.cluster) continue;
        const x = b.x - a.x, y = b.y - a.y, distance = Math.max(1, Math.hypot(x, y));
        const force = (distance - 70) * .018 * Math.max(.2, weight);
        a.dx += x / distance * force; a.dy += y / distance * force;
        b.dx -= x / distance * force; b.dy -= y / distance * force;
      }
      const cooling = 1 - step / 180;
      for (const point of points) {
        point.x += Math.max(-12, Math.min(12, point.dx)) * cooling;
        point.y += Math.max(-12, Math.min(12, point.dy)) * cooling;
        const group = byGroup.get(point.cluster), dx = point.x - group.x, dy = point.y - group.y;
        const distance = Math.hypot(dx, dy), limit = group.radius - 25;
        if (distance > limit) { point.x = group.x + dx / distance * limit; point.y = group.y + dy / distance * limit; }
      }
    }
    byId.clusters = groups;
    return byId;
  }
  if (typeof module !== 'undefined' && module.exports) module.exports = {filterNodes, layoutGraph};
  if (typeof document === 'undefined') return;
  const get = id => document.getElementById('discover-' + id);
  const root = document.getElementById('discover');
  if (!root) return;
  const svg = get('map'), camera = get('map-camera'), nodeLayer = get('map-nodes'), linkLayer = get('map-links'), clusterLayer = get('map-clusters');
  const results = get('results'), status = get('status'), workspace = get('map-workspace'), selection = get('selection');
  const search = get('search'), genre = get('genre'), disliked = get('disliked-toggle');
  const filters = get('filters'), filterCount = get('filter-count'), mobilePicks = get('mobile-picks');
  const stacked = window.matchMedia('(max-width: 800px)');
  const syncFilters = () => { filters.open = !stacked.matches; };
  syncFilters();
  stacked.addEventListener('change', syncFilters);
  let data = {nodes: [], links: [], coverage: {}}, visible = [], selected = null, media = 'all', scope = 'all', view = 'map';
  let positions = new Map(), nodeElements = new Map(), linkElements = [], requestId = 0, showDisliked = false;
  let loading = false, failed = false, controller = null, pointerMoved = false;
  let activeCluster = null, drawn = [], clusterElements = [], overviewScale = 1;
  const viewport = {width: 1100, height: 700, x: 550, y: 350, scale: 1};
  let hasVisibleLinks = false;
  const pointers = new Map();
  const pendingFeedback = new Set();
  function element(tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined) el.textContent = text;
    return el;
  }
  function button(className, label, action) {
    const el = element('button', className, label); el.type = 'button';
    el.addEventListener('click', action); return el;
  }
  function svgElement(tag, attrs) {
    const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [name, value] of Object.entries(attrs)) el.setAttribute(name, value);
    return el;
  }
  function posterUrl(node) {
    if (!node.poster) return null;
    try {
      const url = new URL(node.poster, location.origin);
      if (url.protocol !== 'https:' && !(url.origin === location.origin && url.protocol === location.protocol)) return null;
      return url.href;
    } catch (_) { return null; }
  }
  function image(node, className) {
    const url = posterUrl(node); if (!url) return null;
    const img = element('img', className); img.src = url; img.alt = ''; img.loading = 'lazy';
    img.addEventListener('error', () => img.remove(), {once: true}); return img;
  }
  function notice(title = '', copy = '', action = '') {
    get('notice').hidden = !title;
    get('notice-title').textContent = title; get('notice-copy').textContent = copy;
    for (const name of ['retry', 'clear', 'use-grid']) get(name).hidden = action !== name;
  }
  function openDetails(node) {
    if (typeof window.openMovieDrawer === 'function') window.openMovieDrawer({
      title: node.title, year: node.year, director: node.director, poster: node.poster,
      tmdb_id: node.tmdb_id, is_tv: node.is_tv
    });
  }
  function feedback(node) {
    const group = element('div', 'discover-feedback');
    if (!data.preview || !node.feedback_key) return group;
    for (const [answer, label] of [['interested', 'Interested'], ['not_interested', 'Not interested']]) {
      const control = button('', label, async () => {
        if (pendingFeedback.has(node.feedback_key)) return;
        pendingFeedback.add(node.feedback_key);
        const token = document.querySelector('meta[name="csrf-token"]')?.content || '';
        group.querySelectorAll('button').forEach(el => { el.disabled = true; });
        try {
          const response = await fetch('/api/discover/local-preview', {
            method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRFToken': token},
            body: JSON.stringify({key: node.feedback_key, answer})
          });
          if (!response.ok) throw new Error('Feedback failed');
          await load();
        } catch (_) { status.textContent = 'Could not save feedback. Please try again.'; }
        finally {
          pendingFeedback.delete(node.feedback_key);
          group.querySelectorAll('button').forEach(el => { el.disabled = false; });
          renderSelection(); if (view === 'grid') renderGrid();
        }
      });
      control.disabled = pendingFeedback.has(node.feedback_key);
      control.setAttribute('aria-pressed', String(node.feedback === answer)); group.append(control);
    }
    return group;
  }
  function tags(node) {
    const group = element('div', 'discover-tags');
    group.append(element('span', 'discover-tag', node.is_watched ? 'Watched' : 'To discover'));
    if (node.is_tv) group.append(element('span', 'discover-tag', 'Series'));
    if (node.is_watchlist) group.append(element('span', 'discover-tag', 'In watchlist'));
    return group;
  }
  function neighbors(id) {
    const ids = new Set(visible.map(node => node.id)), weights = new Map();
    for (const link of data.links) {
      const other = link.source === id ? link.target : link.target === id ? link.source : null;
      if (other && ids.has(other)) weights.set(other, link.weight);
    }
    return visible.filter(node => weights.has(node.id)).sort((a, b) => weights.get(b.id) - weights.get(a.id) || a.id.localeCompare(b.id)).slice(0, 8);
  }
  function neighborButton(node, isPick = false) {
    const control = button(isPick ? 'discover-neighbor discover-pick' : 'discover-neighbor', '', () => {
      if (isPick && !hasVisibleLinks) openDetails(node);
      else {
        select(node.id);
        if (isPick) selection.querySelector('h2')?.focus();
      }
    });
    const poster = image(node); if (poster) control.append(poster);
    const text = element('span', '', node.title);
    const watchStatus = node.is_watched ? 'Watched' : 'To discover';
    const label = isPick && node.is_watchlist ? 'In watchlist' : watchStatus;
    text.append(element('small', '', [node.year, label].filter(Boolean).join(' · ')));
    if (isPick && node.reason && node.reason !== 'Explore this title') {
      text.append(element('small', 'discover-pick-reason', node.reason));
    }
    const arrow = element('i', 'fa-solid fa-arrow-right'); arrow.setAttribute('aria-hidden', 'true');
    control.append(text, arrow); return control;
  }
  function topPicks() {
    // The map response already puts recommendations in rank order.
    return view === 'map' && scope !== 'watched' && !data.preview
      ? visible.filter(node => !node.is_watched).slice(0, 3) : [];
  }
  function renderSelection() {
    selection.replaceChildren();
    const node = visible.find(item => item.id === selected);
    if (!node) {
      const group = positions.clusters?.find(cluster => cluster.id === activeCluster);
      if (group) {
        const members = visible.filter(item => (item.cluster_id || 'cluster-0') === group.id);
        selection.append(element('h2', '', group.label), element('p', 'discover-panel-copy',
          members.length + ' related titles in this view. Select a film to follow its connections.'));
        for (const item of members.slice(0, 6)) selection.append(neighborButton(item));
        selection.append(button('discover-text-button', 'Back to the overview', () => select(null)));
        return;
      }
      selection.append(element('h2', '', 'Where to next?'), element('p', 'discover-panel-copy',
        'Explore a neighborhood of related films. Zoom in for posters, or select a film to reveal its connections.'));
      const picks = topPicks();
      if (picks.length && !stacked.matches) {
        selection.append(element('h3', 'discover-starters-heading', 'Top picks'));
        for (const item of picks) selection.append(neighborButton(item, true));
      }
      for (const cluster of positions.clusters || []) {
        const members = visible.filter(item => (item.cluster_id || 'cluster-0') === cluster.id);
        if (!members.length) continue;
        const control = button('discover-cluster-choice', '', () => focusCluster(cluster.id));
        control.setAttribute('style', '--cluster-color:var(--discover-cluster-' + cluster.color + ')');
        control.append(element('span', 'discover-cluster-dot'), element('span', '', cluster.label), element('small', '', String(members.length)));
        selection.append(control);
      }
      if (data.preview || scope === 'watched') {
        const starters = visible.filter(item => item.is_watched).slice(0, 4);
        const startingTitles = starters.length ? starters : visible.slice(0, 4);
        if (startingTitles.length) {
          selection.append(element('h3', 'discover-starters-heading', 'START WITH A FILM'));
          for (const item of startingTitles) selection.append(neighborButton(item));
        }
      }
      return;
    }
    const poster = image(node, 'discover-panel-poster'); if (poster) selection.append(poster);
    const heading = element('h2', '', node.title);
    heading.tabIndex = -1;
    selection.append(heading,
      element('p', 'discover-meta', [node.year, node.director].filter(Boolean).join(' · ')),
      element('p', 'discover-meta', node.genres), tags(node),
      button('discover-button discover-details', 'View details ↗', () => openDetails(node)), feedback(node));
    const related = neighbors(node.id), list = element('div', 'discover-neighbors');
    list.append(element('h3', '', 'EXPLORE NEARBY'));
    if (!related.length) list.append(element('p', 'discover-meta', 'No connections in this view. Try clearing your filters.'));
    for (const other of related) list.append(neighborButton(other));
    list.append(button('discover-text-button', 'Back to the overview', () => select(null)));
    selection.append(list);
  }
  function renderGrid() {
    results.replaceChildren();
    for (const node of visible) {
      const card = element('article', 'discover-card');
      const open = button('discover-card-open', '', () => openDetails(node));
      open.setAttribute('aria-label', 'View ' + node.title + ' details');
      const poster = element('span', 'discover-poster', 'No poster'), img = image(node);
      if (img) poster.append(img);
      open.append(poster, element('h2', '', node.title));
      card.append(open, element('p', 'discover-meta', [node.year, node.director].filter(Boolean).join(' · ')),
        element('p', 'discover-meta', node.genres), tags(node), feedback(node));
      results.append(card);
    }
  }
  function buildSvg() {
    nodeLayer.replaceChildren(); linkLayer.replaceChildren(); clusterLayer.replaceChildren();
    nodeElements = new Map(); linkElements = []; clusterElements = [];
    for (const cluster of positions.clusters) {
      const group = svgElement('g', {class: 'discover-map-cluster', role: 'button', tabindex: '0',
        'data-cluster': cluster.id, transform: 'translate(' + cluster.x + ',' + cluster.y + ')',
        style: '--cluster-color:var(--discover-cluster-' + cluster.color + ')'});
      const region = svgElement('circle', {class: 'discover-cluster-region', r: cluster.radius});
      const label = svgElement('text', {class: 'discover-cluster-label', 'text-anchor': 'middle'});
      label.textContent = cluster.label;
      const count = svgElement('text', {class: 'discover-cluster-count', 'text-anchor': 'middle'});
      group.append(region, label, count);
      group.addEventListener('click', () => { if (!pointerMoved) focusCluster(cluster.id); });
      group.addEventListener('keydown', event => {
        if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); focusCluster(cluster.id); }
      });
      clusterLayer.append(group); clusterElements.push({cluster, group, label, count});
    }
    for (const link of data.links) {
      const a = positions.get(link.source), b = positions.get(link.target);
      if (!a || !b) continue;
      const el = svgElement('line', {x1: a.x, y1: a.y, x2: b.x, y2: b.y, class: 'discover-map-link'});
      linkLayer.append(el); linkElements.push({el, link});
    }
    data.nodes.forEach((node, index) => {
      const point = positions.get(node.id), cluster = positions.clusters.find(item => item.id === point.cluster);
      const group = svgElement('g', {class: 'discover-map-node', transform: 'translate(' + point.x + ',' + point.y + ')',
        role: 'button', tabindex: '-1', 'aria-label': 'Explore ' + node.title + (node.is_watched ? ', watched' : ', to discover'),
        'aria-pressed': 'false', 'data-watched': String(node.is_watched),
        style: '--cluster-color:var(--discover-cluster-' + cluster.color + ')'});
      const hit = svgElement('circle', {class: 'discover-node-hit', r: 18});
      const mark = svgElement(node.is_watched ? 'path' : 'circle', {class: 'discover-node-mark'});
      const ring = svgElement('circle', {class: 'discover-node-watchlist', r: 10});
      ring.style.display = node.is_watchlist ? '' : 'none';
      const defs = svgElement('defs', {}), clip = svgElement('clipPath', {id: 'discover-map-poster-' + index});
      const clipRect = svgElement('rect', {}); clip.append(clipRect); defs.append(clip);
      const frame = svgElement('rect', {class: 'discover-node-poster-frame'});
      const poster = svgElement('image', {class: 'discover-node-poster', preserveAspectRatio: 'xMidYMid slice',
        'clip-path': 'url(#discover-map-poster-' + index + ')'});
      const label = svgElement('text', {class: 'discover-node-label', 'text-anchor': 'middle'});
      label.textContent = node.title.length > 32 ? node.title.slice(0, 30) + '?' : node.title;
      const title = svgElement('title', {}); title.textContent = node.title;
      group.append(defs, frame, poster, ring, mark, hit, label, title);
      group.addEventListener('click', () => { if (!pointerMoved) select(node.id); });
      group.addEventListener('keydown', event => {
        if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); select(node.id); }
        if (['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) {
          event.preventDefault(); event.stopPropagation();
          let index = drawn.findIndex(item => item.id === node.id);
          if (event.key === 'Home') index = 0;
          else if (event.key === 'End') index = drawn.length - 1;
          else index = (index + (['ArrowLeft', 'ArrowUp'].includes(event.key) ? -1 : 1) + drawn.length) % drawn.length;
          const next = drawn[index];
          if (next) { select(next.id); nodeElements.get(next.id).group.focus(); }
        }
      });
      const elements = {group, hit, mark, ring, label, poster, frame, clipRect, posterFailed: false, posterLoaded: false};
      poster.addEventListener('load', () => { elements.posterLoaded = true; paint(); });
      poster.addEventListener('error', () => { elements.posterFailed = true; paint(); });
      nodeLayer.append(group); nodeElements.set(node.id, elements);
    });
  }
  function paint() {
    const ids = new Set(visible.map(node => node.id));
    const connected = new Set(selected ? neighbors(selected).map(node => node.id) : []);
    const scale = viewport.scale, groups = positions.clusters || [];
    const overview = !selected && !activeCluster && scale < overviewScale * 1.6 && groups.length > 1;
    const featured = new Set(), overviewLabels = new Set();
    for (const {cluster, group, label, count} of clusterElements) {
      const members = visible.filter(node => (node.cluster_id || 'cluster-0') === cluster.id);
      const representatives = [...members].sort((a, b) =>
        Number(b.id === cluster.representative) - Number(a.id === cluster.representative) ||
        Number(b.is_watched) - Number(a.is_watched) || a.id.localeCompare(b.id));
      representatives.slice(0, 3).forEach(node => featured.add(node.id));
      if (representatives[0]) overviewLabels.add(representatives[0].id);
      group.style.display = members.length ? '' : 'none';
      group.classList.toggle('is-muted', Boolean(selected));
      group.classList.toggle('is-active', cluster.id === activeCluster);
      group.setAttribute('aria-label', 'Explore ' + cluster.label + ', ' + members.length + ' titles');
      group.setAttribute('aria-pressed', String(cluster.id === activeCluster));
      label.setAttribute('y', -cluster.radius - 20 / scale);
      const maxLabel = viewport.width < 500 ? 18 : 30;
      label.textContent = cluster.label.length > maxLabel ? cluster.label.slice(0, maxLabel - 1) + '…' : cluster.label;
      label.style.fontSize = (viewport.width < 500 ? 10.5 : 12) / scale + 'px'; label.style.strokeWidth = 4 / scale + 'px';
      count.setAttribute('y', -cluster.radius - 5 / scale);
      count.style.fontSize = (viewport.width < 500 ? 9 : 10) / scale + 'px'; count.style.strokeWidth = 3 / scale + 'px';
      count.textContent = members.length + ' titles';
    }
    drawn = visible.filter(node => !overview || featured.has(node.id));
    const drawnIds = new Set(drawn.map(node => node.id));
    camera.setAttribute('transform', 'translate(' + viewport.x + ',' + viewport.y + ') scale(' + scale + ')');
    for (const {el, link} of linkElements) {
      const other = link.source === selected ? link.target : link.target === selected ? link.source : null;
      const active = Boolean(other && connected.has(other) && ids.has(link.source) && ids.has(link.target));
      el.style.display = active ? '' : 'none';
      el.classList.toggle('is-connected', active);
    }
    const priority = [...drawn].sort((a, b) =>
      Number(b.id === selected) - Number(a.id === selected) ||
      Number(connected.has(b.id)) - Number(connected.has(a.id)) ||
      Number(b.is_watched) - Number(a.is_watched) || a.id.localeCompare(b.id));
    const overlaps = (a, b) => a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
    const posters = new Set(), posterBoxes = [], labelBoxes = [], labeled = new Set();
    for (const node of priority) {
      const point = positions.get(node.id), x = point.x * scale + viewport.x, y = point.y * scale + viewport.y;
      if (overview || scale < .6 || posters.size >= 36 || !posterUrl(node) || nodeElements.get(node.id).posterFailed ||
          (selected && node.id !== selected && !connected.has(node.id)) ||
          x < 25 || x > viewport.width - 25 || y < 75 || y > viewport.height - 55) continue;
      const box = {id: node.id, left: x - 22, right: x + 22, top: y - 30, bottom: y + 52};
      if (posterBoxes.some(other => overlaps(box, other))) continue;
      posters.add(node.id); posterBoxes.push(box);
    }
    for (const node of priority) {
      if ((selected && node.id !== selected && !connected.has(node.id)) ||
          (overview && (viewport.width < 500 || !overviewLabels.has(node.id))) || labeled.size >= 24) continue;
      const point = positions.get(node.id), x = point.x * scale + viewport.x;
      const y = point.y * scale + viewport.y + (posters.has(node.id) ? 42 : 22);
      if (x < 20 || x > viewport.width - 20 || y < 48 || y > viewport.height - 10) continue;
      const half = Math.min(32, node.title.length) * 3.1;
      const box = {left: x - half, right: x + half, top: y - 11, bottom: y + 4};
      if (node.id !== selected && (labelBoxes.some(other => overlaps(box, other)) ||
          posterBoxes.some(other => other.id !== node.id && overlaps(box, other)))) continue;
      labelBoxes.push(box); labeled.add(node.id);
    }
    for (const node of data.nodes) {
      const el = nodeElements.get(node.id), hasPoster = posters.has(node.id);
      el.group.style.display = drawnIds.has(node.id) ? '' : 'none';
      el.group.classList.toggle('is-selected', node.id === selected);
      el.group.classList.toggle('is-dimmed', Boolean(selected) && node.id !== selected && !connected.has(node.id));
      el.group.setAttribute('aria-pressed', String(node.id === selected));
      el.group.setAttribute('tabindex', node.id === (selected || drawn[0]?.id) ? '0' : '-1');
      el.hit.setAttribute('r', (hasPoster ? 28 : 18) / scale);
      const offset = hasPoster ? 'translate(' + 16 / scale + ',' + 20 / scale + ')' : '';
      el.mark.setAttribute('transform', offset); el.ring.setAttribute('transform', offset);
      el.ring.setAttribute('r', 10 / scale);
      const r = (node.is_watched ? 7 : 5) / scale;
      if (node.is_watched) el.mark.setAttribute('d', 'M 0 ' + -r + ' L ' + r + ' 0 L 0 ' + r + ' L ' + -r + ' 0 Z');
      else el.mark.setAttribute('r', r);
      el.mark.style.strokeWidth = (node.id === selected ? 3 : 2) / scale;
      el.ring.style.strokeWidth = 1 / scale; el.ring.style.strokeDasharray = 2 / scale + ' ' + 2 / scale;
      el.poster.style.display = hasPoster ? '' : 'none';
      el.frame.style.display = hasPoster && el.posterLoaded ? '' : 'none';
      if (hasPoster) {
        if (!el.poster.getAttribute('href')) el.poster.setAttribute('href', posterUrl(node));
        for (const rect of [el.poster, el.frame, el.clipRect]) {
          rect.setAttribute('x', -17 / scale); rect.setAttribute('y', -25 / scale);
          rect.setAttribute('width', 34 / scale); rect.setAttribute('height', 50 / scale);
          rect.setAttribute('rx', 3 / scale);
        }
      }
      el.label.setAttribute('y', (hasPoster ? 42 : 22) / scale);
      el.label.style.fontSize = 11 / scale + 'px';
      el.label.style.strokeWidth = 4 / scale + 'px'; el.label.style.display = labeled.has(node.id) ? '' : 'none';
    }
  }
  function frameBounds(left, right, top, bottom, padding = 55) {
    viewport.scale = Math.max(.08, Math.min(3, (viewport.width - padding * 2) / Math.max(140, right - left),
      (viewport.height - padding * 2 - 25) / Math.max(140, bottom - top)));
    viewport.x = viewport.width / 2 - (left + right) / 2 * viewport.scale;
    viewport.y = viewport.height / 2 + 10 - (top + bottom) / 2 * viewport.scale;
  }
  function frameNodes(nodes) {
    const points = nodes.map(node => positions.get(node.id));
    if (!points.length) return;
    frameBounds(Math.min(...points.map(p => p.x)), Math.max(...points.map(p => p.x)),
      Math.min(...points.map(p => p.y)), Math.max(...points.map(p => p.y)), 80);
  }
  function fit() {
    const groups = (positions.clusters || []).filter(group => visible.some(node => (node.cluster_id || 'cluster-0') === group.id));
    if (!groups.length) return;
    frameBounds(Math.min(...groups.map(group => group.x - group.radius)), Math.max(...groups.map(group => group.x + group.radius)),
      Math.min(...groups.map(group => group.y - group.radius)), Math.max(...groups.map(group => group.y + group.radius)));
    overviewScale = viewport.scale;
    paint();
  }
  function focusCluster(id) {
    const cluster = positions.clusters?.find(group => group.id === id);
    if (!cluster) return;
    selected = null; activeCluster = id;
    frameBounds(cluster.x - cluster.radius, cluster.x + cluster.radius, cluster.y - cluster.radius, cluster.y + cluster.radius);
    renderSelection(); paint();
    status.textContent = cluster.label + ' neighborhood. Select a film to explore nearby.';
  }
  function select(id) {
    selected = id;
    if (!id) { activeCluster = null; fit(); }
    else {
      const node = visible.find(item => item.id === id);
      if (node) frameNodes([node, ...neighbors(id)]);
    }
    renderSelection(); paint();
    const node = visible.find(item => item.id === id);
    status.textContent = node ? node.title + ' selected. ' + neighbors(id).length + ' connected titles in this view.' : '';
  }
  function update() {
    visible = filterNodes(data.nodes, media, genre.value, search.value, scope);
    const lostSelection = selected && !visible.some(node => node.id === selected);
    if (!visible.some(node => node.id === selected)) selected = null;
    const lostCluster = activeCluster && !visible.some(node => (node.cluster_id || 'cluster-0') === activeCluster);
    if (lostCluster) activeCluster = null;
    const ids = new Set(visible.map(node => node.id));
    hasVisibleLinks = data.links.some(link => ids.has(link.source) && ids.has(link.target));
    const watched = visible.filter(node => node.is_watched).length;
    const noun = visible.length === 1 ? 'title' : 'titles';
    get('count').textContent = visible.length + ' ' + noun + ' · ' + watched + ' watched · ' + (visible.length - watched) + ' to discover';
    get('map-size').textContent = visible.length + ' ' + noun.toUpperCase();
    workspace.hidden = view !== 'map' || !visible.length || !data.links.length;
    results.hidden = view !== 'grid' || !visible.length;
    status.textContent = loading ? 'Loading your film map…' : '';
    notice();
    if (failed) notice('Your film map is temporarily unavailable.', 'Please try again in a moment.', 'retry');
    else if (!loading && !visible.length) notice(data.nodes.length ? 'No titles match these filters.' : 'Your next discovery is on its way.',
      data.nodes.length ? 'Try another title, director, format, or genre.' : 'No recommendations are available right now. Try again shortly.',
      data.nodes.length ? 'clear' : 'retry');
    else if (!loading && view === 'map' && !hasVisibleLinks) {
      if (data.links.length) status.textContent = 'No connections with these filters. Select a title, or clear your filters to explore nearby.';
      else notice('No connections in this view.', 'You can still browse these titles in the grid.', 'use-grid');
    }
    const filterTotal = Number(media !== 'all') + Number(Boolean(genre.value)) + Number(scope !== 'all');
    filterCount.hidden = !filterTotal;
    filterCount.textContent = filterTotal ? ' (' + filterTotal + ')' : '';
    root.dataset.view = view;
    document.querySelectorAll('.discover-views button').forEach(el => el.setAttribute('aria-pressed', String(el.dataset.view === view)));
    const picks = stacked.matches ? topPicks() : [];
    const morePicks = get('more-picks');
    mobilePicks.hidden = !picks.length;
    get('picks-list').replaceChildren(...picks.slice(0, 1).map(node => neighborButton(node, true)));
    morePicks.hidden = picks.length < 2;
    if (morePicks.hidden) morePicks.open = false;
    get('extra-picks').replaceChildren(...picks.slice(1).map(node => neighborButton(node, true)));
    renderSelection();
    if (view === 'grid') renderGrid();
    if (!workspace.hidden) {
      if (lostCluster || (lostSelection && !activeCluster)) fit();
      else paint();
    }
  }
  function setView(value) { view = value; update(); if (view === 'map') resize(); }
  async function load() {
    const id = ++requestId;
    if (controller) controller.abort();
    controller = new AbortController(); loading = true; failed = false;
    root.setAttribute('aria-busy', 'true'); update();
    try {
      const response = await fetch('/api/discover/map?show_disliked=' + (showDisliked ? '1' : '0'), {signal: controller.signal});
      if (!response.ok) throw new Error('Map unavailable');
      const payload = await response.json();
      if (id !== requestId) return;
      if (!Array.isArray(payload.nodes) || !Array.isArray(payload.links)) throw new Error('Invalid map');
      data = payload;
      positions = layoutGraph(data.nodes, data.links, data.clusters || []); activeCluster = null; buildSvg();
      const value = genre.value; genre.replaceChildren(element('option', '', 'All genres')); genre.firstChild.value = '';
      const genres = [...new Set(data.nodes.flatMap(genresOf))].sort((a, b) => a.localeCompare(b));
      for (const name of genres) { const option = element('option', '', name); option.value = name; genre.append(option); }
      genre.value = genres.includes(value) ? value : '';
      disliked.hidden = !data.preview;
      const coverage = data.coverage || {};
      get('coverage').textContent = (coverage.watched_total ?
        coverage.watched_shown + ' of ' + coverage.watched_total + ' watched titles shown. ' : '') +
        'Neighborhoods group similar films; labels describe their genres. Select a film to see its connections.' +
        (coverage.metadata_only ? ' Some connections use shared genres or directors.' : '');
      failed = false;
    } catch (error) {
      if (id !== requestId || error.name === 'AbortError') return;
      failed = true; data = {nodes: [], links: [], coverage: {}}; selected = null;
      get('coverage').textContent = '';
    } finally {
      if (id === requestId) {
        loading = false; root.setAttribute('aria-busy', 'false'); update(); resize();
      }
    }
  }
  function localPoint(event) {
    const rect = svg.getBoundingClientRect();
    return {x: (event.clientX - rect.left) * viewport.width / rect.width, y: (event.clientY - rect.top) * viewport.height / rect.height};
  }
  function zoom(factor, anchor = {x: viewport.width / 2, y: viewport.height / 2}) {
    const next = Math.max(.08, Math.min(6, viewport.scale * factor)), ratio = next / viewport.scale;
    viewport.x = anchor.x - (anchor.x - viewport.x) * ratio;
    viewport.y = anchor.y - (anchor.y - viewport.y) * ratio; viewport.scale = next; paint();
  }
  svg.addEventListener('wheel', event => { event.preventDefault(); zoom(Math.exp(-Math.max(-100, Math.min(100, event.deltaY)) * .004), localPoint(event)); }, {passive: false});
  svg.addEventListener('pointerdown', event => {
    if (event.button !== 0 && event.pointerType !== 'touch') return;
    if (!pointers.size) pointerMoved = false;
    const point = localPoint(event);
    pointers.set(event.pointerId, {...point, startX: point.x, startY: point.y});
    // Capture on the original target so a click still reaches its film node.
    event.target.setPointerCapture(event.pointerId);
  });
  svg.addEventListener('pointermove', event => {
    if (!pointers.has(event.pointerId)) return;
    const before = [...pointers.values()], old = pointers.get(event.pointerId), point = localPoint(event);
    pointers.set(event.pointerId, {...point, startX: old.startX, startY: old.startY});
    const after = [...pointers.values()];
    if (Math.hypot(point.x - old.startX, point.y - old.startY) > 5) pointerMoved = true;
    if (after.length === 2) {
      pointerMoved = true;
      const distance = pts => Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y);
      const center = pts => ({x: (pts[0].x + pts[1].x) / 2, y: (pts[0].y + pts[1].y) / 2});
      const a = center(before), b = center(after);
      viewport.x += b.x - a.x; viewport.y += b.y - a.y;
      zoom(distance(after) / Math.max(1, distance(before)), b);
    } else if (after.length === 1) {
      viewport.x += point.x - old.x; viewport.y += point.y - old.y; paint();
    }
  });
  const endPointer = event => { pointers.delete(event.pointerId); };
  svg.addEventListener('pointerup', endPointer);
  svg.addEventListener('pointercancel', event => { pointerMoved = true; endPointer(event); });
  svg.addEventListener('lostpointercapture', endPointer);
  svg.addEventListener('keydown', event => {
    if (event.key === 'Escape') { select(null); return; }
    if (event.target !== svg) return;
    if (['+', '=', '-'].includes(event.key)) { event.preventDefault(); zoom(event.key === '-' ? .8 : 1.25); }
    if (['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(event.key)) {
      event.preventDefault();
      viewport.x += event.key === 'ArrowLeft' ? 40 : event.key === 'ArrowRight' ? -40 : 0;
      viewport.y += event.key === 'ArrowUp' ? 40 : event.key === 'ArrowDown' ? -40 : 0; paint();
    }
    if (event.key === 'Home') { event.preventDefault(); fit(); }
  });
  function resize() {
    if (workspace.hidden || !svg.clientWidth) return;
    viewport.width = svg.clientWidth; viewport.height = svg.clientHeight;
    svg.setAttribute('viewBox', '0 0 ' + viewport.width + ' ' + viewport.height);
    if (selected) { frameNodes([visible.find(node => node.id === selected), ...neighbors(selected)].filter(Boolean)); paint(); }
    else if (activeCluster) focusCluster(activeCluster);
    else fit();
  }
  document.querySelectorAll('.discover-formats button').forEach(control => control.addEventListener('click', () => {
    media = control.dataset.media;
    document.querySelectorAll('.discover-formats button').forEach(el => el.setAttribute('aria-pressed', String(el === control)));
    update();
  }));
  document.querySelectorAll('.discover-views button').forEach(control => control.addEventListener('click', () => setView(control.dataset.view)));
  document.querySelectorAll('.discover-scopes button').forEach(control => control.addEventListener('click', () => {
    scope = control.dataset.scope;
    document.querySelectorAll('.discover-scopes button').forEach(el => el.setAttribute('aria-pressed', String(el === control)));
    update();
  }));
  stacked.addEventListener('change', update);
  search.addEventListener('input', update); genre.addEventListener('change', update);
  get('zoom-in').addEventListener('click', () => zoom(1.25)); get('zoom-out').addEventListener('click', () => zoom(.8));
  get('fit').addEventListener('click', () => select(null)); get('retry').addEventListener('click', load);
  get('use-grid').addEventListener('click', () => setView('grid'));
  get('clear').addEventListener('click', () => {
    search.value = ''; genre.value = ''; media = 'all'; scope = 'all';
    document.querySelectorAll('.discover-formats button').forEach(el => el.setAttribute('aria-pressed', String(el.dataset.media === 'all')));
    document.querySelectorAll('.discover-scopes button').forEach(el => el.setAttribute('aria-pressed', String(el.dataset.scope === 'all')));
    update(); resize();
  });
  disliked.addEventListener('click', () => {
    showDisliked = !showDisliked; disliked.setAttribute('aria-pressed', String(showDisliked));
    disliked.textContent = showDisliked ? 'Hide not interested' : 'Show not interested'; load();
  });
  if (typeof ResizeObserver !== 'undefined') new ResizeObserver(resize).observe(svg);
  else window.addEventListener('resize', resize);
  load();
})();
