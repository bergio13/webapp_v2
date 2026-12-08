const {test} = require('node:test');
const assert = require('node:assert/strict');
const {
  filterNodes,
  buildContourField,
  queryMagneticLens,
  selectLandmarkPosters
} = require('../static/js/discover_feed.js');
const {discoverPage, flush} = require('./discover_fixture.cjs');

const nodes = [
  {
    id: 'movie:1', title: 'Solaris', year: 1972, director: 'Andrei Tarkovsky',
    genres: 'Drama, Science Fiction', is_tv: false, has_embedding: true,
    coords: {manifold: [-0.8, 0.5], pca: [-0.9, 0.2], preference: [0.8, -0.9]},
    rating_contrast: 0.92, model_score: 0.85,
    nearest_anchors: [],
    attributions: [{feature: 'all_favorite_top3', label: 'All-time top-3 similarity', group: 'semantic', value: 0.91, contribution: 0.31}]
  },
  {
    id: 'movie:2', title: 'Arrival', year: 2016, director: 'Denis Villeneuve',
    genres: 'Science Fiction, Drama', is_tv: false, has_embedding: true,
    coords: {manifold: [-0.4, 0.4], pca: [-0.5, 0.3], preference: [0.7, -0.8]},
    rating_contrast: 0.86, model_score: 0.78,
    nearest_anchors: [{id: 'movie:1', title: 'Solaris', similarity: 0.94}],
    attributions: [
      {feature: 'positive_kernel', label: 'Positive RBF taste kernel', group: 'semantic', value: 0.88, contribution: 0.29},
      {feature: 'negative_kernel', label: 'Negative repulsion kernel', group: 'dislike', value: 0.12, contribution: -0.05}
    ]
  },
  {
    id: 'tv:3', title: 'Dark', year: 2017, director: '',
    genres: 'Mystery, Drama', is_tv: true, has_embedding: true,
    coords: {manifold: [0.7, -0.4], pca: [0.8, -0.5], preference: [0.2, -0.4]},
    rating_contrast: 0.55, model_score: 0.52,
    nearest_anchors: [{id: 'movie:1', title: 'Solaris', similarity: 0.71}],
    attributions: [{feature: 'positive_genre_lift', label: 'Positive genre lift', group: 'genre', value: 0.5, contribution: 0.12}]
  }
];
const links = [
  {source: 'movie:1', target: 'movie:2', weight: 0.85, kind: 'embedding', reason: 'Semantic match · Drama, Science Fiction'}
];

function payload() {
  return {
    nodes: nodes.map((node, i) => ({
      ...node,
      tmdb_id: i + 1,
      poster: 'https://images.test/' + (i + 1) + '.jpg',
      is_watched: i === 0,
      rating: i === 0 ? 5 : undefined,
      is_watchlist: i === 1,
      feedback_key: i ? node.id : undefined
    })),
    links,
    clusters: [{id: 'cluster-0', label: 'Science Fiction / Drama', representative: 'movie:1', count: 3}],
    projection: {
      pca_variance: [48.2, 24.5],
      pca_poles: {x_neg: {id: 'movie:1', title: 'Solaris'}, x_pos: {id: 'tv:3', title: 'Dark'}},
      semaxis_presets: [{id: 'principal', label: 'Principal', x_neg: 'movie:1', x_pos: 'tv:3', y_neg: 'movie:2', y_pos: 'movie:1'}],
      model: {version: 'weight-space-v2', schema: 'rich-history-v1', feature_count: 20}
    },
    preview: true,
    coverage: {watched_total: 1, watched_matched: 1, watched_shown: 1}
  };
}

test('filters combine title/director search with exact genre and media matching', () => {
  assert.deepEqual(filterNodes(nodes, 'movie', 'drama', '  TARKOVSKY '), [nodes[0]]);
  assert.deepEqual(filterNodes(nodes, 'tv', '', ''), [nodes[2]]);
  assert.deepEqual(filterNodes(nodes, 'all', 'Science Fiction', 'arrival'), [nodes[1]]);
  assert.deepEqual(filterNodes(nodes, 'tv', 'Science Fiction', ''), []);
  assert.deepEqual(filterNodes(nodes, 'all', 'Science', ''), []);
});

test('contour field extracts smooth positive taste isolines around high-rated landmarks', () => {
  const field = buildContourField([
    {x: -0.5, y: 0.2, is_watched: true, rating: 5, rating_contrast: 0.95},
    {x: -0.4, y: 0.25, is_watched: false, rating_contrast: 0.88},
    {x: 0.6, y: -0.5, is_watched: true, rating: 1, rating_contrast: 0.1}
  ], 24);
  assert.ok(field.levels.some(l => l.kind === 'pos' && l.segments.length >= 4));
  assert.ok(field.levels.some(l => l.kind === 'neg' && l.segments.length >= 4));
});

test('magnetic lens returns nearest films inside circular radius sorted by distance', () => {
  const pts = [
    {node: nodes[0], x: -0.8, y: 0.5},
    {node: nodes[1], x: -0.4, y: 0.4},
    {node: nodes[2], x: 0.7, y: -0.4}
  ];
  const inside = queryMagneticLens(pts, -0.5, 0.42, 0.45, 5);
  assert.deepEqual(inside.map(n => n.id), ['movie:2', 'movie:1']);
});

