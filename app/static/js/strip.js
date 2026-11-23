// Front-page strip: drifts sideways on its own, stops when touched (then it can be swiped), and loads more
// photos as it nears the end. A first tap on a photo names its album; a second tap (or the link) opens it.
const strip = document.getElementById("strip");
const caption = document.getElementById("strip-caption");

if (strip) {
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const SPEED = 40;       // pixels per second
  const RESUME_MS = 3000; // idle time after a touch before drifting again
  let pos = strip.scrollLeft, last = 0, resumeAt = 0, loading = false, selected = null;
  let next = Number(strip.dataset.next);

  const pause = () => { resumeAt = performance.now() + RESUME_MS; pos = strip.scrollLeft; };
  for (const ev of ["pointerdown", "touchstart", "wheel", "keydown", "focusin"]) {
    strip.addEventListener(ev, pause, { passive: true });
  }
  strip.addEventListener("scroll", () => { if (performance.now() < resumeAt) pos = strip.scrollLeft; }, { passive: true });
  strip.addEventListener("pointerenter", (e) => { if (e.pointerType === "mouse") resumeAt = Infinity; });
  strip.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") pause(); });

  const tileFor = (t) => {
    const a = document.createElement("a");
    a.className = "strip-tile";
    a.href = t.href;
    a.dataset.top = t.top;
    a.dataset.album = t.album;
    a.style.setProperty("--ar", (t.w / t.h).toFixed(4));
    a.style.backgroundImage = `url('${t.placeholder}')`;
    const img = new Image();
    img.src = t.src; img.width = t.w; img.height = t.h; img.alt = ""; img.loading = "lazy"; img.draggable = false;
    a.append(img);
    return a;
  };

  const more = async () => {
    if (loading) return;
    loading = true;
    try {
      const r = await fetch(`${strip.dataset.url}?seed=${strip.dataset.seed}&offset=${next}`);
      if (r.ok) {
        const { tiles } = await r.json();
        strip.append(...tiles.map(tileFor));
        next += tiles.length;
      }
    } catch { /* offline: try again on the next frame that needs more */ }
    loading = false;
  };

  const frame = (now) => {
    const dt = Math.min(0.1, (now - last) / 1000);
    last = now;
    if (strip.scrollWidth - strip.scrollLeft - strip.clientWidth < strip.clientWidth * 1.5) more();
    if (!reduced && !document.hidden && now >= resumeAt) {
      pos += SPEED * dt;
      strip.scrollLeft = pos;
    }
    requestAnimationFrame(frame);
  };
  requestAnimationFrame((t) => { last = t; frame(t); });

  // First tap: stop and name the album. Tapping the same photo again follows its link.
  strip.addEventListener("click", (e) => {
    const tile = e.target.closest(".strip-tile");
    if (!tile) return;
    if (tile !== selected) {
      e.preventDefault();
      selected?.classList.remove("is-selected");
      selected = tile;
      tile.classList.add("is-selected");
      caption.querySelector("span").textContent = tile.dataset.album;
      caption.querySelector("a").href = tile.dataset.top;
      caption.hidden = false;
      resumeAt = performance.now() + RESUME_MS * 2;  // stays still a while longer so the caption can be read
    }
  });
}
