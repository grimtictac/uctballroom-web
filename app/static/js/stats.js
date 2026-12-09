// Anonymous counts (#102; app/stats.py): which photos are opened in the viewer, and how far down the album the visitor got. One tiny
// beacon, sent when they leave or switch away; nothing identifies them and nothing is sent while they scroll.
const grid = document.getElementById("grid");
const page = grid?.dataset.stats;

if (grid && page) {
  const OPEN_MS = 700; // a photo counts as opened once it has stayed in the viewer this long (a flick past does not)
  const MAX_OPENED = 100;
  const seen = new WeakSet();
  const opened = new Set();     // photos opened and not yet sent
  let furthest = null;          // the last tile, in page order, that has been on screen
  let depthSent = false;        // how far they got is sent once per page load
  let timer = 0;

  const io = new IntersectionObserver((entries) => {
    for (const e of entries) {
      if (e.isIntersecting && (!furthest || furthest.compareDocumentPosition(e.target) & Node.DOCUMENT_POSITION_FOLLOWING)) furthest = e.target;
    }
  });
  const observeNew = () => {
    for (const tile of grid.querySelectorAll("a.tile")) if (!seen.has(tile)) { seen.add(tile); io.observe(tile); }
  };
  observeNew();
  document.addEventListener("htmx:afterSettle", () => ("requestIdleCallback" in window ? requestIdleCallback(observeNew) : setTimeout(observeNew, 200)));

  document.addEventListener("viewer:photo", (e) => {
    clearTimeout(timer);
    const id = e.detail.id;
    timer = setTimeout(() => { if (opened.size < MAX_OPENED) opened.add(id); }, OPEN_MS);
  });

  const send = () => {
    clearTimeout(timer);
    const reached = !depthSent && furthest ? [...grid.querySelectorAll("a.tile")].indexOf(furthest) + 1 : 0;
    if (!reached && !opened.size) return;
    const body = new FormData();
    body.append("data", JSON.stringify({ page, reached, opened: [...opened] }));
    if (reached) depthSent = true;
    opened.clear();
    if (!(navigator.sendBeacon && navigator.sendBeacon("/stats", body))) {
      fetch("/stats", { method: "POST", body, keepalive: true }).catch(() => {});
    }
  };
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") send(); });
  window.addEventListener("pagehide", send); // Safari: more reliable than visibilitychange when leaving the page
}
