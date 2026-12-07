(() => {
  const panel = document.getElementById("watchlist-panel");
  const grid = document.getElementById("watchlist-grid");
  const cards = [...grid.querySelectorAll(".watchlist-card")];
  const count = document.getElementById("total-entries-badge");
  const emptyResults = document.getElementById("watchlist-no-matches");

  for (const date of grid.querySelectorAll("time")) {
    date.textContent = formatLibraryWatchDate(date.dateTime);
  }

  document.getElementById("watchlist-search").addEventListener("input", (event) => {
    const query = event.target.value.trim().toLowerCase();
    let visibleCount = 0;
    for (const card of cards) {
      const title = card.querySelector(".card-title").textContent;
      const metadata = card.querySelector(".card-meta").textContent;
      const visible = title.toLowerCase().includes(query) || metadata.toLowerCase().includes(query);
      card.hidden = !visible;
      if (visible) visibleCount++;
    }
    count.textContent = `(${visibleCount})`;
    grid.hidden = !visibleCount;
    if (emptyResults) emptyResults.hidden = visibleCount > 0;
  });

  const removeForm = document.getElementById("watchlist-remove-form");
  const entryMenu = setupLibraryEntryMenu(panel, document.getElementById("library-entry-menu"));
  removeForm.addEventListener("submit", (event) => {
    const trigger = entryMenu.activeTrigger();
    if (!trigger || !window.confirm("Remove from watchlist?")) {
      event.preventDefault();
      entryMenu.close();
      trigger?.focus({preventScroll: true});
      return;
    }
    removeForm.elements.item_id.value = trigger.dataset.id;
  });

  const toggle = document.getElementById("watchlist-add-toggle");
  const form = document.getElementById("watchlist-add-form");
  const titleInput = document.getElementById("watchlist-add-title");
  const suggestions = document.getElementById("watchlist-suggestions");
  const suggestionTemplate = document.getElementById("watchlist-suggestion");
  const status = document.getElementById("watchlist-lookup-status");
  let lookupTimer;
  let lookupRequest;

  function clearSuggestions() {
    clearTimeout(lookupTimer);
    lookupRequest?.abort();
    suggestions.replaceChildren();
    suggestions.hidden = true;
    status.textContent = "";
  }

  function showAddForm(open) {
    toggle.setAttribute("aria-expanded", String(open));
    form.hidden = !open;
    if (open) {
      titleInput.focus();
    } else {
      clearSuggestions();
      toggle.focus();
    }
  }

  toggle.addEventListener("click", () => showAddForm(form.hidden));

  titleInput.addEventListener("input", () => {
    clearSuggestions();
    form.elements.year.value = "";
    form.elements.tv.value = "0";
    form.elements.tmdb_id.value = "";
    form.elements.poster_url.value = "";
    const query = titleInput.value.trim();
    if (query.length >= 2) lookupTimer = setTimeout(() => lookupTitles(query), 300);
  });

  async function lookupTitles(query) {
    const request = new AbortController();
    lookupRequest = request;
    const url = new URL(form.dataset.searchUrl, window.location.href);
    url.searchParams.set("q", query);
    url.searchParams.set("tv", "0");
    try {
      const response = await fetch(url, {signal: request.signal});
      if (!response.ok) throw new Error("Title search failed");
      const items = await response.json();
      if (request.signal.aborted) return;

      for (const item of items) {
        const option = suggestionTemplate.content.cloneNode(true);
        option.querySelector("img").src = libraryPosterUrl(item.poster);
        option.querySelector("[data-title]").textContent = item.title;
        option.querySelector("[data-details]").textContent = [
          item.type === "tv" ? "TV series" : "Movie", item.year
        ].filter(Boolean).join(" • ");
        option.querySelector("button").addEventListener("click", () => {
          titleInput.value = item.title;
          form.elements.year.value = item.year ?? "";
          form.elements.tv.value = item.type === "tv" ? "1" : "0";
          form.elements.tmdb_id.value = item.id ?? "";
          const poster = item.poster_w500 || item.poster;
          form.elements.poster_url.value = poster ? libraryPosterUrl(poster) : "";
          clearSuggestions();
          titleInput.focus();
        });
        suggestions.append(option);
      }
      suggestions.hidden = items.length === 0;
      if (!items.length) status.textContent = "No matches. You can still save the title you entered.";
    } catch (error) {
      if (!request.signal.aborted) status.textContent = "Search is unavailable. You can still save the title you entered.";
    }
  }

  form.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown" && event.target === titleInput && !suggestions.hidden) {
      event.preventDefault();
      suggestions.querySelector("button").focus();
    }
    if (event.key === "Escape") {
      event.preventDefault();
      if (suggestions.hidden) {
        showAddForm(false);
      } else {
        clearSuggestions();
        titleInput.focus();
      }
    }
  });
  form.addEventListener("focusout", (event) => {
    if (!form.contains(event.relatedTarget)) clearSuggestions();
  });
})();
