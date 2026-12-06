const {test} = require('node:test');
const assert = require('node:assert/strict');
const {filterNodes, layoutGraph} = require('../static/js/discover_feed.js');
const {discoverPage, flush} = require('./discover_fixture.cjs');

const nodes = [
  {id: 'movie:1', title: 'Solaris', director: 'Andrei Tarkovsky', genres: 'Drama, Science Fiction', is_tv: false},
  {id: 'movie:2', title: 'Arrival', director: 'Denis Villeneuve', genres: 'Science Fiction, Drama', is_tv: false},
  {id: 'tv:3', title: 'Dark', director: '', genres: 'Mystery, Drama', is_tv: true}
];
const links = [{source: 'movie:1', target: 'movie:2', weight: .8}];

test('filters combine title/director search with exact genre and media matching', () => {
  assert.deepEqual(filterNodes(nodes, 'movie', 'drama', '  TARKOVSKY '), [nodes[0]]);
  assert.deepEqual(filterNodes(nodes, 'tv', '', ''), [nodes[2]]);
  assert.deepEqual(filterNodes(nodes, 'all', 'Science Fiction', 'arrival'), [nodes[1]]);
  assert.deepEqual(filterNodes(nodes, 'tv', 'Science Fiction', ''), []);
  assert.deepEqual(filterNodes(nodes, 'all', 'Science', ''), []);
});

test('layout is deterministic, finite, and stable when payload node ordering changes', () => {
  const a = layoutGraph(nodes, links), b = layoutGraph([...nodes].reverse(), links);
  assert.deepEqual(a, b);
  for (const point of a.values()) assert.ok(Number.isFinite(point.x) && Number.isFinite(point.y));
  assert.notEqual(a.get('movie:1').x, a.get('movie:2').x);
  assert.equal(layoutGraph([], []).size, 0);
  assert.equal(layoutGraph([nodes[0]], []).size, 1);
});

test('layout safely handles missing endpoints and settles a dense 300-title graph', () => {
  const many = Array.from({length: 300}, (_, i) => ({id: 'movie:' + i}));
  const edges = many.flatMap((node, i) => [1, 2, 3, 4].map(offset => ({
    source: node.id, target: many[(i + offset) % many.length].id, weight: .25
  })));
  edges.push({source: 'missing', target: many[0].id, weight: 1});
  const result = layoutGraph(many, edges);
  assert.equal(result.size, 300);
  assert.ok([...result.values()].every(p => Number.isFinite(p.x) && Number.isFinite(p.y)));
});

function payload() {
  return {nodes: nodes.map((node, i) => ({...node, year: 2000 + i, tmdb_id: i + 1,
    is_watched: i === 0, is_watchlist: i === 1, feedback_key: i ? node.id : undefined})),
    links, preview: true, coverage: {watched_total: 1, watched_matched: 1, watched_shown: 1}};
}

function clusteredPayload() {
  const data = payload();
  data.clusters = ['Drama', 'Comedy', 'Science Fiction'].map((label, i) => ({
    id: 'cluster-' + i, label, representative: 'film:' + i * 4, count: 4
  }));
  data.nodes = Array.from({length: 12}, (_, i) => ({
    id: 'film:' + i, title: 'Film ' + i, genres: data.clusters[Math.floor(i / 4)].label,
    cluster_id: 'cluster-' + Math.floor(i / 4), poster: 'https://images.test/' + i + '.jpg',
    is_watched: i % 2 === 0, is_tv: i > 3, tmdb_id: i + 1
  }));
  data.links = data.nodes.slice(1).map(node => ({source: 'film:0', target: node.id, weight: .5}));
  return data;
}

test('cluster layout keeps neighborhoods separate, finite, and independent of payload order', () => {
  const data = clusteredPayload();
  const result = layoutGraph(data.nodes, data.links, data.clusters);
  assert.deepEqual(result, layoutGraph([...data.nodes].reverse(), data.links, data.clusters));
  assert.equal(result.clusters.length, 3);
  for (const group of result.clusters) {
    for (const member of group.members) {
      const point = result.get(member.id);
      assert.ok(Math.hypot(point.x - group.x, point.y - group.y) < group.radius);
    }
    for (const other of result.clusters) if (other.id !== group.id)
      assert.ok(Math.hypot(group.x - other.x, group.y - other.y) > group.radius + other.radius);
  }
});

