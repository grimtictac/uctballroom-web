// What a member looks at, for the admin's Journeys screen (#89; app/journeys.py). On an album (or Highlights) page, note how
// long each photo is on screen, how far down the member got, how long they stayed, and how long they spent in the photo
// viewer, then send ONE small summary when they leave. Nothing is sent while they scroll, and nothing blocks the page: the
// browser's IntersectionObserver reports photos entering and leaving the screen, and the only work done on scroll is writing
// down a timestamp.
const grid = document.getElementById("grid");
const page = grid?.dataset.journey;

if (grid && page) {
  const total = Number(grid.dataset.journeyTotal) || 0;
  const visit = (Math.random().toString(36).slice(2) + "000000").slice(0, 8); // one id per page load: its summaries belong together
  const MIN_DWELL = 300; // ms on screen before a photo counts as looked at (a flick past is not)
  const MIN_VIEWER = 500;
  const PAUSE_MS = 1500; // a gap this long between scrolls is a pause

  const dwell = new Map();   // photo id -> ms on screen so far (not counting the one running now)
  const since = new Map();   // photo id -> when it came on screen, while the page is visible and the viewer is closed
  const onScreen = new Set();
  const viewer = new Map();  // photo id -> ms in the viewer
  const seen = new WeakSet(); // tiles already observed
  let furthest = null;       // the last tile (in page order) that has been on screen
  let seconds = 0, pauses = 0, lastScroll = 0;
  let visibleSince = document.visibilityState === "visible" ? performance.now() : 0;
  let viewerId = 0, viewerSince = 0;

  const visible = () => document.visibilityState === "visible";
  const stop = (id, t) => {
    const s = since.get(id);
    if (s !== undefined) { dwell.set(id, (dwell.get(id) || 0) + (t - s)); since.delete(id); }
  };
  const startAll = (t) => { if (!viewerId) for (const id of onScreen) since.set(id, t); }; // the grid is hidden behind the viewer
  const stopAll = (t) => { for (const id of [...since.keys()]) stop(id, t); };
  const stopViewer = (t) => {
    if (viewerId && viewerSince) viewer.set(viewerId, (viewer.get(viewerId) || 0) + (t - viewerSince));
    viewerSince = 0;
  };

  const io = new IntersectionObserver((entries) => {
    const t = performance.now();
    for (const e of entries) {
      const id = Number(e.target.dataset.photoId);
      if (e.isIntersecting) {
        onScreen.add(id);
        if (!furthest || furthest.compareDocumentPosition(e.target) & Node.DOCUMENT_POSITION_FOLLOWING) furthest = e.target;
        if (visible() && !viewerId) since.set(id, t);
      } else {
        onScreen.delete(id);
        stop(id, t);
      }
    }
  }, { threshold: 0.5 });

  const observeNew = () => {
    for (const tile of grid.querySelectorAll("a.tile")) if (!seen.has(tile)) { seen.add(tile); io.observe(tile); }
  };
  observeNew(); // the photos at the top of the page: straight away, so the first look is counted
  document.addEventListener("htmx:afterSettle", () => ("requestIdleCallback" in window ? requestIdleCallback(observeNew) : setTimeout(observeNew, 200)));

  window.addEventListener("scroll", () => {
    const t = performance.now();
    if (lastScroll && t - lastScroll > PAUSE_MS && visible()) pauses++;
    lastScroll = t;
  }, { passive: true });

  document.addEventListener("viewer:photo", (e) => {
    const t = performance.now();
    stopViewer(t);
    if (!viewerId) stopAll(t);  // the grid is covered while the viewer is open
    viewerId = e.detail.id;
    viewerSince = visible() ? t : 0;
  });
  document.addEventListener("viewer:close", () => {
    const t = performance.now();
    stopViewer(t);
    viewerId = 0;
    startAll(t);
  });

  const send = () => {
    const t = performance.now();
    stopAll(t);
    stopViewer(t);
    if (visibleSince) seconds += t - visibleSince;
    visibleSince = 0;
    const list = (map, min) => [...map].filter(([, ms]) => ms >= min).map(([id, ms]) => [id, Math.round(ms)]).slice(0, 600);
    const dw = list(dwell, MIN_DWELL), vw = list(viewer, MIN_VIEWER), secs = Math.round(seconds / 1000);
    const tiles = furthest ? [...grid.querySelectorAll("a.tile")] : [];
    const summary = {
      page, visit, total, seconds: secs, pauses, width: window.innerWidth, zoom: grid.dataset.zoom, dwell: dw, viewer: vw,
      furthest: furthest ? Number(furthest.dataset.photoId) : null, reached: furthest ? tiles.indexOf(furthest) + 1 : 0,
    };
    dwell.clear(); viewer.clear(); seconds = 0; pauses = 0;
    if (!dw.length && !vw.length && secs < 2) return;
    const token = document.querySelector('meta[name="csrf-token"]')?.content ?? "";
    const body = new FormData();
    body.append("csrf", token);
    body.append("data", JSON.stringify(summary));
    if (!(navigator.sendBeacon && navigator.sendBeacon("/journey", body))) {
      fetch("/journey", { method: "POST", body, keepalive: true }).catch(() => {});
    }
  };

  document.addEventListener("visibilitychange", () => {
    if (!visible()) { send(); return; }
    const t = performance.now();
    visibleSince = t;
    startAll(t);
    if (viewerId) viewerSince = t;
  });
  window.addEventListener("pagehide", send); // Safari: more reliable than visibilitychange when leaving the page
}