test('landmark poster selector prevents overlaps and prioritizes selected films', () => {
  const screenPoints = payload().nodes.map((node, i) => ({node, sx: 200 + i * 5, sy: 200}));
  const chosen = selectLandmarkPosters(screenPoints, {
    width: 800, height: 500, zoom: 1, selectedId: 'movie:2',
    connectedSet: new Set(), geodesicSet: new Set(), topPickSet: new Set(),
    posterW: 30, posterH: 45
  });
  assert.equal(chosen[0].node.id, 'movie:2');
});

test('magnetic lens streams nearby posters into side inspector until a film is locked', async () => {
  const page = discoverPage(payload()); await flush();
  await page.lensOnMap([payload().nodes[1], payload().nodes[0]]);
  assert.equal(page.get('panel-mode').textContent, 'MAGNETIC LENS · 2 IN REGION');
  assert.match(page.get('selection').textContent, /Arrival/);
  assert.match(page.get('selection').textContent, /Solaris/);

  // Locking a film pauses hover lens streaming and opens the inspector + circuit panel
  await page.selectOnMap('movie:2');
  assert.equal(page.get('panel-mode').textContent, 'LOCKED FILM');
  assert.match(page.get('selection').textContent, /Inspect Circuit · Attribution/);
  assert.match(page.get('selection').textContent, /Positive RBF taste kernel/);
});

test('projection switcher transitions across Manifold, PCA, Preference, and custom SemAxis', async () => {
  const base = payload();
  const page = discoverPage(base, async (url, options) => {
    if (url.startsWith('/api/discover/semaxis')) {
      assert.equal(options.headers['X-CSRFToken'], 'test-csrf');
      return {
        ok: true,
        json: async () => ({
          coords: {'movie:1': [-1, 0], 'movie:2': [0, 0.5], 'tv:3': [1, -0.5]},
          axis_cosine: 0.12,
          poles: {x_neg: {title: 'Solaris'}, x_pos: {title: 'Dark'}, y_neg: {title: 'Arrival'}, y_pos: {title: 'Solaris'}}
        })
      };
    }
    return {ok: true, json: async () => base};
  });
  await flush();

  await page.click(page.projections[1]); // PCA
  assert.equal(page.root.dataset.projection, 'pca');
  assert.equal(page.obsLog.projections.at(-1).mode, 'pca');

  await page.click(page.projections[2]); // SemAxis
  assert.equal(page.get('semaxis-bar').hidden, false);
  assert.equal(page.obsLog.projections.at(-1).mode, 'semaxis');
  assert.match(page.get('semaxis-ortho').textContent, /0\.12/);

  await page.click(page.projections[3]); // Preference
  assert.equal(page.get('semaxis-bar').hidden, true);
  assert.equal(page.obsLog.projections.at(-1).mode, 'preference');
});

test('SLERP geodesic bridge fetches waypoints and renders the film-strip tray', async () => {
  const base = payload();
  const page = discoverPage(base, async url => {
    if (url.startsWith('/api/discover/geodesic')) {
      return {
        ok: true,
        json: async () => ({
          source: 'movie:1',
          target: 'tv:3',
          cosine_similarity: 0.42,
          angular_distance_deg: 65.2,
          waypoints: [
            {...base.nodes[0], t: 0, similarity_to_arc: 1},
            {...base.nodes[1], t: 0.5, similarity_to_arc: 0.91},
            {...base.nodes[2], t: 1, similarity_to_arc: 1}
          ]
        })
      };
    }
    return {ok: true, json: async () => base};
  });
  await flush();
  await page.bridgeOnMap('movie:1', 'tv:3');
  assert.equal(page.get('geodesic-tray').hidden, false);
  assert.equal(page.get('geodesic-strip').children.length, 3);
  assert.match(page.get('geodesic-title').textContent, /65\.2°/);
  await page.click(page.get('geodesic-close'));
  assert.equal(page.get('geodesic-tray').hidden, true);
});

