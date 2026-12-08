(function () {
  const section = document.querySelector('.home-releases');
  if (!section || section.dataset.authenticated !== 'true') return;

  const grid = document.getElementById('release-grid');
  const panel = document.getElementById('release-panel');
  const expand = document.getElementById('release-expand');
  const status = section.querySelector('.release-status');
  const tabs = Array.from(section.querySelectorAll('[role="tab"]'));
  const feeds = {
    cinemas: { url: '/api/now-playing', movies: null, pending: null },
    upcoming: { url: '/api/upcoming', movies: null, pending: null }
  };
  let active = 'cinemas';
  let expanded = false;

  function message(text, retry = false) {
    grid.replaceChildren();
    const note = document.createElement('p');
    note.className = 'release-message';
    note.textContent = text;
    grid.append(note);
    if (retry) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'release-retry';
      button.textContent = 'Try again';
      button.addEventListener('click', () => selectFeed(active));
      grid.append(button);
    }
  }

  function render(movies) {
    grid.replaceChildren();
    grid.scrollLeft = 0;
    status.textContent = movies.length ? `${movies.length} films to discover` : '';
    expand.hidden = movies.length <= 4;
    expand.setAttribute('aria-expanded', String(expanded));
    expand.textContent = expanded ? 'Show less ↑' : 'See all →';
    if (!movies.length) {
      message('No releases to show right now. Check back soon.');
      return;
    }
    movies.slice(0, expanded ? movies.length : 4).forEach(movie => {
      const card = document.createElement('a');
      card.className = 'release-card';
      card.href = '#';
      card.dataset.movieDrawer = 'true';
      card.dataset.title = movie.title || 'Untitled';
      card.dataset.year = movie.year || '';
      card.dataset.tmdbId = movie.id || '';
      card.dataset.poster = movie.poster || '';
      card.setAttribute('aria-label', `Details for ${movie.title || 'Untitled'}`);

      const cover = document.createElement('div');
      cover.className = 'release-cover';
      const fallback = document.createElement('span');
      fallback.className = 'release-no-poster';
      fallback.textContent = 'Poster unavailable';
      cover.append(fallback);
      if (movie.poster) {
        const image = document.createElement('img');
        image.alt = '';
        image.loading = 'lazy';
        image.width = 185;
        image.height = 278;
        image.addEventListener('error', () => image.remove(), { once: true });
        image.src = movie.poster;
        cover.append(image);
      }
      const title = document.createElement('span');
      title.className = 'release-title';
      title.textContent = movie.title || 'Untitled';
      const year = document.createElement('span');
      year.className = 'release-year';
      year.textContent = movie.year || 'Year unavailable';
      card.append(cover, title, year);
      grid.append(card);
    });
  }

  async function selectFeed(name) {
    active = name;
    expanded = false;
    tabs.forEach(tab => {
      const selected = tab.dataset.feed === name;
      tab.setAttribute('aria-selected', String(selected));
      tab.tabIndex = selected ? 0 : -1;
    });
    panel.setAttribute('aria-labelledby', `release-tab-${name}`);
    const feed = feeds[name];
    if (feed.movies !== null) {
      grid.setAttribute('aria-busy', 'false');
      render(feed.movies);
      return;
    }
    expand.hidden = true;
    status.textContent = 'Loading releases…';
    grid.setAttribute('aria-busy', 'true');
    grid.replaceChildren();
    for (let i = 0; i < 4; i++) {
      const skeleton = document.createElement('div');
      skeleton.className = 'release-skeleton';
      skeleton.setAttribute('aria-hidden', 'true');
      grid.append(skeleton);
    }
    try {
      if (!feed.pending) {
        feed.pending = (async () => {
          const response = await fetch(feed.url, { credentials: 'same-origin' });
          if (!response.ok) throw new Error('Release request failed');
          const data = await response.json();
          if (!Array.isArray(data.movies)) throw new Error('Invalid release response');
          feed.movies = data.movies.filter(movie => movie && typeof movie === 'object');
        })().finally(() => { feed.pending = null; });
      }
      await feed.pending;
      if (active === name) render(feed.movies);
    } catch (_) {
      if (active === name) {
        status.textContent = '';
        message('Cinema releases could not be loaded.', true);
      }
    } finally {
      if (active === name) grid.setAttribute('aria-busy', 'false');
    }
  }

  tabs.forEach((tab, index) => {
    tab.addEventListener('click', () => selectFeed(tab.dataset.feed));
    tab.addEventListener('keydown', event => {
      let next;
      if (event.key === 'ArrowRight') next = (index + 1) % tabs.length;
      else if (event.key === 'ArrowLeft') next = (index + tabs.length - 1) % tabs.length;
      else if (event.key === 'Home') next = 0;
      else if (event.key === 'End') next = tabs.length - 1;
      else return;
      event.preventDefault();
      tabs[next].focus();
      selectFeed(tabs[next].dataset.feed);
    });
  });
  expand.addEventListener('click', () => {
    expanded = !expanded;
    render(feeds[active].movies);
  });
  selectFeed(active);
})();
