(function () {
  const canvas = document.getElementById('hero-particles');
  if (!canvas) return;
  let ctx;
  try { ctx = canvas.getContext('2d'); } catch (_) { return; }
  if (!ctx) return;

  const colors = ['#4FD1C5', '#63B3ED', '#7F9CF5', '#A3BFFA', '#319795'];
  const fieldScale = 0.175;
  const curvature = 3;
  const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
  const frameTime = 1000 / 30;
  let width = 0, height = 0, particles = [];
  let frame = null, lastFrame = 0, visible = true;

  function reset(particle) {
    particle.x = Math.random() * width;
    particle.y = Math.random() * height;
    particle.trail = [];
    particle.life = 5 + Math.random() * 8;
  }

  function step(seconds) {
    particles.forEach(particle => {
      particle.life -= seconds;
      if (particle.life <= 0 || particle.x < -30 || particle.x > width + 30 ||
          particle.y < -30 || particle.y > height + 30) reset(particle);
      // Match the landing page's small-cell flow field and tight curves.
      const angle = (Math.cos(Math.floor(particle.x / 6) * fieldScale) +
        Math.sin(Math.floor(particle.y / 6) * fieldScale)) * curvature;
      particle.x += Math.cos(angle) * particle.speed * seconds;
      particle.y += Math.sin(angle) * particle.speed * seconds;
      particle.trail.push([particle.x, particle.y]);
      if (particle.trail.length > particle.trailLength) particle.trail.shift();
    });
  }

  function draw() {
    ctx.clearRect(0, 0, width, height);
    ctx.lineWidth = 1;
    ctx.globalAlpha = 1;
    colors.forEach((color, index) => {
      ctx.strokeStyle = color;
      ctx.beginPath();
      particles.forEach(particle => {
        if (particle.color !== index || particle.trail.length < 2) return;
        ctx.moveTo(...particle.trail[0]);
        particle.trail.slice(1).forEach(point => ctx.lineTo(...point));
      });
      ctx.stroke();
    });
    ctx.globalAlpha = 0.8;
    particles.forEach(particle => {
      ctx.fillStyle = colors[particle.color];
      ctx.fillRect(particle.x, particle.y, 1.5, 1.5);
    });
  }

  function stop() {
    if (frame !== null) cancelAnimationFrame(frame);
    frame = null;
  }

  function tick(now) {
    if (frame === null) return;
    const elapsed = now - lastFrame;
    if (elapsed >= frameTime) {
      step(Math.min(elapsed / 1000, 0.05));
      draw();
      lastFrame = now - (elapsed % frameTime);
    }
    frame = requestAnimationFrame(tick);
  }

  function updateState() {
    if (document.hidden || !visible || motion.matches || !width || !height) {
      stop();
      if (motion.matches && !document.hidden && visible) draw();
    } else if (frame === null) {
      lastFrame = performance.now();
      frame = requestAnimationFrame(tick);
    }
  }

  function resize() {
    const bounds = canvas.parentElement.getBoundingClientRect();
    width = Math.round(bounds.width);
    height = Math.round(bounds.height);
    const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const cap = window.matchMedia('(max-width: 600px)').matches ? 140 : 450;
    const count = Math.min(cap, Math.max(80, Math.round(width * height / 1200)));
    particles = Array.from({ length: count }, (_, index) => {
      const particle = { color: index % colors.length, speed: 24 + Math.random() * 24, trailLength: 22 + Math.floor(Math.random() * 60) };
      reset(particle);
      return particle;
    });
    // Seed visible trails so reduced motion and the first paint are never blank.
    for (let i = 0; i < 90; i++) step(1 / 30);
    draw();
    updateState();
  }

  if ('ResizeObserver' in window) new ResizeObserver(resize).observe(canvas.parentElement);
  else window.addEventListener('resize', resize);
  if ('IntersectionObserver' in window) {
    new IntersectionObserver(entries => {
      visible = entries[0].isIntersecting;
      updateState();
    }, { threshold: 0.01 }).observe(canvas);
  }
  document.addEventListener('visibilitychange', updateState);
  if (motion.addEventListener) motion.addEventListener('change', updateState);
  else motion.addListener(updateState);
  resize();
})();
