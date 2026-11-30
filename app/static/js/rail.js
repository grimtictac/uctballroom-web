// A position rail for an album: a thin bar down the right edge showing where you are in the page, and a counter ("47 / 212")
// for the photo at the top of the screen. It shows while you scroll and for a moment after. On a phone it only shows; with a
// mouse you can also drag it, or click it, to jump.
const rail = document.getElementById("rail");
const grid = document.getElementById("grid");

if (rail && grid) {
  const thumb = rail.querySelector(".rail-thumb");
  const count = rail.querySelector(".rail-count");
  const total = Number(rail.dataset.total) || 0;
  const header = document.querySelector(".site-header");
  const doc = document.documentElement;
  let hideTimer = 0, frame = 0, dragging = false;

  const headerHeight = () => (header ? header.offsetHeight : 0);
  const maxScroll = () => Math.max(0, doc.scrollHeight - window.innerHeight);

  // The first photo that is not hidden above the top of the screen (tiles are in page order, so a binary search will do).
  const topPhoto = () => {
    const tiles = grid.querySelectorAll("a.tile");
    const edge = headerHeight() + 1;
    let lo = 0, hi = tiles.length - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (tiles[mid].getBoundingClientRect().bottom > edge) hi = mid; else lo = mid + 1;
    }
    return lo;
  };

  const update = () => {
    frame = 0;
    const max = maxScroll();
    rail.hidden = max < 150; // nothing to show on a page that barely scrolls
    if (rail.hidden) return;
    const top = headerHeight() + 8;
    rail.style.top = `${top}px`;
    const trackHeight = window.innerHeight - top - 12;
    const thumbHeight = Math.max(32, Math.min(trackHeight, trackHeight * (window.innerHeight / doc.scrollHeight)));
    const fraction = Math.min(1, Math.max(0, window.scrollY / max));
    thumb.style.height = `${thumbHeight}px`;
    thumb.style.transform = `translateY(${fraction * (trackHeight - thumbHeight)}px)`;
    const atEnd = max - window.scrollY < 2;
    const shown = atEnd ? total : Math.min(total, topPhoto() + 1);
    count.textContent = total ? `${shown} / ${total}` : "";
  };
  const schedule = () => { if (!frame) frame = requestAnimationFrame(update); };

  const wake = () => {
    rail.classList.add("is-active");
    clearTimeout(hideTimer);
    if (!dragging) hideTimer = setTimeout(() => rail.classList.remove("is-active"), 1200);
  };

  window.addEventListener("scroll", () => { schedule(); wake(); }, { passive: true });
  window.addEventListener("resize", schedule);
  document.addEventListener("htmx:afterSettle", schedule); // the rest of the album has arrived: the page got longer
  document.addEventListener("zoom-changed", schedule); // the photos changed size: so did the page
  window.addEventListener("load", schedule);
  update();

  // A mouse can drag the rail, or click anywhere on it, to jump. (A finger only watches: it is too close to the screen
  // edge, where Android's Back gesture lives.)
  const jump = (e) => {
    const box = rail.getBoundingClientRect();
    const thumbHeight = thumb.offsetHeight;
    const fraction = (e.clientY - box.top - thumbHeight / 2) / Math.max(1, box.height - thumbHeight);
    window.scrollTo({ top: Math.min(1, Math.max(0, fraction)) * maxScroll(), behavior: "instant" }); // not the page's smooth scroll: it would trail the mouse
  };
  rail.addEventListener("pointerdown", (e) => {
    if (e.pointerType !== "mouse" || e.button !== 0) return;
    dragging = true;
    rail.classList.add("is-dragging");
    rail.setPointerCapture(e.pointerId);
    jump(e);
    wake();
    e.preventDefault();
  });
  rail.addEventListener("pointermove", (e) => { if (dragging) jump(e); });
  const stop = () => { dragging = false; rail.classList.remove("is-dragging"); wake(); };
  rail.addEventListener("pointerup", stop);
  rail.addEventListener("pointercancel", stop);
}