test('overview groups titles, hides connections, and reveals posters when a neighborhood opens', async () => {
  const page = discoverPage(clusteredPayload()); await flush();
  assert.equal(page.get('selection').querySelector('.discover-pick'), null);
  const regions = page.get('map-clusters').children;
  assert.equal(regions.length, 3);
  assert.ok(page.get('map-links').children.every(link => link.style.display === 'none'));
  assert.ok(page.get('map-nodes').children.some(node => node.style.display === 'none'));
  const initial = page.get('map-camera').getAttribute('transform');
  await page.click(regions[0]);
  assert.notEqual(page.get('map-camera').getAttribute('transform'), initial);
  assert.match(page.get('selection').textContent, /Drama/);
  assert.equal(regions[0].getAttribute('aria-pressed'), 'true');
  const poster = page.get('map-nodes').children[0].querySelector('.discover-node-poster');
  assert.equal(poster.style.display, '');
  assert.equal(poster.getAttribute('href'), 'https://images.test/0.jpg');
  const frame = page.get('map-nodes').children[0].querySelector('.discover-node-poster-frame');
  assert.equal(frame.style.display, 'none');
  page.fire(poster, 'load');
  assert.equal(frame.style.display, '');
  page.fire(poster, 'error');
  assert.equal(poster.style.display, 'none');
  assert.equal(frame.style.display, 'none');
  await page.click(page.get('fit'));
  assert.equal(page.get('map-camera').getAttribute('transform'), initial);
  assert.match(page.get('selection').textContent, /Where to next/);
  assert.ok(page.get('map-links').children.every(link => link.style.display === 'none'));
});

test('overview shows the top three unwatched picks in rank order with reasons and watchlist status', async () => {
  const data = clusteredPayload();
  data.preview = false;
  const [watched, second, otherWatched, first, ...rest] = data.nodes;
  data.nodes = [watched, first, second, otherWatched, ...rest];
  first.reason = 'Similar to Film 0';
  first.is_watchlist = true;
  second.reason = 'Explore this title';
  const page = discoverPage(data); await flush();
  const selection = page.get('selection');
  const picks = () => selection.querySelectorAll('.discover-pick');
  const titles = () => picks().map(pick => pick.textContent.match(/^Film \d+/)?.[0]);
  assert.deepEqual(titles(), ['Film 3', 'Film 1', 'Film 5']);
  assert.match(picks()[0].textContent, /In watchlist.*Similar to Film 0/);
  assert.doesNotMatch(picks()[1].textContent, /Explore this title/);
  await page.click(picks()[0]);
  assert.equal(selection.querySelector('h2').textContent, 'Film 3');
  await page.click(page.get('fit'));
  await page.click(page.formats[2]);
  assert.deepEqual(titles(), ['Film 5', 'Film 7', 'Film 9']);
  page.get('genre').value = 'Science Fiction'; page.fire(page.get('genre'), 'change');
  assert.deepEqual(titles(), ['Film 9', 'Film 11']);
  page.get('search').value = 'Film 11'; page.fire(page.get('search'), 'input');
  assert.deepEqual(titles(), ['Film 11']);
  await page.click(page.scopes[1]);
  assert.equal(picks().length, 0);
  assert.doesNotMatch(selection.textContent, /Top picks/);
  assert.equal(page.requests.length, 1);
});

test('selection reveals at most eight connections and preserves neighborhood positions', async () => {
  const page = discoverPage(clusteredPayload()); await flush();
  const node = page.get('map-nodes').children[0], position = node.getAttribute('transform');
  await page.click(node);
  assert.equal(page.get('map-links').children.filter(link => link.style.display === '').length, 8);
  assert.equal(page.get('selection').querySelectorAll('.discover-neighbor').length, 8);
  assert.match(page.get('status').textContent, /8 connected titles/);
  const neighbor = page.get('selection').querySelector('.discover-neighbor');
  await page.click(neighbor);
  assert.equal(node.getAttribute('transform'), position);
  assert.notEqual(node.getAttribute('aria-pressed'), 'true');
});

