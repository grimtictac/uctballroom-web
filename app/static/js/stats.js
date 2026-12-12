// Anonymous counts (#102; app/stats.py). Three small beacons, each sent at the moment it happens (nothing waits for the visitor to
// leave): the album page opened, a photo opened in the viewer, and the "That's all N photos" notice coming on screen. Nothing
// identifies the visitor and nothing is sent while they scroll.
const grid = document.getElementById("grid");
const page = grid?.dataset.stats;

if (grid && page) {
  const OPEN_MS = 700; // a photo counts as opened once it has stayed in the viewer this long (a flick past does not)
  const opened = new Set(); // photos already sent in this visit: each is sent once
  let timer = 0;
  let endSent = false;

  const device = innerWidth < 768 ? "phone" : "desktop"; // from the screen width; sent with every beacon for the click log
  const send = (what) => {
    const body = new FormData();
    body.append("data", JSON.stringify({ page, device, ...what }));
    if (!(navigator.sendBeacon && navigator.sendBeacon("/stats", body))) {
      fetch("/stats", { method: "POST", body, keepalive: true }).catch(() => {});
    }
  };

  send({ visit: true });

  document.addEventListener("viewer:photo", (e) => {
    clearTimeout(timer);
    const id = e.detail.id;
    if (opened.has(id)) return;
    timer = setTimeout(() => { opened.add(id); send({ opened: [id] }); }, OPEN_MS);
  });

  document.addEventListener("viewer:closing", () => clearTimeout(timer)); // closed within a moment: not an open

  // The end-of-album notice (`data-album-end`, gallery/_sentinel.html) appears once the last photos have loaded. It counts when it
  // is on screen, not merely in the page: the rest of the album is fetched in the background right after the page loads.
  const io = new IntersectionObserver((entries) => {
    if (!endSent && entries.some((e) => e.isIntersecting)) { endSent = true; io.disconnect(); send({ end: true }); }
  });
  const watchEnd = () => { const el = document.querySelector("[data-album-end]"); if (el && !endSent) io.observe(el); };
  watchEnd();
  document.addEventListener("htmx:afterSettle", watchEnd);
}
