(() => {
  const form = document.getElementById("add-watch-form");
  const byId = (id) => document.getElementById("watch-" + id);
  const field = (name) => form.elements.namedItem(name);
  const title = field("title");
  const mode = field("mode");
  const mediaType = field("tv");
  const tmdbId = field("tmdb_id");
  const director = field("director");
  const directorDetails = byId("director-details");
  const seasonNumber = field("season");
  const date = field("date");
  const searchResults = byId("search-results");
  const searchStatus = byId("search-status");
  const seasonOptions = byId("season-options");
  const seasonStatus = byId("season-status");
  const changeSeason = byId("change-season");
  const retrySeasons = byId("retry-seasons");
  const ratingGroup = form.querySelector('[role="radiogroup"]');
  const saveButton = form.querySelector('[type="submit"]');
  const saveLabel = byId("save-label");
  let searchTimer;
  let searchRequest;
  let seasonRequest;
  let directorRequest;
  let searchItems = [];
  let activeResult = -1;
  let seriesPoster = "";
  let fetchedDirector = "";

  const SENTIMENT_LABELS = {
    "1": "1 · Trash",
    "2": "2 · Skippable",
    "3": "3 · Mid",
    "4": "4 · Great",
    "5": "5 · Masterpiece",
  };
  const livePoster = document.getElementById("add-live-poster");
  const liveNoPoster = document.getElementById("add-live-no-poster");
  const liveType = document.getElementById("add-live-type");
  const liveYear = document.getElementById("add-live-year");
  const liveSentiment = document.getElementById("add-live-sentiment");
  const liveTitle = document.getElementById("add-live-title");
  const liveDirector = document.getElementById("add-live-director");
  const liveSeasonRow = document.getElementById("add-live-season-row");
  const liveSeason = document.getElementById("add-live-season");
  const liveDate = document.getElementById("add-live-date");
  const liveFlagCinema = document.getElementById("add-live-flag-cinema");
  const liveFlagRewatch = document.getElementById("add-live-flag-rewatch");
  const liveDrawerBtn = document.getElementById("add-live-drawer-btn");
  const cinemaState = document.getElementById("add-cinema-state");
  const rewatchState = document.getElementById("add-rewatch-state");
  const cinemaInput = field("cinema");
  const rewatchInput = field("rewatch");

  function formatDisplayDate(iso) {
    if (!iso) return "Today";
    const parts = iso.split("-");
    if (parts.length !== 3) return iso;
    const d = new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]));
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
  }

  function syncLivePreview() {
    const titleVal = title.value.trim();
    const yearVal = field("year").value.trim();
    const isTv = mediaType.value === "1";
    const ratingVal = field("rating").value.trim();
    const seasonLabel = seasonNumber.value
      ? field("season_name").value || (seasonNumber.value === "0" ? "Specials" : "Season " + seasonNumber.value)
      : "";
    const activePoster = field("season_poster").value || seriesPoster || field("poster_url").value || "";
    const directorVal = director.value.trim() || fetchedDirector || "";
    const isCinema = Boolean(cinemaInput && cinemaInput.checked);
    const isRewatch = Boolean(rewatchInput && rewatchInput.checked);

    if (liveTitle) {
      liveTitle.textContent = titleVal || "Select a film or series";
      liveTitle.classList.toggle("is-placeholder", !titleVal);
    }
    if (liveType) liveType.textContent = isTv ? "TV Series" : "Movie";
    if (liveYear) liveYear.textContent = yearVal || "—";
    if (liveSentiment) {
      liveSentiment.dataset.level = ratingVal;
      liveSentiment.textContent = SENTIMENT_LABELS[ratingVal] || "Unrated";
    }
    if (liveDirector) liveDirector.textContent = directorVal || "—";
    if (liveSeasonRow) liveSeasonRow.hidden = !isTv;
    if (liveSeason) liveSeason.textContent = seasonLabel || "—";
    if (liveDate) liveDate.textContent = formatDisplayDate(date.value);

    if (cinemaState) cinemaState.textContent = isCinema ? "ON" : "OFF";
    if (rewatchState) rewatchState.textContent = isRewatch ? "ON" : "OFF";
    if (liveFlagCinema) liveFlagCinema.hidden = !isCinema;
    if (liveFlagRewatch) liveFlagRewatch.hidden = !isRewatch;

    if (livePoster && liveNoPoster) {
      if (activePoster) {
        setPoster(livePoster, activePoster);
        liveNoPoster.hidden = true;
      } else {
        livePoster.hidden = true;
        livePoster.removeAttribute("src");
        liveNoPoster.hidden = false;
      }
    }

    if (liveDrawerBtn) {
      liveDrawerBtn.hidden = !titleVal;
      liveDrawerBtn.setAttribute("data-title", titleVal);
      liveDrawerBtn.setAttribute("data-year", yearVal);
      liveDrawerBtn.setAttribute("data-director", directorVal);
      liveDrawerBtn.setAttribute("data-tv", isTv ? "1" : "0");
      liveDrawerBtn.setAttribute("data-poster", activePoster);
      liveDrawerBtn.setAttribute("data-tmdb-id", tmdbId.value || "");
    }
  }

  if (!date.value) {
    const now = new Date();
    const month = String(now.getMonth() + 1).padStart(2, "0");
    const day = String(now.getDate()).padStart(2, "0");
    date.value = [now.getFullYear(), month, day].join("-");
  }

  function showError(name, message, control) {
    const error = byId("error-" + name);
    error.textContent = message;
    error.hidden = !message;
    if (control) {
      if (message) control.setAttribute("aria-invalid", "true");
      else control.removeAttribute("aria-invalid");
    }
  }

  function setPoster(image, url, fallback = "") {
    const source = url || fallback;
    image.onerror = () => {
      if (fallback && source !== fallback) setPoster(image, fallback);
      else image.hidden = true;
    };
    image.hidden = !source;
    if (source) image.src = source;
    else image.removeAttribute("src");
  }

  function fillOption(option, name, metadata, poster, fallback) {
    const artwork = document.createElement("span");
    artwork.className = "watch-poster";
    const image = document.createElement("img");
    image.alt = "";
    image.loading = "lazy";
    setPoster(image, poster, fallback);
    artwork.append(image);

    const copy = document.createElement("span");
    copy.textContent = name;
    if (metadata) {
      const small = document.createElement("span");
      small.className = "watch-meta";
      small.textContent = metadata;
      copy.append(small);
    }
    option.className = "watch-option";
    option.append(artwork, copy);
  }

  function stopSearch() {
    clearTimeout(searchTimer);
    searchRequest?.abort();
    searchItems = [];
    activeResult = -1;
    searchResults.replaceChildren();
    searchResults.hidden = true;
    searchStatus.textContent = "";
    title.setAttribute("aria-expanded", "false");
    title.removeAttribute("aria-activedescendant");
  }

  function scheduleSearch() {
    stopSearch();
    const query = title.value.trim();
    if (mode.value !== "search" || tmdbId.value || query.length < 2) return;

    searchStatus.textContent = "Searching titles\u2026";
    searchTimer = setTimeout(async () => {
      const request = new AbortController();
      searchRequest = request;
      const url = new URL(form.dataset.searchUrl, location.href);
      url.searchParams.set("q", query);
      try {
        const response = await fetch(url, { signal: request.signal });
        if (!response.ok) throw new Error();
        const results = await response.json();
        if (request.signal.aborted) return;
        searchItems = results;
        results.forEach((item, index) => {
          const option = document.createElement("li");
          option.id = "watch-result-" + index;
          option.dataset.index = index;
          option.setAttribute("role", "option");
          option.setAttribute("aria-selected", "false");
          fillOption(option, item.title, [item.type === "tv" ? "TV series" : "Movie", item.year]
            .filter(Boolean).join(" \u00b7 "), item.poster);
          searchResults.append(option);
        });
        searchResults.hidden = !results.length;
        title.setAttribute("aria-expanded", String(Boolean(results.length)));
        searchStatus.textContent = results.length
          ? results.length + (results.length === 1 ? " title found." : " titles found.")
          : "No titles found. Try another search or add manually.";
      } catch {
        if (!request.signal.aborted) {
          searchStatus.textContent = "Search is unavailable. Try again or add manually.";
        }
      }
    }, 280);
  }

  function toggleManualSeason(visible) {
    byId("manual-season").hidden = !visible;
    seasonNumber.required = visible;
  }

  function updatePreview() {
    byId("preview-title").textContent = title.value;
    byId("preview-meta").textContent = [mediaType.value === "1" ? "TV series" : "Movie", field("year").value]
      .filter(Boolean).join(" \u00b7 ");
    const titlePoster = seriesPoster || field("poster_url").value;
    setPoster(byId("title-poster"), titlePoster);
    byId("season-selection").hidden = !seasonNumber.value;
    byId("preview-season").textContent = seasonNumber.value
      ? field("season_name").value || (seasonNumber.value === "0" ? "Specials" : "Season " + seasonNumber.value)
      : "";
    setPoster(
      byId("preview-poster"), field("season_poster").value, titlePoster,
    );
    syncLivePreview();
  }

  function expandSeasons(expanded) {
    seasonOptions.hidden = !expanded;
    changeSeason.setAttribute("aria-expanded", String(expanded));
  }

  function chooseSeason(season, moveFocus) {
    seasonNumber.value = season.number;
    field("season_name").value = season.name;
    field("season_poster").value = season.poster || "";
    for (const option of seasonOptions.children) {
      option.setAttribute("aria-pressed", String(option.dataset.number === seasonNumber.value));
    }
    changeSeason.hidden = seasonOptions.children.length <= 1;
    toggleManualSeason(false);
    expandSeasons(false);
    showError("season", "", seasonNumber);
    updatePreview();
    if (moveFocus) (changeSeason.hidden ? ratingGroup.firstElementChild : changeSeason).focus();
  }

  function toggleDirector(visible) {
    directorDetails.hidden = !visible;
    director.disabled = !visible;
    if (!visible) directorDetails.open = false;
  }

  function showDirectorIfMissing(credit) {
    const clean = (credit || "").trim();
    fetchedDirector = clean && clean.toLowerCase() !== "unknown" ? clean : "";
    toggleDirector(Boolean(director.value) || !fetchedDirector);
    syncLivePreview();
  }

  async function loadMovieDirector() {
    const request = new AbortController();
    directorRequest = request;
    const url = new URL(form.dataset.directorUrl, location.href);
    url.searchParams.set("id", tmdbId.value);
    url.searchParams.set("type", "movie");
    try {
      const response = await fetch(url, { signal: request.signal });
      if (!response.ok) throw new Error();
      const data = await response.json();
      if (!request.signal.aborted) showDirectorIfMissing(data.director);
    } catch {
      if (!request.signal.aborted) showDirectorIfMissing();
    }
  }

  async function loadSeasons() {
    seasonRequest?.abort();
    const request = new AbortController();
    seasonRequest = request;
    seasonOptions.replaceChildren();
    expandSeasons(false);
    retrySeasons.hidden = true;
    changeSeason.hidden = true;
    toggleManualSeason(false);
    seasonStatus.textContent = "Loading seasons\u2026";
    const url = form.dataset.seasonsUrl.replace("/0/seasons", "/" + tmdbId.value + "/seasons");
    try {
      const response = await fetch(url, { signal: request.signal });
      if (!response.ok) throw new Error();
      const data = await response.json();
      if (request.signal.aborted) return;
      const { seasons, poster, director: credit } = data;
      showDirectorIfMissing(credit);
      seriesPoster = poster || "";
      seasonStatus.textContent = seasons.length ? "" : "No seasons listed. Enter the season number.";
      if (!seasons.length) {
        toggleManualSeason(true);
        updatePreview();
        return;
      }

      seasons.forEach((season) => {
        const option = document.createElement("button");
        option.type = "button";
        option.dataset.number = season.number;
        option.setAttribute("aria-pressed", "false");
        const count = season.episode_count;
        const metadata = [season.year, count == null ? "" : count + (count === 1 ? " episode" : " episodes")]
          .filter(Boolean).join(" \u00b7 ");
        fillOption(option, season.name, metadata, season.poster || seriesPoster || field("poster_url").value);
        option.addEventListener("click", () => chooseSeason(season, true));
        seasonOptions.append(option);
      });
      const previous = seasons.find((season) => String(season.number) === seasonNumber.value);
      if (previous || (!seasonNumber.value && seasons.length === 1)) {
        chooseSeason(previous || seasons[0], false);
      } else {
        changeSeason.hidden = !seasonNumber.value;
        expandSeasons(!seasonNumber.value);
        updatePreview();
      }
    } catch {
      if (!request.signal.aborted) {
        seasonStatus.textContent = "Could not load seasons. Enter the season number or retry.";
        retrySeasons.hidden = false;
        toggleManualSeason(true);
        showDirectorIfMissing();
      }
    }
  }

  function updateMediaTypeStyle() {
    for (const option of mediaType) option.closest("label").classList.toggle("active", option.checked);
  }

  function renderTitleMode() {
    updateMediaTypeStyle();
    const matched = Boolean(tmdbId.value);
    const manual = mode.value === "manual";
    const isTv = mediaType.value === "1";
    byId("search").hidden = matched;
    byId("selected").hidden = !matched;
    byId("manual-year").hidden = !manual;
    toggleDirector(Boolean(director.value) || (manual && Boolean(title.value.trim())));
    byId("seasons").hidden = !matched || !isTv;
    toggleManualSeason(manual && isTv);
    byId("mode-switch").textContent = manual ? "Search titles" : "Add manually";

    if (manual) {
      for (const attribute of ["role", "aria-autocomplete", "aria-expanded", "aria-controls"]) {
        title.removeAttribute(attribute);
      }
    } else {
      title.setAttribute("role", "combobox");
      title.setAttribute("aria-autocomplete", "list");
      title.setAttribute("aria-expanded", "false");
      title.setAttribute("aria-controls", searchResults.id);
    }

    if (matched) {
      updatePreview();
      if (isTv) loadSeasons();
      else loadMovieDirector();
    } else {
      syncLivePreview();
    }
  }

  function resetTitle(nextMode) {
    stopSearch();
    seasonRequest?.abort();
    directorRequest?.abort();
    fetchedDirector = "";
    if (tmdbId.value || nextMode !== mode.value) director.value = "";
    for (const name of ["tmdb_id", "poster_url", "year", "season", "season_name", "season_poster"]) {
      field(name).value = "";
    }
    seriesPoster = "";
    mode.value = nextMode;
    showError("title", "", title);
    showError("season", "", seasonNumber);
    showError("year", "", field("year"));
    renderTitleMode();
    title.focus();
    if (nextMode === "search") {
      title.select();
      scheduleSearch();
    }
  }

  function chooseTitle(item) {
    stopSearch();
    title.value = item.title;
    tmdbId.value = item.id;
    field("poster_url").value = item.poster_w500 || item.poster || "";
    field("year").value = item.year || "";
    mediaType.value = item.type === "tv" ? "1" : "0";
    showError("title", "", title);
    renderTitleMode();
    (item.type === "tv" ? byId("season-label") : ratingGroup.firstElementChild).focus();
  }

  title.addEventListener("input", () => {
    showError("title", "", title);
    if (mode.value === "manual") toggleDirector(Boolean(title.value.trim()));
    syncLivePreview();
    scheduleSearch();
  });

  title.addEventListener("keydown", (event) => {
    if (mode.value !== "search" || tmdbId.value) return;
    if (event.key === "Escape" || event.key === "Tab") {
      if (event.key === "Escape" && searchItems.length) event.preventDefault();
      stopSearch();
    } else if (event.key === "Enter") {
      event.preventDefault();
      if (activeResult >= 0) chooseTitle(searchItems[activeResult]);
      else if (!searchItems.length) scheduleSearch();
    } else if (searchItems.length && ["ArrowDown", "ArrowUp"].includes(event.key)) {
      event.preventDefault();
      const count = searchItems.length;
      const offset = event.key === "ArrowDown" ? 1 : -1;
      activeResult = activeResult < 0 && offset < 0 ? count - 1 : (activeResult + count + offset) % count;
      for (const [index, option] of Array.from(searchResults.children).entries()) {
        option.setAttribute("aria-selected", String(index === activeResult));
      }
      const option = searchResults.children[activeResult];
      title.setAttribute("aria-activedescendant", option.id);
      option.scrollIntoView({ block: "nearest" });
    }
  });

  searchResults.addEventListener("click", (event) => {
    const option = event.target.closest("[data-index]");
    if (option) chooseTitle(searchItems[option.dataset.index]);
  });
  document.addEventListener("pointerdown", (event) => {
    if (!byId("search").contains(event.target) && searchStatus.textContent) stopSearch();
  });

  byId("mode-switch").addEventListener("click", () => {
    resetTitle(mode.value === "search" ? "manual" : "search");
  });
  byId("change-title").addEventListener("click", () => resetTitle("search"));
  for (const option of mediaType) {
    option.addEventListener("change", () => {
      if (tmdbId.value) {
        resetTitle("search");
        return;
      }
      updateMediaTypeStyle();
      toggleManualSeason(mode.value === "manual" && mediaType.value === "1");
      showError("season", "", seasonNumber);
      syncLivePreview();
    });
  }
  retrySeasons.addEventListener("click", loadSeasons);
  changeSeason.addEventListener("click", () => {
    const opening = seasonOptions.hidden;
    expandSeasons(opening);
    if (opening) (seasonOptions.querySelector('[aria-pressed="true"]') || seasonOptions.firstElementChild).focus();
  });
  seasonNumber.addEventListener("input", () => {
    field("season_name").value = "";
    field("season_poster").value = "";
    showError("season", "", seasonNumber);
    if (tmdbId.value) updatePreview();
    else syncLivePreview();
  });
  date.addEventListener("input", () => {
    showError("date", "", date);
    syncLivePreview();
  });
  form.querySelectorAll("[data-date-offset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const offsetDays = parseInt(btn.getAttribute("data-date-offset") || "0", 10);
      const target = new Date();
      target.setDate(target.getDate() + offsetDays);
      const month = String(target.getMonth() + 1).padStart(2, "0");
      const day = String(target.getDate()).padStart(2, "0");
      date.value = [target.getFullYear(), month, day].join("-");
      showError("date", "", date);
      syncLivePreview();
    });
  });
  field("year").addEventListener("input", () => {
    showError("year", "", field("year"));
    syncLivePreview();
  });
  director.addEventListener("input", syncLivePreview);
  if (cinemaInput) cinemaInput.addEventListener("change", syncLivePreview);
  if (rewatchInput) rewatchInput.addEventListener("change", syncLivePreview);
  new MutationObserver(() => {
    showError("rating", "", ratingGroup);
    syncLivePreview();
  }).observe(field("rating"), { attributes: true, attributeFilter: ["value"] });
  form.querySelectorAll(".sentiment-option").forEach((btn) => {
    btn.addEventListener("click", () => setTimeout(syncLivePreview, 0));
    btn.addEventListener("keydown", () => setTimeout(syncLivePreview, 0));
  });

  form.addEventListener("submit", (event) => {
    if (saveButton.disabled) {
      event.preventDefault();
      return;
    }
    let firstInvalid;
    if (mode.value === "search" && !tmdbId.value) {
      showError("title", "Select a search result or add the title manually.", title);
      firstInvalid = title;
    }
    if (mediaType.value === "1" && !seasonNumber.value) {
      showError("season", "Choose a season.", seasonNumber);
      firstInvalid ||= seasonOptions.hidden ? byId("season-label") : seasonOptions.firstElementChild;
    }
    if (!field("rating").value) {
      showError("rating", "Choose a rating.", ratingGroup);
      firstInvalid ||= ratingGroup.firstElementChild;
    }
    if (firstInvalid) {
      event.preventDefault();
      firstInvalid.focus();
      return;
    }
    saveButton.disabled = true;
    saveLabel.textContent = "Saving\u2026";
  });
  window.addEventListener("pageshow", () => {
    saveButton.disabled = false;
    saveLabel.textContent = "Save watch";
  });

  renderTitleMode();
  if (mode.value === "search" && !tmdbId.value && title.value.trim().length >= 2) {
    scheduleSearch();
  }
  if (!byId("error-rating").hidden) ratingGroup.setAttribute("aria-invalid", "true");
  form.querySelector(".watch-save-error")?.focus();
})();

