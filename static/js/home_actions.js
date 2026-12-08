function confirmDeletion(movieName) {
  return confirm(`Are you sure you want to remove "${movieName}"?`);
}

function getCsrfToken() {
  const meta = document.querySelector('meta[name="csrf-token"]');
  if (meta && meta.content) return meta.content;
  const input = document.querySelector('input[name="csrf_token"]');
  if (input && input.value) return input.value;
  const el = document.getElementById("csrf_token");
  if (el && el.value) return el.value;
  return '';
}

function handleDelete(btn) {
  let movieId = btn.getAttribute('data-id');
  const movieName = btn.getAttribute('data-movie');
  const csrfToken = btn.getAttribute('data-csrf') || getCsrfToken();
  if (!isNaN(movieId)) movieId = parseInt(movieId, 10);
  const popover = btn.closest('.movie-actions-popover');
  if (popover) popover.hidePopover();
  return deleteMovie(btn, movieId, movieName, csrfToken);
}

async function deleteMovie(btn, movieId, movieName, csrfToken) {
  if (btn.disabled || !confirmDeletion(movieName)) return;
  btn.disabled = true;

  const token = csrfToken || getCsrfToken();

  try {
    const response = await fetch('/remove_movie', {
      method: 'POST',
      redirect: 'error',
      headers: {
        'Content-Type': 'application/json',
        'Accept': 'application/json',
        'X-CSRFToken': token
      },
      body: JSON.stringify({ movie_id: movieId })
    });

    if (response.ok) {
      window.location.reload();
      return;
    } else {
      const errData = await response.json().catch(() => ({}));
      alert(errData.message || 'Failed to delete movie.');
    }
  } catch (e) {
    console.error(e);
    alert('Error deleting movie.');
  }
  btn.disabled = false;
}

let sortDirection = 1;
function sortTable(columnIndex, isNumeric = false) {
  const table = document.getElementById("table-home");
  const tbody = table.tBodies[0];
  const rows = Array.from(tbody.querySelectorAll("tr"));

  // Ignore empty message row
  if (rows.length === 0 || rows[0].cells.length <= 1) return;

  sortDirection = sortDirection * -1;

  rows.sort((a, b) => {
    const aText = a.cells[columnIndex].dataset.sortValue ?? a.cells[columnIndex].innerText.trim();
    const bText = b.cells[columnIndex].dataset.sortValue ?? b.cells[columnIndex].innerText.trim();

    if (isNumeric) {
      const value = text => {
        const number = Number.parseFloat(text);
        if (columnIndex !== 5) return Number.isFinite(number) ? number : 0;
        const level = number > 5 ? Math.ceil(Math.trunc(number) / 2) : Math.trunc(number);
        return Math.max(1, Math.min(5, level || 3));
      };
      return (value(aText) - value(bText)) * sortDirection;
    }
    return aText.localeCompare(bText) * sortDirection;
  });

  rows.forEach(row => tbody.appendChild(row));
}

// Native auto popovers keep menus above the table scroll area.
document.querySelectorAll('.movie-actions-trigger').forEach(trigger => {
  const popover = document.getElementById(trigger.getAttribute('popovertarget'));
  popover.addEventListener('beforetoggle', event => {
    if (event.newState !== 'open') return;
    const bounds = trigger.getBoundingClientRect();
    popover.style.left = `${Math.max(8, Math.min(bounds.right - 160, window.innerWidth - 168))}px`;
    popover.style.top = `${bounds.bottom + 8}px`;
    popover.style.bottom = 'auto';
    if (bounds.bottom + 120 > window.innerHeight) {
      popover.style.top = 'auto';
      popover.style.bottom = `${window.innerHeight - bounds.top + 8}px`;
    }
  });
  popover.addEventListener('toggle', event => {
    trigger.setAttribute('aria-expanded', String(event.newState === 'open'));
    if (event.newState === 'open') popover.querySelector('button').focus({ preventScroll: true });
  });
  popover.addEventListener('keydown', event => {
    if (event.key === 'Escape') {
      event.preventDefault();
      popover.hidePopover();
      trigger.focus();
    }
  });
  popover.querySelector('.movie-action-remove').addEventListener('click', () => trigger.focus());
});

function closeMovieActions() {
  document.querySelectorAll('.movie-actions-popover:popover-open').forEach(menu => menu.hidePopover());
}
window.addEventListener('resize', closeMovieActions);
window.addEventListener('scroll', closeMovieActions, true);
