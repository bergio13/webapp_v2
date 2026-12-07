const libraryPosterPlaceholder = "https://placehold.co/500x750/0f172a/7eb5c4?text=No+Poster";

function libraryPosterUrl(poster) {
  if (poster) {
    try {
      const url = new URL(poster, window.location.href);
      if (url.protocol === "https:" || url.protocol === "http:") return url.href;
    } catch {
      // Use the placeholder when the saved poster URL is invalid.
    }
  }
  return libraryPosterPlaceholder;
}

const libraryWatchMonths = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function formatLibraryWatchDate(watchedDate) {
  const date = new Date(watchedDate);
  return Number.isNaN(date.getTime())
    ? watchedDate
    : `${libraryWatchMonths[date.getUTCMonth()]} ${date.getUTCFullYear()}`;
}

function setupLibraryEntryMenu(panel, entryMenu) {
  let entryActions;

  panel.addEventListener("click", (event) => {
    const button = event.target.closest("[data-entry-actions]");
    if (!button) return;
    if (entryActions !== button) closeEntryMenu();
    entryActions = button;
    positionEntryMenu();
  });

  function positionEntryMenu() {
    const rect = entryActions.getBoundingClientRect();
    if (rect.bottom <= 0 || rect.top >= window.innerHeight ||
        rect.right <= 0 || rect.left >= window.innerWidth) {
      closeEntryMenu();
      return;
    }
    entryMenu.style.setProperty("--entry-menu-right", (window.innerWidth - rect.right) + "px");
    const opensBelow = rect.top < 56;
    entryMenu.style.top = opensBelow ? (rect.bottom + 4) + "px" : "";
    entryMenu.style.bottom = opensBelow ? "" : (window.innerHeight - rect.top + 4) + "px";
  }

  function closeEntryMenu() {
    if (entryMenu.matches(":popover-open")) entryMenu.hidePopover();
  }
  function repositionOpenEntryMenu() {
    if (entryMenu.matches(":popover-open")) positionEntryMenu();
  }
  document.addEventListener("scroll", repositionOpenEntryMenu, true);
  window.addEventListener("resize", repositionOpenEntryMenu);

  return {close: closeEntryMenu, activeTrigger: () => entryActions};
}
