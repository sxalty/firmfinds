// The dotted bands each page opens with (2026-11-18: "turn it slightly 3D, so the area
// near your cursor does something cool"). The dots are drawn here instead of by the style
// sheet, and a lens follows the cursor: dots under it swell, brighten and spread out, like
// a dome seen through the monocle's glass, and the whole grid drifts a little against the
// cursor for depth. Still for anyone who asks for less motion (their device's setting or
// Settings → Motion) and on touch screens; it draws only while something moves.

(() => {
  const SPACING = 22; // px between dots, as the style sheet's grid had
  const DOT = 1.3; // a dot's radius
  const LENS = 150; // the lens's radius
  const PUSH = 12; // how far the lens spreads the dots halfway out, as a magnifier bends them
  const GROW = 2.4; // how much bigger a dot under the middle of the lens gets
  const GLOW = 0.16; // the brass light under the lens, at its middle
  const DRIFT = 6; // how far the grid drifts against the cursor

  const root = document.documentElement;
  const deviceStill = window.matchMedia("(prefers-reduced-motion: reduce)");
  const finePointer = window.matchMedia("(hover: hover) and (pointer: fine)");
  const moving = () =>
    !deviceStill.matches && root.dataset.motion !== "reduce" && finePointer.matches;

  for (const band of document.querySelectorAll(".page-band")) dotBand(band);
  // For a band added after the page loaded, such as the dashboard's.
  window.dotBand = dotBand;

  function dotBand(band) {
    if (band.classList.contains("dots-drawn")) return;
    const canvas = document.createElement("canvas");
    canvas.className = "band-dots";
    canvas.setAttribute("aria-hidden", "true");
    band.prepend(canvas);
    band.classList.add("dots-drawn");
    const context = canvas.getContext("2d");
    let width = 0;
    let height = 0;
    let color = "";
    let glow = "";
    let target = null; // the cursor in the band, or null once it leaves
    const lens = { x: 0, y: 0, strength: 0, driftX: 0, driftY: 0 };
    let frame = 0;

    function readColor() {
      if (!band.isConnected) return; // a band that was taken away, such as a closed dashboard
      const style = getComputedStyle(band);
      color = style.getPropertyValue("--landing-dot").trim();
      glow = style.getPropertyValue("--gold").trim();
      draw();
    }

    function resize() {
      const box = band.getBoundingClientRect();
      width = box.width;
      height = box.height;
      const scale = window.devicePixelRatio || 1;
      canvas.width = Math.round(width * scale);
      canvas.height = Math.round(height * scale);
      context.setTransform(scale, 0, 0, scale, 0, 0);
      draw();
    }

    function draw() {
      if (!width || !height) return;
      context.clearRect(0, 0, width, height);
      if (lens.strength > 0.01 && glow) {
        const light = context.createRadialGradient(lens.x, lens.y, 0, lens.x, lens.y, LENS);
        light.addColorStop(0, glow);
        light.addColorStop(1, "transparent");
        context.globalAlpha = GLOW * lens.strength;
        context.fillStyle = light;
        context.fillRect(lens.x - LENS, lens.y - LENS, LENS * 2, LENS * 2);
      }
      context.fillStyle = color;
      const left = ((width / 2) % SPACING) + lens.driftX; // centered, like the old grid
      const fadeFrom = height * 0.4; // dots fade out toward the band's bottom edge
      for (let y = SPACING / 2 + lens.driftY; y < height; y += SPACING) {
        const fade = y < fadeFrom ? 1 : 1 - (y - fadeFrom) / (height - fadeFrom);
        if (fade <= 0) break;
        for (let x = left - SPACING; x < width + SPACING; x += SPACING) {
          let dotX = x;
          let dotY = y;
          let radius = DOT;
          let alpha = fade;
          if (lens.strength > 0.01) {
            const dx = x - lens.x;
            const dy = y - lens.y;
            const distance = Math.hypot(dx, dy);
            if (distance < LENS) {
              const out = distance / LENS; // 0 in the middle, 1 at the rim
              const nearness = (1 - out) ** 2 * lens.strength;
              const spread = 4 * out * (1 - out) * PUSH * lens.strength;
              if (distance > 0.5) {
                dotX += (dx / distance) * spread;
                dotY += (dy / distance) * spread;
              }
              radius = DOT * (1 + GROW * nearness);
              alpha = Math.min(1, fade * (1 + 3.2 * nearness));
            }
          }
          context.globalAlpha = alpha;
          context.beginPath();
          context.arc(dotX, dotY, radius, 0, Math.PI * 2);
          context.fill();
        }
      }
      context.globalAlpha = 1;
    }

    // Eases the lens toward the cursor (or away, once it leaves) and stops when settled.
    function step() {
      frame = 0;
      const goal = target ?? { x: lens.x, y: lens.y };
      const strengthGoal = target ? 1 : 0;
      const driftGoalX = target ? ((width / 2 - goal.x) / width) * DRIFT : 0;
      const driftGoalY = target ? ((height / 2 - goal.y) / height) * DRIFT : 0;
      lens.x += (goal.x - lens.x) * 0.22;
      lens.y += (goal.y - lens.y) * 0.22;
      lens.strength += (strengthGoal - lens.strength) * 0.12;
      lens.driftX += (driftGoalX - lens.driftX) * 0.1;
      lens.driftY += (driftGoalY - lens.driftY) * 0.1;
      draw();
      const settled =
        Math.abs(goal.x - lens.x) < 0.3 &&
        Math.abs(goal.y - lens.y) < 0.3 &&
        Math.abs(strengthGoal - lens.strength) < 0.01 &&
        Math.abs(driftGoalX - lens.driftX) < 0.05 &&
        Math.abs(driftGoalY - lens.driftY) < 0.05;
      if (!settled) frame = requestAnimationFrame(step);
    }

    function follow(event) {
      if (!moving()) return;
      const box = band.getBoundingClientRect();
      if (!target && lens.strength < 0.01) {
        lens.x = event.clientX - box.left; // the lens appears where the cursor enters
        lens.y = event.clientY - box.top;
      }
      target = { x: event.clientX - box.left, y: event.clientY - box.top };
      frame ||= requestAnimationFrame(step);
    }

    band.addEventListener("pointermove", follow);
    band.addEventListener("pointerleave", () => {
      target = null;
      frame ||= requestAnimationFrame(step);
    });
    new ResizeObserver(resize).observe(band);
    // The dots' color follows the theme, chosen or the device's. Only the attributes that
    // set colors: app.js rewrites a style value on the root as the page scrolls, and each
    // change redrew every dot (audit, 2026-11-20).
    new MutationObserver(readColor).observe(root, {
      attributes: true,
      attributeFilter: ["data-theme", "data-contrast"],
    });
    window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", readColor);
    readColor();
    resize();
  }
})();