test('filters update group counts and leave empty neighborhoods for the overview', async () => {
  const page = discoverPage(clusteredPayload()); await flush();
  const regions = page.get('map-clusters').children;
  await page.click(regions[0]);
  await page.click(page.scopes[1]);
  assert.match(regions[0].getAttribute('aria-label'), /2 titles/);
  await page.click(page.formats[2]);
  assert.equal(regions[0].style.display, 'none');
  assert.match(page.get('selection').textContent, /Where to next/);
  assert.ok(regions.slice(1).every(region => region.style.display === ''));
});

test('SVG posters reject unsafe URLs and neighborhood keyboard controls remain usable', async () => {
  const data = clusteredPayload(); data.nodes[0].poster = 'javascript:alert(1)';
  const page = discoverPage(data); await flush();
  const region = page.get('map-clusters').children[0];
  page.fire(region, 'keydown', {key: 'Enter'});
  assert.match(page.get('selection').textContent, /Drama/);
  const node = page.get('map-nodes').children[0];
  assert.equal(node.querySelector('.discover-node-poster').getAttribute('href'), undefined);
  page.fire(node, 'keydown', {key: 'Enter'});
  page.fire(page.get('map'), 'keydown', {key: 'Escape'});
  assert.match(page.get('selection').textContent, /Where to next/);
});

test('watch status combines with media, genre, and search without changing the input', () => {
  const data = payload().nodes;
  assert.deepEqual(filterNodes(data, 'all', '', '', 'all'), data);
  assert.deepEqual(filterNodes(data, 'all', '', '', 'watched'), [data[0]]);
  assert.deepEqual(filterNodes(data, 'all', '', '', 'unwatched'), [data[1], data[2]]);
  assert.deepEqual(filterNodes(data, 'movie', 'Drama', 'Villeneuve', 'unwatched'), [data[1]]);
  assert.deepEqual(filterNodes(data, 'tv', 'Mystery', 'Dark', 'watched'), []);
  assert.equal(data.length, 3);
});

test('watch status filters map nodes, links, neighbors, and the grid while preserving positions', async () => {
  const page = discoverPage(payload()); await flush();
  const [watched, unwatched] = page.get('map-nodes').children;
  const position = watched.getAttribute('transform');
  await page.click(watched);
  await page.click(page.scopes[1]);
  assert.match(page.get('count').textContent, /^1 title · 1 watched · 0 to discover/);
  assert.equal(watched.style.display, '');
  assert.equal(unwatched.style.display, 'none');
  assert.equal(watched.getAttribute('transform'), position);
  assert.equal(page.get('map-links').children[0].style.display, 'none');
  assert.match(page.get('selection').textContent, /No connections in this view/);
  assert.equal(page.scopes[1].getAttribute('aria-pressed'), 'true');
  assert.equal(page.scopes[0].getAttribute('aria-pressed'), 'false');
  await page.click(page.scopes[2]);
  assert.match(page.get('selection').textContent, /Where to next/);
  assert.equal(watched.style.display, 'none');
  assert.equal(unwatched.style.display, '');
  await page.click(page.views[1]);
  assert.equal(page.get('results').children.length, 2);
  assert.ok(page.get('results').children.every(card => card.textContent.includes('To discover')));
  await page.click(page.formats[2]);
  assert.equal(page.get('results').children.length, 1);
  await page.click(page.scopes[1]);
  assert.equal(page.get('results').hidden, true);
  assert.equal(page.get('notice-title').textContent, 'No titles match these filters.');
  await page.click(page.get('clear'));
  assert.equal(page.get('results').children.length, 3);
  assert.equal(page.scopes[0].getAttribute('aria-pressed'), 'true');
  assert.equal(page.scopes[1].getAttribute('aria-pressed'), 'false');
  assert.equal(page.scopes[2].getAttribute('aria-pressed'), 'false');
  assert.equal(page.requests.length, 1);
});

test('selection highlights neighbors, supports keyboard exploration, and preserves drawer metadata', async () => {
  const page = discoverPage(payload()); await flush();
  assert.equal(page.root.getAttribute('aria-busy'), 'false');
  assert.equal(page.get('map-nodes').children.length, 3);
  assert.equal(page.get('map-workspace').hidden, false);
  const first = page.get('map-nodes').children[0];
  await page.click(first);
  assert.ok(first.classList.contains('is-selected'));
  assert.match(page.get('selection').textContent, /Solaris/);
  assert.match(page.get('selection').textContent, /Arrival/);
  assert.ok(page.get('map-links').children[0].classList.contains('is-connected'));
  await page.click(page.get('selection').querySelector('.discover-details'));
  assert.equal(page.drawers[0].title, 'Solaris');
  assert.equal(page.drawers[0].tmdb_id, 1);
  page.fire(first, 'keydown', {key: 'ArrowRight'});
  assert.match(page.get('selection').textContent, /Arrival/);
  assert.equal(page.document.activeElement, page.get('map-nodes').children[1]);
});

