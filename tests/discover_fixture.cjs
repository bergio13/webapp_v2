const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const Observatory = require('../static/js/discover_observatory.js');
const flush = () => new Promise(setImmediate);

function discoverPage(payload, respond, {stacked = false} = {}) {
  const requests = [], drawers = [], ids = {};
  let fetchResponse = respond;
  const document = {};

  class Element {
    constructor(tag = 'div', text = '') {
      this.tagName = tag;
      this.children = [];
      this.attrs = {};
      this.style = {};
      this.dataset = {};
      this.listeners = {};
      this.hidden = false;
      this.open = false;
      this.value = '';
      this._text = String(text);
      this.disabled = false;
      this.classList = {
        toggle: (name, on) => {
          const names = new Set(this.className.split(' ').filter(Boolean));
          if (on) names.add(name); else names.delete(name);
          this.className = [...names].join(' ');
        },
        contains: name => this.className.split(' ').includes(name)
      };
    }
    set className(value) { this.attrs.class = value; }
    get className() { return this.attrs.class || ''; }
    get firstChild() { return this.children[0]; }
    get clientWidth() { return 900; }
    get clientHeight() { return 600; }
    set textContent(value) { this._text = String(value); this.children = []; }
    get textContent() { return this._text + this.children.map(child => child.textContent).join(''); }
    setAttribute(name, value) {
      this.attrs[name] = String(value);
      if (name.startsWith('data-')) this.dataset[name.slice(5)] = String(value);
    }
    getAttribute(name) { return this.attrs[name]; }
    append(...children) { children.forEach(child => { child.parentElement = this; this.children.push(child); }); }
    replaceChildren(...children) { this.children = []; this._text = ''; this.append(...children); }
    remove() { if (this.parentElement) this.parentElement.children = this.parentElement.children.filter(child => child !== this); }
    addEventListener(name, fn) { (this.listeners[name] ||= []).push(fn); }
    querySelectorAll(selector) {
      return this.children.flatMap(child => [
        ...(selector.startsWith('.') ? child.className.split(' ').includes(selector.slice(1)) : child.tagName === selector) ? [child] : [],
        ...child.querySelectorAll(selector)
      ]);
    }
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
    focus() { document.activeElement = this; }
    getBoundingClientRect() { return {left: 0, top: 0, width: 900, height: 600}; }
    setPointerCapture() {}
  }

  const root = new Element('main');
  ids.discover = root;
  for (const name of [
    'map', 'stage-wrap', 'region-bar', 'recommendations-view', 'rec-tab-count', 'scopes',
    'results', 'status', 'map-workspace',
    'selection', 'search', 'genre', 'filters', 'filter-count', 'mobile-picks', 'picks-list',
    'more-picks', 'extra-picks', 'disliked-toggle', 'notice', 'notice-title', 'notice-copy',
    'retry', 'clear', 'use-grid', 'count', 'map-size', 'coverage', 'zoom-in', 'zoom-out',
    'fit', 'panel-mode', 'model-badge', 'semaxis-bar', 'semaxis-xneg', 'semaxis-xpos',
    'semaxis-yneg', 'semaxis-ypos', 'semaxis-apply', 'semaxis-ortho',
    'geodesic-tray', 'geodesic-title', 'geodesic-strip', 'geodesic-close',
    'lens-toggle', 'contours-toggle'
  ]) {
    const el = new Element();
    ids['discover-' + name] = el;
    root.append(el);
  }

  const formats = ['all', 'movie', 'tv'].map(media => {
    const el = new Element('button'); el.dataset.media = media; return el;
  });
  const views = ['map', 'grid'].map(view => {
    const el = new Element('button'); el.dataset.view = view; return el;
  });
  const projections = ['manifold', 'pca', 'semaxis', 'preference'].map(mode => {
    const el = new Element('button'); el.dataset.projection = mode; return el;
  });
  const scopes = ['all', 'watched', 'unwatched'].map(scope => {
    const el = new Element('button'); el.dataset.scope = scope; return el;
  });
  const recModes = ['ranked', 'closest', 'serendipity', 'watchlist'].map(mode => {
    const el = new Element('button'); el.dataset.recMode = mode; return el;
  });

  document.getElementById = id => ids[id];
  document.createElement = tag => new Element(tag);
  document.createElementNS = (_ns, tag) => new Element(tag);
  document.createTextNode = text => new Element('#text', text);
  document.querySelectorAll = selector => {
    if (selector.includes('formats')) return formats;
    if (selector.includes('scopes')) return scopes;
    if (selector.includes('projections')) return projections;
    if (selector.includes('rec-modes')) return recModes;
    return views;
  };
  document.querySelector = () => ({content: 'test-csrf'});

  const obsLog = {
    data: [],
    states: [],
    projections: [],
    flyNodes: [],
    flyClusters: [],
    overviews: 0,
    zooms: [],
    callbacks: null
  };

  const window = {
    openMovieDrawer: value => drawers.push(value),
    addEventListener() {},
    matchMedia: () => ({matches: stacked, addEventListener() {}}),
    KinetoObservatory: {
      ...Observatory,
      create(_canvas, callbacks) {
        obsLog.callbacks = callbacks;
        return {
          supported: true,
          setData(d) { obsLog.data.push(d); },
          setState(s) { obsLog.states.push(s); },
          setProjection(mode, coords, meta) { obsLog.projections.push({mode, coords, meta}); },
          flyToNode(id, neighborIds) { obsLog.flyNodes.push({id, neighborIds}); },
          flyToCluster(id) { obsLog.flyClusters.push(id); },
          fitOverview() { obsLog.overviews += 1; },
          zoom(factor) { obsLog.zooms.push(factor); },
          resize() {}
        };
      }
    }
  };

  const context = {
    document,
    window,
    URL,
    AbortController,
    location: {origin: 'https://kineto.test', protocol: 'https:'},
    fetch: async (url, options) => {
      requests.push({url, options});
      return fetchResponse ? fetchResponse(url, options) : {ok: true, json: async () => payload};
    }
  };

  vm.runInNewContext(fs.readFileSync(path.resolve(__dirname, '../static/js/discover_feed.js'), 'utf8'), context);

  function fire(target, name, props = {}) {
    const event = {target, preventDefault() {}, stopPropagation() {}, ...props};
    for (const fn of target.listeners[name] || []) fn(event);
  }

  return {
    get: name => ids['discover-' + name],
    root,
    formats,
    scopes,
    recModes,
    views,
    projections,
    requests,
    drawers,
    document,
    obsLog,
    selectOnMap: async id => { obsLog.callbacks?.onSelect(id); await flush(); },
    lensOnMap: async nodes => { obsLog.callbacks?.onLens(nodes); await flush(); },
    bridgeOnMap: async (a, b) => { await obsLog.callbacks?.onBridge(a, b); await flush(); },
    fire,
    click: async el => { fire(el, 'click'); await flush(); },
    setFetch: fn => { fetchResponse = fn; }
  };
}

module.exports = {discoverPage, flush};
