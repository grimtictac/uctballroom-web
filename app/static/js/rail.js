// A position rail for an album: a thin bar down the right edge showing where you are in the page, and a counter ("47 / 212")
// for the photo at the top of the screen. It shows while you scroll and for a moment after. With a mouse you can drag it, or
// click it, to jump. With a finger you can drag the handle (the thumb and the counter beside it) while it is showing; a touch
// anywhere else scrolls the page as usual.
const rail = document.getElementById("rail");
const grid = document.getElementById("grid");

if (rail && grid) {
  const thumb = rail.querySelector(".rail-thumb");
  const count = rail.querySelector(".rail-count");
  const total = Number(rail.dataset.total) || 0;
  const header = document.querySelector(".site-header");
  const doc = document.documentElement;
  let hideTimer = 0, frame = 0, dragging = false, grab = 0;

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

  // A mouse can drag the rail, or click anywhere on it, to jump. A finger can only take hold of the handle (the CSS makes it
  // grabbable while it shows, and not on the screen edge itself, where Android's Back gesture lives), and keeps the spot it
  // grabbed: `grab` is how far the finger was from the middle of the thumb, so the page does not jump when it is touched.
  const jump = (e) => {
    const box = rail.getBoundingClientRect();
    const thumbHeight = thumb.offsetHeight;
    const fraction = (e.clientY - grab - box.top - thumbHeight / 2) / Math.max(1, box.height - thumbHeight);
    window.scrollTo({ top: Math.min(1, Math.max(0, fraction)) * maxScroll(), behavior: "instant" }); // not the page's smooth scroll: it would trail the mouse
  };
  rail.addEventListener("pointerdown", (e) => {
    const touch = e.pointerType !== "mouse";
    if (touch ? !e.target.closest(".rail-thumb") : e.button !== 0) return;
    dragging = true;
    grab = 0;
    if (touch) {
      const box = thumb.getBoundingClientRect();
      grab = e.clientY - (box.top + box.height / 2);
    }
    rail.classList.add("is-dragging");
    rail.setPointerCapture(e.pointerId);
    if (!touch) jump(e);
    wake();
    e.preventDefault();
  });
  rail.addEventListener("pointermove", (e) => { if (dragging) jump(e); });
  const stop = () => { dragging = false; rail.classList.remove("is-dragging"); wake(); };
  rail.addEventListener("pointerup", stop);
  rail.addEventListener("pointercancel", stop);
}

// The "Albums" pill below the site header stays put as you scroll (css: .eyebrow--float); it needs to know how tall the sticky header is.
const header = document.querySelector(".site-header");
if (header) {
  const measure = () => document.documentElement.style.setProperty("--header-h", `${header.offsetHeight}px`);
  measure();
  addEventListener("resize", measure);
}