test('combined filters and view switching preserve map positions and handle zero matches', async () => {
  const page = discoverPage(payload()); await flush();
  const first = page.get('map-nodes').children[0], position = first.getAttribute('transform');
  page.get('search').value = 'tarkovsky'; page.fire(page.get('search'), 'input');
  assert.match(page.get('count').textContent, /^1 title ·/);
  assert.equal(page.get('map-workspace').hidden, false);
  assert.equal(first.getAttribute('transform'), position);
  await page.click(page.views[1]);
  assert.equal(page.get('results').children.length, 1);
  assert.equal(page.get('results').hidden, false);
  page.get('genre').value = 'Mystery'; page.fire(page.get('genre'), 'change');
  assert.equal(page.get('notice-title').textContent, 'No titles match these filters.');
  await page.click(page.get('clear'));
  assert.equal(page.get('results').children.length, 3);
  await page.click(page.formats[2]);
  assert.equal(page.get('results').children.length, 1);
  await page.click(page.get('results').querySelector('.discover-card-open'));
  assert.equal(page.drawers[0].is_tv, true);
});

test('failed loads expose retry and a map without links offers the grid', async () => {
  const page = discoverPage(payload(), async () => ({ok: false})); await flush();
  assert.equal(page.get('retry').hidden, false);
  assert.equal(page.root.getAttribute('aria-busy'), 'false');
  page.setFetch(async () => ({ok: true, json: async () => ({...payload(), links: []})}));
  await page.click(page.get('retry'));
  assert.equal(page.get('use-grid').hidden, false);
  await page.click(page.get('use-grid'));
  assert.equal(page.get('results').children.length, 3);
  assert.equal(page.get('notice').hidden, true);
});

test('feedback preserves CSRF and payload, disables repeat submissions, and handles failures', async () => {
  const page = discoverPage(payload()); await flush();
  await page.click(page.get('map-nodes').children[1]);
  const group = page.get('selection').querySelector('.discover-feedback');
  let finish;
  page.setFetch(() => new Promise(resolve => { finish = resolve; }));
  await page.click(group.children[0]);
  assert.equal(group.children[0].disabled, true);
  const request = page.requests.at(-1);
  assert.equal(request.options.headers['X-CSRFToken'], 'test-csrf');
  assert.deepEqual(JSON.parse(request.options.body), {key: 'movie:2', answer: 'interested'});
  finish({ok: false}); await flush();
  assert.match(page.get('status').textContent, /Could not save feedback/);
  assert.equal(group.children[0].disabled, false);
});

test('a late load cannot overwrite newer preview results', async () => {
  const pending = [];
  const page = discoverPage(payload(), () => new Promise(resolve => pending.push(resolve)));
  await page.click(page.get('disliked-toggle'));
  pending[1]({ok: true, json: async () => ({...payload(), nodes: payload().nodes.slice(1)})});
  await flush();
  assert.match(page.get('count').textContent, /^2 titles/);
  pending[0]({ok: true, json: async () => payload()}); await flush();
  assert.match(page.get('count').textContent, /^2 titles/);
  assert.equal(page.get('disliked-toggle').getAttribute('aria-pressed'), 'true');
});

test('catalog titles render as text and rejected poster URLs never become images', async () => {
  const data = payload(); data.nodes[0].title = '<img src=x onerror=alert(1)>';
  data.nodes[0].poster = 'javascript:alert(1)';
  const page = discoverPage(data); await flush(); await page.click(page.views[1]);
  const card = page.get('results').children[0];
  assert.equal(card.querySelectorAll('img').length, 0);
  assert.ok(card.textContent.includes(data.nodes[0].title));
});

