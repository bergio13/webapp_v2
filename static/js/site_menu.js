(() => {
  const menu = document.getElementById('site-menu');
  const openButton = document.getElementById('site-menu-open');
  const closeButton = document.getElementById('site-menu-close');
  const scrollArea = menu.querySelector('.site-menu-scroll');

  openButton.addEventListener('click', () => {
    menu.showModal();
    scrollArea.scrollTop = 0;
    openButton.setAttribute('aria-expanded', 'true');
  });

  closeButton.addEventListener('click', () => menu.close());

  menu.addEventListener('close', () => {
    if (menu.open) return;
    openButton.setAttribute('aria-expanded', 'false');
    openButton.focus({ preventScroll: true });
  });

  window.addEventListener('pageshow', event => {
    if (event.persisted && menu.open) menu.close();
  });

  openButton.disabled = false;
})();
