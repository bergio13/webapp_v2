const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const flush = () => new Promise(setImmediate);

function discoverPage(payload, respond, {stacked = false} = {}) {
  const requests = [], drawers = [], ids = {};
  let fetchResponse = respond;
  const document = {};
  class Element {
    constructor(tag = 'div') {
      this.tagName = tag; this.children = []; this.attrs = {}; this.style = {}; this.dataset = {};
      this.listeners = {}; this.hidden = false; this.value = ''; this._text = ''; this.disabled = false;
      this.classList = {toggle: (name, on) => {
        const names = new Set(this.className.split(' ').filter(Boolean));
        if (on) names.add(name); else names.delete(name); this.className = [...names].join(' ');
      }, contains: name => this.className.split(' ').includes(name)};
    }
    set className(value) { this.attrs.class = value; }
    get className() { return this.attrs.class || ''; }
    get firstChild() { return this.children[0]; }
    get clientWidth() { return 800; }
    get clientHeight() { return 500; }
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
    getBoundingClientRect() { return {left: 0, top: 0, width: 800, height: 500}; }
    setPointerCapture() {}
  }
  const root = new Element('main'); ids.discover = root;
  for (const name of ['map', 'map-camera', 'map-nodes', 'map-links', 'map-clusters', 'results', 'status', 'map-workspace',
    'selection', 'search', 'genre', 'filters', 'filter-count', 'mobile-picks', 'picks-list', 'more-picks', 'extra-picks', 'disliked-toggle', 'notice', 'notice-title', 'notice-copy',
    'retry', 'clear', 'use-grid', 'count', 'map-size', 'coverage', 'zoom-in', 'zoom-out', 'fit']) {
    const el = new Element(); ids['discover-' + name] = el; root.append(el);
  }
  const formats = ['all', 'movie', 'tv'].map(media => { const el = new Element('button'); el.dataset.media = media; return el; });
  const views = ['map', 'grid'].map(view => { const el = new Element('button'); el.dataset.view = view; return el; });
  const scopes = ['all', 'watched', 'unwatched'].map(scope => { const el = new Element('button'); el.dataset.scope = scope; return el; });
  document.getElementById = id => ids[id];
  document.createElement = tag => new Element(tag);
  document.createElementNS = (_, tag) => new Element(tag);
  document.querySelectorAll = selector => selector.includes('formats') ? formats : selector.includes('scopes') ? scopes : views;
  document.querySelector = () => ({content: 'test-csrf'});
  const window = {openMovieDrawer: value => drawers.push(value), addEventListener() {},
    matchMedia: () => ({matches: stacked, addEventListener() {}})};
  const context = {document, window, URL, AbortController, location: {origin: 'https://kineto.test', protocol: 'https:'},
    fetch: async (url, options) => {
      requests.push({url, options});
      return fetchResponse ? fetchResponse(url, options) : {ok: true, json: async () => payload};
    }};
  vm.runInNewContext(fs.readFileSync(path.resolve(__dirname, '../static/js/discover_feed.js'), 'utf8'), context);
  function fire(target, name, props = {}) {
    const event = {target, preventDefault() {}, stopPropagation() {}, ...props};
    for (const fn of target.listeners[name] || []) fn(event);
  }
  return {get: name => ids['discover-' + name], root, formats, scopes, views, requests, drawers, document,
    fire, click: async el => { fire(el, 'click'); await flush(); },
    setFetch: fn => { fetchResponse = fn; }};
}
module.exports = {discoverPage, flush};