test('counterfactual ablation sends CSRF POST and renders live score and rank deltas', async () => {
  const base = payload();
  const page = discoverPage(base, async (url, options) => {
    if (url === '/api/discover/counterfactual') {
      const body = JSON.parse(options.body);
      assert.equal(body.focus_id, 'movie:2');
      assert.deepEqual(body.muted_anchors, ['movie:1']);
      return {
        ok: true,
        json: async () => ({
          focus: {
            id: 'movie:2',
            baseline_score: 0.78,
            ablated_score: 0.41,
            delta_score: -0.37,
            baseline_rank: 1,
            ablated_rank: 6,
            delta_rank: -5,
            attributions: [{feature: 'quality', label: 'Bayesian catalog quality', group: 'metadata', value: 0.8, contribution: 0.1}]
          },
          top_movers: []
        })
      };
    }
    return {ok: true, json: async () => base};
  });
  await flush();
  await page.selectOnMap('movie:2');
  const toggle = page.get('selection').querySelector('.discover-ablation-toggle');
  await page.click(toggle);
  assert.match(page.get('selection').textContent, /0\.780 → 0\.410/);
  assert.match(page.get('selection').textContent, /Rank #1 → #6/);
});

test('recommendations tab shows only unwatched picks, supports lens modes, XSS safety, and jumps into Observatory', async () => {
  const data = payload();
  data.preview = false;
  data.nodes[1].title = '<img src=x onerror=alert(1)>';
  data.nodes[1].poster = 'javascript:alert(1)';
  data.nodes[1].reason = 'Similar to Solaris';
  const page = discoverPage(data, null, {stacked: true}); await flush();
  assert.equal(page.get('mobile-picks').hidden, false);
  assert.match(page.get('picks-list').children[0].textContent, /Similar to Solaris/);

  // Switch to Recommendations tab: strictly unwatched (2 of 3 titles), hides watch-status scope toggle
  await page.click(page.views[1]);
  assert.equal(page.get('scopes').hidden, true);
  assert.equal(page.get('results').children.length, 2);
  assert.equal(page.get('results').children[0].querySelectorAll('img').length, 0);
  assert.match(page.get('results').children[0].textContent, /#1.*Similar to Solaris/);

  // Watchlist recommendation filter
  await page.click(page.recModes[3]);
  assert.equal(page.get('results').children.length, 1);

  // Clicking "In Observatory" switches back to Observatory tab and locks that film
  const locateBtn = page.get('results').children[0].querySelector('.discover-card-footer').children[1];
  await page.click(locateBtn);
  assert.equal(page.root.dataset.view, 'map');
  assert.equal(page.get('scopes').hidden, false);
  assert.equal(page.obsLog.flyNodes.at(-1).id, 'movie:2');
});

test('inline Seen it quick-rate logs rating with CSRF and reloads latent space', async () => {
  const base = payload();
  let mapCalls = 0;
  let ratedBody = null;
  const page = discoverPage(base, async (url, options) => {
    if (url === '/api/discover/quick_rate') {
      assert.equal(options.headers['X-CSRFToken'], 'test-csrf');
      ratedBody = JSON.parse(options.body);
      return {ok: true, json: async () => ({success: true, action: 'created', id: ratedBody.id, title: ratedBody.title, rating: ratedBody.rating})};
    }
    if (url.startsWith('/api/discover/map')) {
      mapCalls += 1;
      const next = payload();
      if (ratedBody) {
        const hit = next.nodes.find(n => n.id === ratedBody.id);
        if (hit) { hit.is_watched = true; hit.rating = ratedBody.rating; }
      }
      return {ok: true, json: async () => next};
    }
    return {ok: true, json: async () => base};
  });
  await flush();
  await page.click(page.views[1]); // Recommendations tab
  assert.equal(page.get('results').children.length, 2);

  // Open Seen it? on first card and verify 5 SVG sentiment icons (zero stars)
  const seenBtn = page.get('results').children[0].querySelector('.discover-seen-btn');
  await page.click(seenBtn);
  const rateBtns = page.get('results').children[0].querySelectorAll('.discover-rate-btn');
  assert.equal(rateBtns.length, 5);
  assert.equal(rateBtns[0].querySelectorAll('svg').length, 1);
  assert.doesNotMatch(page.get('results').children[0].textContent, /★/);
  await page.click(rateBtns[0]);
  await flush();

  assert.equal(ratedBody.id, 'movie:2');
  assert.equal(ratedBody.rating, 1);
  assert.equal(mapCalls, 2);
  // Newly logged film is immediately removed from unwatched Recommendations
  assert.equal(page.get('results').children.length, 1);
});

test('closest vs serendipity produce distinct orderings and In Watchlist shows off-catalog watchlist movies', async () => {
  const base = payload();
  base.nodes[1].familiarity_score = 0.92;
  base.nodes[1].serendipity_score = 0.18;
  base.nodes[2].familiarity_score = 0.24;
  base.nodes[2].serendipity_score = 0.87;
  base.watchlist_nodes = [
    {
      id: 'movie:offcat:2025',
      title: 'Off-Catalog Watchlist Gem',
      year: 2025,
      director: 'New Auteur',
      genres: 'Drama',
      poster: '',
      is_tv: false,
      is_watched: false,
      is_watchlist: true,
      in_map: false,
      model_score: 0.0,
      reason: 'From your watchlist'
    }
  ];
  const page = discoverPage(base);
  await flush();
  await page.click(page.views[1]); // Recommendations tab

  // Closest to Favorites puts movie:2 (familiarity 0.92) first
  await page.click(page.recModes[1]);
  assert.match(page.get('results').children[0].textContent, /Arrival/);

  // Serendipity puts tv:3 (serendipity 0.87) first
  await page.click(page.recModes[2]);
  assert.match(page.get('results').children[0].textContent, /Dark/);

  // In Watchlist includes off-catalog watchlist item (and hides Locate button for off-map item)
  await page.click(page.recModes[3]);
  assert.equal(page.get('results').children.length, 2);
  assert.match(page.get('results').children[0].textContent, /Off-Catalog Watchlist Gem/);
});
