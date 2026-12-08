function renderSeasonStackDetails(card, movies) {
  const directors = new Set();
  const years = [];
  let lastWatched = "";

  for (const movie of movies) {
    const director = String(movie.director ?? "").trim().toUpperCase();
    if (director && director !== "UNKNOWN") directors.add(director);
    if (/^\d{4}$/.test(movie.p_year)) years.push(Number(movie.p_year));
    if (movie.v_date > lastWatched) lastWatched = movie.v_date;
  }

  const metadata = card.querySelector(".card-meta");
  function setYears(airYears) {
    const details = directors.size === 1 ? [...directors] : [];
    if (airYears.length) {
      const firstYear = Math.min(...airYears);
      const lastYear = Math.max(...airYears);
      details.push(firstYear === lastYear ? String(firstYear) : `${firstYear}\u2013${lastYear}`);
    }
    metadata.textContent = details.join(" \u2022 ");
    metadata.hidden = !details.length;
  }

  const yearHint = years.length ? Math.min(...years) : null;
  // A repeated saved year can be the series premiere year on every entry.
  setYears(years.some(year => year !== yearHint) ? years : []);

  const footer = card.querySelector(".card-footer");
  if (lastWatched) {
    const label = document.createElement("span");
    label.className = "library-last-watched-label";
    label.textContent = "Last watched";
    const date = document.createElement("time");
    date.dateTime = lastWatched;
    date.textContent = formatLibraryWatchDate(lastWatched);
    footer.querySelector(".card-date").replaceChildren(label, date);
    footer.querySelector("[data-entry-actions]")?.remove();
  } else {
    footer.remove();
  }
  return {yearHint, setYears};
}

function setupLibrarySeasonStacks(grid, initialStacks) {
  const dialog = document.getElementById("library-seasons-dialog");
  const dialogTitle = document.getElementById("library-seasons-title");
  const entries = document.getElementById("library-season-entries");
  const entryMenu = document.getElementById("library-entry-menu");
  const entryMenuHome = entryMenu?.parentNode;
  const entryMenuNext = entryMenu?.nextSibling;
  const stackByEntry = new Map();
  const shownStacks = new Set();
  const seasonYearRequests = new Map();
  const updateYearsByCard = new WeakMap();
  const yearObserver = new IntersectionObserver((observations) => {
    for (const {target, isIntersecting} of observations) {
      if (!isIntersecting || !target.isConnected) continue;
      yearObserver.unobserve(target);
      updateYearsByCard.get(target)();
    }
  }, {rootMargin: "160px 0px"});

  function fetchSeasonYears(stack, yearHint) {
    const params = stack.series_id
      ? new URLSearchParams({series_id: stack.series_id})
      : new URLSearchParams({title: stack.title, year: yearHint ?? ""});
    const url = new URL(grid.dataset.seasonYearsUrl, window.location.href);
    url.search = params;
    const key = url.href;
    if (!seasonYearRequests.has(key)) {
      const request = fetch(url).then(response => {
        if (!response.ok) throw new Error("Could not load season years");
        return response.json();
      }).catch(() => {
        seasonYearRequests.delete(key);
        return {seasons: []};
      });
      seasonYearRequests.set(key, request);
    }
    return seasonYearRequests.get(key);
  }

  function reset(stacks) {
    yearObserver.disconnect();
    if (dialog.open) dialog.close();
    stackByEntry.clear();
    shownStacks.clear();
    for (const stack of stacks) {
      for (const movie of stack.movies) stackByEntry.set(String(movie.id), stack);
    }
  }

  function groupCards(container) {
    for (const card of container.querySelectorAll(".library-card[data-entry-id]")) {
      const stack = stackByEntry.get(card.dataset.entryId);
      if (!stack) continue;
      if (shownStacks.has(stack)) {
        card.remove();
        continue;
      }
      shownStacks.add(stack);
      card.classList.add("library-season-stack");
      card.querySelector(".library-poster-rating").remove();
      const {yearHint, setYears} = renderSeasonStackDetails(card, stack.movies);
      updateYearsByCard.set(card, async () => {
        const {seasons} = await fetchSeasonYears(stack, yearHint);
        if (!card.isConnected) return;
        const years = stack.seasons.map(key => seasons.find(
          season => season.number === key || season.name === key
        )?.year);
        if (years.length && years.every(Number.isInteger)) setYears(years);
      });
      yearObserver.observe(card);
      card.querySelector(".card-poster").alt = stack.title;
      const titleLink = card.querySelector(".card-title");
      const seriesUrl = new URL(titleLink.href);
      seriesUrl.searchParams.set("title", stack.title);
      titleLink.href = seriesUrl;
      titleLink.title = stack.title;
      titleLink.textContent = stack.title.toUpperCase();

      const tab = document.createElement("button");
      tab.type = "button";
      tab.className = "library-season-tab";
      tab.textContent = `${stack.count} SEASONS`;
      tab.setAttribute("aria-label", `${stack.count} seasons of ${stack.title}`);
      tab.setAttribute("aria-haspopup", "dialog");
      tab.setAttribute("aria-controls", dialog.id);
      card.querySelector(".card-poster-wrapper").append(tab);
    }
  }

  grid.addEventListener("click", (event) => {
    const tab = event.target.closest(".library-season-tab");
    if (!tab) return;
    const stack = stackByEntry.get(tab.closest(".library-card").dataset.entryId);
    dialogTitle.textContent = stack.title;
    entries.replaceChildren(...stack.movies.map(movie => buildLibraryResult(movie, "grid")));
    // Keep the existing entry menu in the modal's interactive subtree.
    if (entryMenu) dialog.append(entryMenu);
    dialog.scrollTop = 0;
    dialog.showModal();
  });

  dialog.addEventListener("close", () => {
    if (dialog.open) return;
    if (entryMenu) entryMenuHome.insertBefore(entryMenu, entryMenuNext);
    entries.replaceChildren();
  });

  reset(initialStacks);
  groupCards(grid);
  return {reset, groupCards};
}