test('map zoom, drag, cancelled touch, and keyboard navigation keep selection deliberate', async () => {
  const page = discoverPage(payload()); await flush();
  const map = page.get('map'), camera = page.get('map-camera');
  const initial = camera.getAttribute('transform');
  await page.click(page.get('zoom-in'));
  assert.notEqual(camera.getAttribute('transform'), initial);
  await page.click(page.get('fit'));
  assert.equal(camera.getAttribute('transform'), initial);
  page.fire(map, 'pointerdown', {button: 0, pointerId: 1, clientX: 100, clientY: 100});
  page.fire(map, 'pointermove', {pointerId: 1, clientX: 200, clientY: 130});
  page.fire(map, 'pointerup', {pointerId: 1});
  assert.notEqual(camera.getAttribute('transform'), initial);
  await page.click(page.get('map-nodes').children[0]);
  assert.match(page.get('selection').textContent, /Where to next/);
  page.fire(map, 'pointerdown', {button: 0, pointerId: 2, clientX: 100, clientY: 100});
  page.fire(map, 'pointercancel', {pointerId: 2});
  await page.click(page.get('map-nodes').children[0]);
  assert.match(page.get('selection').textContent, /Where to next/);
  const node = page.get('map-nodes').children[0];
  page.fire(node, 'keydown', {key: 'Enter'});
  assert.match(page.get('selection').textContent, /Solaris/);
  page.fire(map, 'keydown', {key: 'Escape'});
  assert.match(page.get('selection').textContent, /Where to next/);
});

test('successful feedback stays disabled through refresh and restores its saved state', async () => {
  const page = discoverPage(payload()); await flush();
  await page.click(page.get('map-nodes').children[1]);
  let finish;
  page.setFetch(async (url, options) => options.method === 'POST' ? {ok: true} :
    new Promise(resolve => { finish = resolve; }));
  await page.click(page.get('selection').querySelector('.discover-feedback').children[0]);
  let group = page.get('selection').querySelector('.discover-feedback');
  assert.equal(group.children[0].disabled, true);
  const requestCount = page.requests.length;
  await page.click(group.children[0]);
  assert.equal(page.requests.length, requestCount);
  const saved = payload(); saved.nodes[1].feedback = 'interested';
  finish({ok: true, json: async () => saved}); await flush();
  group = page.get('selection').querySelector('.discover-feedback');
  assert.equal(group.children[0].disabled, false);
  assert.equal(group.children[0].getAttribute('aria-pressed'), 'true');
});

test('stacked Map keeps ranked picks above the map and counts active filters', async () => {
  const data = payload();
  data.preview = false;
  data.nodes[1].reason = 'Similar to Solaris';
  const page = discoverPage(data, null, {stacked: true}); await flush();
  const picks = page.get('picks-list');
  const section = page.get('mobile-picks');
  assert.equal(page.root.dataset.view, 'map');
  assert.equal(page.get('filters').open, false);
  assert.equal(section.hidden, false);
  assert.match(picks.children[0].textContent, /Arrival.*In watchlist.*Similar to Solaris/);
  assert.equal(picks.children.length, 1);
  assert.equal(page.get('more-picks').hidden, false);
  assert.ok(page.get('extra-picks').children.length <= 2);
  assert.equal(page.get('selection').querySelector('.discover-pick'), null);
  await page.click(picks.children[0]);
  assert.equal(page.document.activeElement.textContent, 'Arrival');
  await page.click(page.formats[2]);
  assert.match(picks.children[0].textContent, /Dark/);
  assert.equal(page.get('filter-count').textContent.trim(), '(1)');
  await page.click(picks.children[0]);
  assert.equal(page.drawers[0].title, 'Dark');
  await page.click(page.views[1]);
  assert.equal(section.hidden, true);
  await page.click(page.views[0]);
  assert.equal(section.hidden, false);
  await page.click(page.scopes[1]);
  assert.equal(section.hidden, true);
  assert.equal(page.get('filter-count').textContent.trim(), '(2)');
  await page.click(page.get('clear'));
  assert.equal(page.get('filter-count').hidden, true);
});

test('stacked picks open the drawer on a map without links and stay hidden in blinded preview', async () => {
  const data = {...payload(), links: [], preview: false};
  const page = discoverPage(data, null, {stacked: true}); await flush();
  assert.equal(page.get('map-workspace').hidden, true);
  await page.click(page.get('picks-list').children[0]);
  assert.equal(page.drawers[0].title, 'Arrival');
  const preview = discoverPage({...data, preview: true}, null, {stacked: true}); await flush();
  assert.equal(preview.get('mobile-picks').hidden, true);
});
