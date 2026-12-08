(function () {
  'use strict';
  const root = document.documentElement;
  const defaultTheme = valid(root.dataset.theme);
  const system = window.matchMedia('(prefers-color-scheme: dark)');
  const key = 'kineto_theme';
  let preference = null;
  let toggle;

  function valid(value) { return value === 'light' || value === 'dark' ? value : null; }
  try { preference = valid(localStorage.getItem(key)); } catch (_) { /* Storage is optional. */ }

  function apply() {
    const theme = preference || defaultTheme || (system.matches ? 'dark' : 'light');
    root.dataset.theme = theme;
    if (toggle) {
      const meta = document.querySelector('meta[name="theme-color"]');
      if (meta) meta.setAttribute('content', theme === 'dark' ? '#131c27' : '#f6e9fb');
      const action = theme === 'dark' ? 'light' : 'dark';
      toggle.setAttribute('aria-pressed', String(theme === 'dark'));
      toggle.setAttribute('aria-label', 'Switch to ' + action + ' mode');
      toggle.title = 'Switch to ' + action + ' mode';
    }
  }

  // Runs in the head so saved preferences apply before the stylesheet paints.
  apply();
  function init() {
    toggle = document.getElementById('theme-toggle');
    if (!toggle) return;
    apply();
    toggle.hidden = false;
    toggle.addEventListener('click', () => {
      preference = root.dataset.theme === 'dark' ? 'light' : 'dark';
      try { localStorage.setItem(key, preference); } catch (_) { /* Keep the choice for this page. */ }
      apply();
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
  const followSystem = () => { if (!preference) apply(); };
  if (system.addEventListener) system.addEventListener('change', followSystem);
  else system.addListener(followSystem);
  window.addEventListener('storage', event => {
    if (event.key === key || event.key === null) { preference = valid(event.newValue); apply(); }
  });
})();
