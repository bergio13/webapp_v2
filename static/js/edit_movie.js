/**
 * edit_movie.js — Live preview, TMDB re-matching, date shortcuts, and safe removal.
 */
(function () {
  "use strict";

  const SENTIMENT_LABELS = {
    "1": "1 · Trash",
    "2": "2 · Skippable",
    "3": "3 · Mid",
    "4": "4 · Great",
    "5": "5 · Masterpiece",
  };

  function init() {
    const form = document.getElementById("edit-movie-form");
    if (!form) return;

    const searchUrl = form.dataset.searchUrl || "/search_tmdb?feedback=1";
    const directorUrl = form.dataset.directorUrl || "/api/director";
    const seasonsUrlTemplate = form.dataset.seasonsUrl || "/api/tv/0/seasons";

    const titleInput = document.getElementById("movie");
    const yearInput = document.getElementById("year");
    const directorInput = document.getElementById("director");
    const genreInput = document.getElementById("genre");
    const dateInput = document.getElementById("watch-date");
    const ratingInput = document.getElementById("rating");
    const tvRadios = form.querySelectorAll('input[name="tv"]');
    const cinemaInput = document.getElementById("edit-cinema");
    const rewatchInput = document.getElementById("edit-rewatch");
    const cinemaStateEl = document.getElementById("edit-cinema-state");
    const rewatchStateEl = document.getElementById("edit-rewatch-state");

    const tmdbIdInput = document.getElementById("edit-tmdb-id");
    const posterUrlInput = document.getElementById("edit-poster-url");
    const seasonPosterInput = document.getElementById("edit-season-poster");
    const refreshTmdbInput = document.getElementById("edit-refresh-tmdb");

    // Preview elements
    const mastheadTitle = document.getElementById("edit-masthead-title");
    const unsavedPill = document.getElementById("edit-unsaved-pill");
    const previewPosterImg = document.getElementById("edit-preview-poster-img");
    const previewNoPoster = document.getElementById("edit-preview-no-poster");
    const previewType = document.getElementById("edit-preview-type");
    const previewYear = document.getElementById("edit-preview-year");
    const previewSentiment = document.getElementById("edit-preview-sentiment");
    const previewTitle = document.getElementById("edit-preview-title");
    const previewDirector = document.getElementById("edit-preview-director");
    const previewGenre = document.getElementById("edit-preview-genre");
    const previewDate = document.getElementById("edit-preview-date");
    const previewFlagCinema = document.getElementById("edit-preview-flag-cinema");
    const previewFlagRewatch = document.getElementById("edit-preview-flag-rewatch");
    const previewDrawerBtn = document.getElementById("edit-preview-drawer-btn");

    // TMDB rematch elements
    const rematchToggle = document.getElementById("edit-tmdb-toggle");
    const rematchPanel = document.getElementById("edit-tmdb-panel");
    const rematchInput = document.getElementById("edit-tmdb-query");
    const rematchStatus = document.getElementById("edit-tmdb-status");
    const rematchResults = document.getElementById("edit-tmdb-results");
    const rematchSeasonsWrap = document.getElementById("edit-tmdb-seasons-wrap");
    const rematchSeasonsList = document.getElementById("edit-tmdb-seasons");
    const matchBar = document.getElementById("edit-tmdb-match-bar");
    const matchText = document.getElementById("edit-tmdb-match-text");
    const matchRevertBtn = document.getElementById("edit-tmdb-revert");

    // Delete confirm elements
    const removeTrigger = document.getElementById("edit-remove-trigger");
    const removeConfirmBox = document.getElementById("edit-remove-confirm");
    const removeCancelBtn = document.getElementById("edit-remove-cancel");

    const originalPoster = form.dataset.originalPoster || "";
    let currentPoster = originalPoster;
    let searchTimer = null;
    let activeSearchController = null;
    let selectedSeriesTitle = "";

    function getTvValue() {
      const checked = form.querySelector('input[name="tv"]:checked');
      return checked ? checked.value : "0";
    }

    function snapshotState() {
      return JSON.stringify({
        movie: titleInput ? titleInput.value.trim() : "",
        year: yearInput ? yearInput.value.trim() : "",
        director: directorInput ? directorInput.value.trim() : "",
        genre: genreInput ? genreInput.value.trim() : "",
        date: dateInput ? dateInput.value.trim() : "",
        rating: ratingInput ? ratingInput.value : "3",
        tv: getTvValue(),
        cinema: cinemaInput ? cinemaInput.checked : false,
        rewatch: rewatchInput ? rewatchInput.checked : false,
        poster: currentPoster,
      });
    }

    const initialSnapshot = snapshotState();

    function formatDisplayDate(iso) {
      if (!iso) return "—";
      const parts = iso.split("-");
      if (parts.length !== 3) return iso;
      const d = new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]));
      if (Number.isNaN(d.getTime())) return iso;
      return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
    }

    function setPosterPreview(url) {
      currentPoster = url || "";
      const hasValid = Boolean(currentPoster && !currentPoster.includes("via.placeholder.com"));
      if (previewPosterImg && previewNoPoster) {
        if (hasValid) {
          previewPosterImg.src = currentPoster;
          previewPosterImg.hidden = false;
          previewNoPoster.hidden = true;
        } else {
          previewPosterImg.hidden = true;
          previewNoPoster.hidden = false;
        }
      }
    }

    function syncPreview() {
      const title = (titleInput && titleInput.value.trim()) || "Untitled entry";
      const year = (yearInput && yearInput.value.trim()) || "—";
      const director = (directorInput && directorInput.value.trim()) || "Unknown";
      const genre = (genreInput && genreInput.value.trim()) || "—";
      const dateVal = dateInput ? dateInput.value.trim() : "";
      const rating = (ratingInput && ratingInput.value) || "3";
      const isTv = getTvValue() === "1";
      const isCinema = Boolean(cinemaInput && cinemaInput.checked);
      const isRewatch = Boolean(rewatchInput && rewatchInput.checked);

      if (mastheadTitle) mastheadTitle.textContent = title;
      if (previewTitle) previewTitle.textContent = title;
      if (previewType) previewType.textContent = isTv ? "TV Series" : "Movie";
      if (previewYear) previewYear.textContent = year;
      if (previewDirector) previewDirector.textContent = director;
      if (previewGenre) previewGenre.textContent = genre;
      if (previewDate) previewDate.textContent = formatDisplayDate(dateVal);

      if (previewSentiment) {
        previewSentiment.dataset.level = rating;
        previewSentiment.textContent = SENTIMENT_LABELS[rating] || `${rating} / 5`;
      }

      if (cinemaStateEl) cinemaStateEl.textContent = isCinema ? "ON" : "OFF";
      if (rewatchStateEl) rewatchStateEl.textContent = isRewatch ? "ON" : "OFF";
      if (previewFlagCinema) previewFlagCinema.hidden = !isCinema;
      if (previewFlagRewatch) previewFlagRewatch.hidden = !isRewatch;

      if (previewDrawerBtn) {
        previewDrawerBtn.setAttribute("data-title", title);
        previewDrawerBtn.setAttribute("data-year", year === "—" ? "" : year);
        previewDrawerBtn.setAttribute("data-director", director === "Unknown" ? "" : director);
        previewDrawerBtn.setAttribute("data-tv", isTv ? "1" : "0");
        previewDrawerBtn.setAttribute("data-poster", currentPoster);
      }

      if (unsavedPill) {
        unsavedPill.hidden = snapshotState() === initialSnapshot;
      }
    }

    // Bind live preview updates
    [titleInput, yearInput, directorInput, genreInput, dateInput].forEach((el) => {
      if (el) el.addEventListener("input", syncPreview);
    });
    tvRadios.forEach((radio) => radio.addEventListener("change", () => {
      syncPreview();
      if (rematchPanel && !rematchPanel.hidden && rematchInput && rematchInput.value.trim().length >= 2) {
        runTmdbSearch(rematchInput.value.trim());
      }
    }));
    if (cinemaInput) cinemaInput.addEventListener("change", syncPreview);
    if (rewatchInput) rewatchInput.addEventListener("change", syncPreview);

    form.querySelectorAll(".sentiment-option").forEach((btn) => {
      btn.addEventListener("click", () => window.setTimeout(syncPreview, 0));
      btn.addEventListener("keydown", () => window.setTimeout(syncPreview, 0));
    });

    // Date shortcuts (Today / Yesterday)
    form.querySelectorAll("[data-date-offset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (!dateInput) return;
        const offsetDays = parseInt(btn.getAttribute("data-date-offset") || "0", 10);
        const target = new Date();
        target.setDate(target.getDate() + offsetDays);
        const yyyy = target.getFullYear();
        const mm = String(target.getMonth() + 1).padStart(2, "0");
        const dd = String(target.getDate()).padStart(2, "0");
        dateInput.value = `${yyyy}-${mm}-${dd}`;
        syncPreview();
      });
    });

    // ── TMDB Re-match Controller ──
    function clearSeasonPicker() {
      if (rematchSeasonsWrap) rematchSeasonsWrap.hidden = true;
      if (rematchSeasonsList) rematchSeasonsList.innerHTML = "";
    }

    async function loadTvSeasons(seriesId, baseTitle) {
      if (!rematchSeasonsWrap || !rematchSeasonsList) return;
      clearSeasonPicker();
      selectedSeriesTitle = baseTitle;
      const url = seasonsUrlTemplate.replace("/0/", `/${seriesId}/`);
      try {
        const res = await fetch(url);
        if (!res.ok) return;
        const data = await res.json();
        if (data.director && directorInput) {
          directorInput.value = data.director;
        }
        const seasons = Array.isArray(data.seasons) ? data.seasons : [];
        if (seasons.length === 0) return;

        rematchSeasonsWrap.hidden = false;
        seasons.forEach((season) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "edit-season-btn";
          btn.textContent = season.name || `Season ${season.number}`;
          btn.addEventListener("click", () => {
            rematchSeasonsList.querySelectorAll(".edit-season-btn").forEach((b) => b.classList.remove("is-active"));
            btn.classList.add("is-active");
            if (titleInput) titleInput.value = `${selectedSeriesTitle}, ${season.name || `Season ${season.number}`}`;
            if (season.poster && seasonPosterInput) {
              seasonPosterInput.value = season.poster;
              setPosterPreview(season.poster);
            }
            if (season.air_date && yearInput && season.air_date.length >= 4) {
              yearInput.value = season.air_date.slice(0, 4);
            }
            syncPreview();
          });
          rematchSeasonsList.appendChild(btn);
        });
      } catch (_err) {
        // Season lookup is optional; keep base series match.
      }
    }

    async function applyTmdbMatch(item) {
      const isTv = getTvValue() === "1";
      if (titleInput && item.title) titleInput.value = item.title;
      if (yearInput && item.year) yearInput.value = String(item.year).slice(0, 4);
      if (tmdbIdInput) tmdbIdInput.value = String(item.id || "");
      if (posterUrlInput) posterUrlInput.value = item.poster || "";
      if (seasonPosterInput) seasonPosterInput.value = "";
      if (refreshTmdbInput) refreshTmdbInput.value = "0";
      if (genreInput) genreInput.value = "";

      if (item.poster) {
        setPosterPreview(item.poster);
      }

      if (matchBar && matchText) {
        matchText.textContent = `Matched TMDB: ${item.title}${item.year ? ` (${item.year})` : ""}`;
        matchBar.hidden = false;
      }
      if (rematchResults) rematchResults.innerHTML = "";
      if (rematchStatus) rematchStatus.textContent = "";

      if (item.id) {
        if (isTv) {
          await loadTvSeasons(item.id, item.title);
        } else {
          clearSeasonPicker();
          try {
            const res = await fetch(`${directorUrl}?id=${encodeURIComponent(item.id)}&type=movie`);
            if (res.ok) {
              const data = await res.json();
              if (data.director && directorInput) {
                directorInput.value = data.director;
              }
            }
          } catch (_err) {
            // Keep existing director on lookup failure.
          }
        }
      }
      syncPreview();
    }

    async function runTmdbSearch(query) {
      if (!rematchStatus || !rematchResults) return;
      if (activeSearchController) activeSearchController.abort();
      if (query.length < 2) {
        rematchResults.innerHTML = "";
        rematchStatus.textContent = "Type at least 2 characters to search TMDB.";
        return;
      }

      activeSearchController = new AbortController();
      const isTv = getTvValue() === "1";
      rematchStatus.textContent = `Searching ${isTv ? "TV series" : "movies"} on TMDB…`;

      try {
        const sep = searchUrl.includes("?") ? "&" : "?";
        const url = `${searchUrl}${sep}q=${encodeURIComponent(query)}&tv=${isTv ? "1" : "0"}`;
        const res = await fetch(url, { signal: activeSearchController.signal });
        const payload = await res.json();
        if (!res.ok || payload.error) {
          rematchResults.innerHTML = "";
          rematchStatus.textContent = payload.error || "Could not search TMDB right now.";
          return;
        }
        const results = Array.isArray(payload) ? payload : [];
        rematchResults.innerHTML = "";
        if (results.length === 0) {
          rematchStatus.textContent = `No ${isTv ? "series" : "movies"} found for “${query}”.`;
          return;
        }
        rematchStatus.textContent = `${results.length} ${results.length === 1 ? "match" : "matches"} found — select one to update metadata & poster:`;
        results.slice(0, 8).forEach((item) => {
          const li = document.createElement("li");
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "edit-tmdb-option";

          if (item.poster) {
            const img = document.createElement("img");
            img.src = item.poster;
            img.alt = "";
            img.loading = "lazy";
            btn.appendChild(img);
          } else {
            const ph = document.createElement("span");
            ph.className = "edit-tmdb-option-placeholder";
            ph.textContent = "—";
            btn.appendChild(ph);
          }

          const copy = document.createElement("span");
          const t = document.createElement("span");
          t.className = "edit-tmdb-option-title";
          t.textContent = item.title || "Untitled";
          const m = document.createElement("span");
          m.className = "edit-tmdb-option-meta";
          m.textContent = `${isTv ? "TV Series" : "Movie"}${item.year ? ` · ${item.year}` : ""}`;
          copy.appendChild(t);
          copy.appendChild(m);
          btn.appendChild(copy);

          const cta = document.createElement("span");
          cta.className = "edit-tmdb-option-cta";
          cta.textContent = "Use";
          btn.appendChild(cta);

          btn.addEventListener("click", () => applyTmdbMatch(item));
          li.appendChild(btn);
          rematchResults.appendChild(li);
        });
      } catch (err) {
        if (err && err.name === "AbortError") return;
        rematchResults.innerHTML = "";
        rematchStatus.textContent = "Network error searching TMDB.";
      }
    }

    if (rematchToggle && rematchPanel) {
      rematchToggle.addEventListener("click", () => {
        const willOpen = rematchPanel.hidden;
        rematchPanel.hidden = !willOpen;
        rematchToggle.setAttribute("aria-expanded", String(willOpen));
        if (willOpen && rematchInput) {
          if (!rematchInput.value.trim() && titleInput && titleInput.value.trim()) {
            rematchInput.value = titleInput.value.trim().split(",")[0].trim();
          }
          rematchInput.focus();
          if (rematchInput.value.trim().length >= 2) {
            runTmdbSearch(rematchInput.value.trim());
          }
        }
      });
    }

    if (rematchInput) {
      rematchInput.addEventListener("input", () => {
        window.clearTimeout(searchTimer);
        const q = rematchInput.value.trim();
        searchTimer = window.setTimeout(() => runTmdbSearch(q), 260);
      });
      rematchInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          window.clearTimeout(searchTimer);
          runTmdbSearch(rematchInput.value.trim());
        }
      });
    }

    if (matchRevertBtn) {
      matchRevertBtn.addEventListener("click", () => {
        if (tmdbIdInput) tmdbIdInput.value = "";
        if (posterUrlInput) posterUrlInput.value = "";
        if (seasonPosterInput) seasonPosterInput.value = "";
        if (refreshTmdbInput) refreshTmdbInput.value = "0";
        if (matchBar) matchBar.hidden = true;
        clearSeasonPicker();
        setPosterPreview(originalPoster);
        syncPreview();
      });
    }

    // ── Safe Two-Step Remove ──
    if (removeTrigger && removeConfirmBox) {
      removeTrigger.addEventListener("click", () => {
        removeTrigger.hidden = true;
        removeConfirmBox.hidden = false;
        if (removeCancelBtn) removeCancelBtn.focus();
      });
    }
    if (removeCancelBtn && removeTrigger && removeConfirmBox) {
      removeCancelBtn.addEventListener("click", () => {
        removeConfirmBox.hidden = true;
        removeTrigger.hidden = false;
        removeTrigger.focus();
      });
    }

    setPosterPreview(originalPoster);
    syncPreview();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
