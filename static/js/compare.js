/**
 * compare.js — Interactive controller for Kineto's Compare Taste page.
 * Handles accessible tablist navigation, shared-title filtering/search/sorting,
 * SVG sync-ring entrance, and inline Shared Watchlist additions from Blindspots.
 */
(function () {
  "use strict";

  function initTabs() {
    const tablist = document.querySelector(".compare-tabs");
    if (!tablist) return;
    const tabs = Array.from(tablist.querySelectorAll('[role="tab"]'));
    const panels = tabs
      .map((t) => document.getElementById(t.getAttribute("aria-controls")))
      .filter(Boolean);

    function activate(targetTab, focusTab) {
      tabs.forEach((tab) => {
        const isTarget = tab === targetTab;
        tab.setAttribute("aria-selected", String(isTarget));
        tab.tabIndex = isTarget ? 0 : -1;
      });
      const targetId = targetTab.getAttribute("aria-controls");
      panels.forEach((panel) => {
        const isTarget = panel.id === targetId;
        panel.hidden = !isTarget;
        panel.classList.toggle("is-active", isTarget);
      });
      if (focusTab) targetTab.focus();
    }

    tabs.forEach((tab, idx) => {
      tab.addEventListener("click", () => activate(tab, false));
      tab.addEventListener("keydown", (e) => {
        if (e.key === "ArrowRight") {
          e.preventDefault();
          activate(tabs[(idx + 1) % tabs.length], true);
        } else if (e.key === "ArrowLeft") {
          e.preventDefault();
          activate(tabs[(idx - 1 + tabs.length) % tabs.length], true);
        } else if (e.key === "Home") {
          e.preventDefault();
          activate(tabs[0], true);
        } else if (e.key === "End") {
          e.preventDefault();
          activate(tabs[tabs.length - 1], true);
        }
      });
    });
  }

  function initSharedFiltersAndSort() {
    const list = document.getElementById("compare-movie-list");
    if (!list) return;

    const chips = Array.from(document.querySelectorAll(".compare-chip"));
    const sortSelect = document.getElementById("compare-sort-select");
    const searchInput = document.getElementById("compare-search-input");
    const emptyMsg = document.getElementById("compare-filter-empty");
    let activeFilter = "all";

    function applyFilterAndSort() {
      const rows = Array.from(list.querySelectorAll(".compare-movie-row"));
      const query = (searchInput ? searchInput.value : "").trim().toLowerCase();
      const sortBy = sortSelect ? sortSelect.value : "closest";

      rows.sort((a, b) => {
        const diffA = Number(a.dataset.diff || 0);
        const diffB = Number(b.dataset.diff || 0);
        const sumA = Number(a.dataset.ratingSum || 0);
        const sumB = Number(b.dataset.ratingSum || 0);
        const yearA = Number(a.dataset.year || 0);
        const yearB = Number(b.dataset.year || 0);
        const titleA = (a.dataset.title || "").toLowerCase();
        const titleB = (b.dataset.title || "").toLowerCase();

        if (sortBy === "debate") {
          return diffB - diffA || sumB - sumA || titleA.localeCompare(titleB);
        }
        if (sortBy === "highest") {
          return sumB - sumA || diffA - diffB || titleA.localeCompare(titleB);
        }
        if (sortBy === "year") {
          return yearB - yearA || titleA.localeCompare(titleB);
        }
        // Default: closest first
        return diffA - diffB || sumB - sumA || titleA.localeCompare(titleB);
      });

      let visibleCount = 0;
      const frag = document.createDocumentFragment();
      rows.forEach((row) => {
        const type = row.dataset.filterType || "";
        const titleText = (row.dataset.title || "").toLowerCase();
        const directorText = (row.dataset.director || "").toLowerCase();
        const matchesFilter = activeFilter === "all" || type === activeFilter;
        const matchesQuery = !query || titleText.includes(query) || directorText.includes(query);
        const show = matchesFilter && matchesQuery;
        row.hidden = !show;
        if (show) visibleCount += 1;
        frag.appendChild(row);
      });
      list.appendChild(frag);

      if (emptyMsg) {
        emptyMsg.hidden = visibleCount > 0;
      }
    }

    chips.forEach((chip) => {
      chip.addEventListener("click", () => {
        chips.forEach((c) => {
          c.classList.remove("is-active");
          c.setAttribute("aria-pressed", "false");
        });
        chip.classList.add("is-active");
        chip.setAttribute("aria-pressed", "true");
        activeFilter = chip.dataset.filter || "all";
        applyFilterAndSort();
      });
    });

    if (sortSelect) {
      sortSelect.addEventListener("change", applyFilterAndSort);
    }
    if (searchInput) {
      searchInput.addEventListener("input", applyFilterAndSort);
    }
  }

  function initRingAnimation() {
    const ring = document.querySelector(".compare-ring-fill");
    if (!ring) return;
    const targetOffset = ring.getAttribute("data-target-offset");
    if (!targetOffset) return;
    const reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduced) {
      ring.style.strokeDashoffset = targetOffset;
      return;
    }
    requestAnimationFrame(() => {
      ring.style.strokeDashoffset = targetOffset;
    });
  }

  function initBlindspotWatchlistButtons() {
    const buttons = document.querySelectorAll(".compare-watchlist-btn");
    buttons.forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.preventDefault();
        e.stopPropagation();
        if (btn.disabled || btn.classList.contains("is-added")) return;

        const originalHtml = btn.innerHTML;
        btn.disabled = true;
        btn.textContent = "Adding...";

        try {
          const csrfMeta = document.querySelector('meta[name="csrf-token"]');
          const csrfToken = csrfMeta ? csrfMeta.getAttribute("content") || "" : "";
          const headers = { "Content-Type": "application/json" };
          if (csrfToken) headers["X-CSRFToken"] = csrfToken;

          const res = await fetch("/api/watchlist/add_ajax", {
            method: "POST",
            headers,
            body: JSON.stringify({
              title: btn.dataset.title || "",
              director: btn.dataset.director || "",
              year: btn.dataset.year || "",
              media_type: btn.dataset.tv === "1" ? "tv" : "movie",
              poster: btn.dataset.poster || "",
              friend_id: btn.dataset.friendId || "",
            }),
          });
          const payload = await res.json().catch(() => ({}));
          if (!res.ok || !payload.success) {
            throw new Error(payload.error || "Request failed");
          }
          btn.classList.add("is-added");
          btn.innerHTML = '<i class="fa-solid fa-check" aria-hidden="true"></i><span>In shared watchlist</span>';
        } catch (_err) {
          btn.disabled = false;
          btn.innerHTML = originalHtml;
        }
      });
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    initTabs();
    initSharedFiltersAndSort();
    initRingAnimation();
    initBlindspotWatchlistButtons();
  });
})();
