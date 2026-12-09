// PhotoSwipe lightbox for album grids: caption, download, share and deep links (#photo-<id>).
import PhotoSwipeLightbox from "../vendor/photoswipe/photoswipe-lightbox.esm.min.js";

const grid = document.getElementById("grid");

// Tell the album's paging marker that the page, with its first photos, has finished loading: it then fetches the rest of
// the album. (htmx's own "load" trigger fires as soon as the marker exists, before those photos have arrived.)
const topLoaded = () => document.dispatchEvent(new Event("album-ready"));
if (document.readyState === "complete") topLoaded();
else window.addEventListener("load", topLoaded, { once: true });

if (grid) {
  const lightbox = new PhotoSwipeLightbox({
    gallery: grid,
    children: "a.tile",
    bgOpacity: 0.96,
    pswpModule: () => import("../vendor/photoswipe/photoswipe.esm.min.js"),
    // A double-tap on a phone likes the photo, as on Instagram (it used to zoom; pinch and the zoom button still do).
    // It only ever likes: a double-tap on a photo you already like leaves the like alone. A mouse click is not a tap, so
    // click-to-zoom on desktop is untouched. Visitors without a likes store keep the old double-tap zoom.
    doubleTapAction: (point) => doubleTap(point),
    // A tap on the dark area around the photo closes the viewer (a mouse click there already does); a tap on the photo
    // itself still shows or hides the buttons, as PhotoSwipe's own "toggle-controls" would.
    tapAction: (point, e) => {
      const pswp = lightbox.pswp;
      if (e.target.closest(".pswp__img")) pswp.element.classList.toggle("pswp--ui-visible");
      else pswp.close();
    },
    // Tiles are appended by htmx as you scroll; children are looked up on each click.
  });

  const doubleTap = (point) => {
    const pswp = lightbox.pswp;
    const store = window.Alpine?.store("likes");
    if (!store) return pswp.currSlide?.toggleZoom(point);
    const id = Number(pswp.currSlide?.data.element?.dataset.photoId);
    if (!id) return;
    if (!store.has(id)) store.set([id], true); // the toast says "Liked"; an already-liked photo only pulses
    window.likePulse?.(pswp.element, point.x, point.y);
  };

  const HASH_RE = /^#photo-(\d+)$/;
  const tileData = (pswp) => pswp.currSlide?.data.element?.dataset ?? {};
  let pushed = false; // did we add a history entry when opening?
  let closingFromPop = false;

  const svg = (path) =>
    `<svg class="pswp__icn" viewBox="0 0 32 32" width="32" height="32" aria-hidden="true"><path d="${path}" fill="currentColor"/></svg>`;

  lightbox.on("uiRegister", () => {
    const ui = lightbox.pswp.ui;

    ui.registerElement({
      name: "caption",
      order: 9,
      isButton: false,
      appendTo: "root",
      onInit: (el, pswp) => {
        el.className = "pswp__custom-caption";
        pswp.on("change", () => {
          const { caption, credit } = tileData(pswp);
          el.replaceChildren();
          for (const [cls, text] of [["caption-text", caption], ["caption-credit", credit && `Photo: ${credit}`]]) {
            if (!text) continue;
            const p = document.createElement("p");
            p.className = cls;
            p.textContent = text;
            el.append(p);
          }
          el.hidden = !el.childNodes.length;
        });
      },
    });

    if (window.Alpine?.store("likes")) {
      // Like / remove the photo being viewed. The store owns the state; this button only shows and flips it.
      const store = () => Alpine.store("likes");
      const photoId = (pswp) => Number(tileData(pswp).photoId);
      ui.registerElement({
        name: "like-button", order: 6, isButton: true, title: "Like", ariaLabel: "Like",
        html: `<svg class="pswp__icn" viewBox="0 0 24 24" width="32" height="32" aria-hidden="true"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/></svg>`,
        onInit: (el, pswp) => {
          const sync = () => {
            const on = store().has(photoId(pswp));
            el.classList.toggle("is-liked", on);
            el.setAttribute("aria-pressed", on);
            el.title = el.ariaLabel = on ? "Unlike" : "Like";
          };
          pswp.on("change", sync);
          document.addEventListener("likes:changed", sync);
          pswp.on("destroy", () => document.removeEventListener("likes:changed", sync));
          sync();
        },
        onClick: () => store().toggle(photoId(lightbox.pswp)),
      });
    }

    ui.registerElement({
      name: "download-button",
      order: 8,
      isButton: true,
      tagName: "a",
      title: "Download photo",
      ariaLabel: "Download photo",
      html: svg("M20.5 14.3 17.1 18V10h-2.2v8l-3.4-3.7-1.6 1.5L16 22.2l6.1-6.4zM25 24H7v2h18z"),
      onInit: (el, pswp) => {
        el.target = "_blank";
        el.rel = "noopener";
        el.setAttribute("download", "");
        pswp.on("change", () => { el.href = tileData(pswp).download || "#"; });
      },
    });

    ui.registerElement({
      name: "share-button",
      order: 7,
      isButton: true,
      title: "Share",
      ariaLabel: "Share",
      html: svg("M21 21a2 2 0 1 0 0 4 2 2 0 0 0 0-4zM11 14a2 2 0 1 0 0 4 2 2 0 0 0 0-4zm10-7a2 2 0 1 0 0 4 2 2 0 0 0 0-4zM12.7 15.1l6.6-3.7.8 1.4-6.6 3.7zm0 1.8.8-1.4 6.6 3.7-.8 1.4z"),
      onClick: async (e, el) => {
        const url = new URL(tileData(lightbox.pswp).page, location.origin).href;
        try {
          if (navigator.share) await navigator.share({ url });
          else {
            await navigator.clipboard.writeText(url);
            el.title = "Link copied";
            setTimeout(() => (el.title = "Share"), 2000);
          }
        } catch { /* user cancelled the share sheet */ }
      },
    });
  });

  // --- Deep links -------------------------------------------------------------------------
  const setHash = (pswp, replace) => {
    const id = tileData(pswp).photoId;
    if (!id) return;
    const url = `${location.pathname}${location.search}#photo-${id}`;
    history[replace ? "replaceState" : "pushState"]({ pswp: true }, "", url);
  };

  // Mouse wheel / trackpad scroll steps through the photos. A wheel notch moves one photo; a trackpad
  // fires dozens of tiny events per swipe, so a whole swipe (until a short pause) moves one photo.
  lightbox.on("afterInit", () => {
    const pswp = lightbox.pswp;
    let lastEvent = 0, lastStep = 0, swipeUsed = false;
    pswp.element.addEventListener("wheel", (e) => {
      e.preventDefault();
      const now = performance.now();
      if (now - lastEvent > 150) swipeUsed = false; // a pause ends the previous swipe
      lastEvent = now;
      const delta = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY;
      if (Math.abs(delta) < 4) return;
      const notch = e.deltaMode !== 0 || Math.abs(delta) >= 50;
      if (notch ? now - lastStep < 200 : swipeUsed) return;
      swipeUsed = true;
      lastStep = now;
      if (delta > 0) pswp.next(); else pswp.prev();
    }, { passive: false });
  });

  lightbox.on("afterInit", () => {
    const pswp = lightbox.pswp;
    pushed = !HASH_RE.test(location.hash); // opened from a click, not from a shared link
    setHash(pswp, !pushed);
    pswp.on("change", () => setHash(pswp, true));
    // Tell the page (journey.js) which photo is in the viewer, and when it closes, so time in the viewer is counted apart.
    const announce = () => document.dispatchEvent(new CustomEvent("viewer:photo", { detail: { id: Number(tileData(pswp).photoId) } }));
    announce(); // the photo it opened on (its first "change" came before this listener existed), then each one swiped to
    pswp.on("change", announce);
  });

  lightbox.on("destroy", () => document.dispatchEvent(new Event("viewer:close")));

  lightbox.on("close", () => {
    document.dispatchEvent(new Event("viewer:closing")); // the moment closing starts; viewer:close comes after the animation
    if (closingFromPop) return;
    if (pushed) history.back(); // pops our entry; popstate fires with the hash gone
    else history.replaceState(null, "", location.pathname + location.search);
  });

  lightbox.on("destroy", () => { closingFromPop = false; });

  window.addEventListener("popstate", () => {
    const pswp = lightbox.pswp;
    if (pswp && !HASH_RE.test(location.hash)) {
      closingFromPop = true;
      pswp.close();
    }
  });

  lightbox.init();

  // Open a shared link such as /albums/o-week-2027#photo-123.
  const m = HASH_RE.exec(location.hash);
  if (m) {
    const tiles = [...grid.querySelectorAll("a.tile")];
    const index = tiles.findIndex((t) => t.dataset.photoId === m[1]);
    if (index >= 0) lightbox.loadAndOpen(index, { gallery: grid });
    else location.replace(`/photo/${m[1]}`); // not on the first page: show the standalone page
  }
}
