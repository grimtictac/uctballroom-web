// PhotoSwipe lightbox for album grids: caption, download, share and deep links (#photo-<id>).
import PhotoSwipeLightbox from "../vendor/photoswipe/photoswipe-lightbox.esm.min.js";

const grid = document.getElementById("grid");

if (grid) {
  const lightbox = new PhotoSwipeLightbox({
    gallery: grid,
    children: "a.tile",
    bgOpacity: 0.96,
    pswpModule: () => import("../vendor/photoswipe/photoswipe.esm.min.js"),
    // Tiles are appended by htmx as you scroll; children are looked up on each click.
  });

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

    if (window.Alpine?.store("bookmarks")) {
      // Bookmark / remove the photo being viewed. The store owns the state; this button only shows and flips it.
      const store = () => Alpine.store("bookmarks");
      const photoId = (pswp) => Number(tileData(pswp).photoId);
      // A short "Bookmarked" / "Removed" message, so a tap clearly registers.
      ui.registerElement({
        name: "bookmark-toast", order: 10, isButton: false, appendTo: "root",
        onInit: (el, pswp) => {
          el.className = "pswp__bookmark-toast";
          el.setAttribute("role", "status");
          let timer;
          const show = (e) => {
            const { ids, on, reverted } = e.detail ?? {};
            if (reverted || !ids) return;
            el.textContent = on ? (ids.length > 1 ? `${ids.length} bookmarked` : "Bookmarked") : "Bookmark removed";
            el.classList.add("is-visible");
            clearTimeout(timer);
            timer = setTimeout(() => el.classList.remove("is-visible"), 1500);
          };
          document.addEventListener("bookmarks:changed", show);
          pswp.on("destroy", () => { clearTimeout(timer); document.removeEventListener("bookmarks:changed", show); });
        },
      });
      ui.registerElement({
        name: "bookmark-button", order: 6, isButton: true, title: "Bookmark", ariaLabel: "Bookmark",
        html: `<svg class="pswp__icn" viewBox="0 0 32 32" width="32" height="32" aria-hidden="true"><path d="M8 4h16v24l-8-6.5L8 28z" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linejoin="round"/></svg>`,
        onInit: (el, pswp) => {
          const sync = () => {
            const on = store().has(photoId(pswp));
            el.classList.toggle("is-bookmarked", on);
            el.setAttribute("aria-pressed", on);
            el.title = el.ariaLabel = on ? "Remove bookmark" : "Bookmark";
          };
          pswp.on("change", sync);
          document.addEventListener("bookmarks:changed", sync);
          pswp.on("destroy", () => document.removeEventListener("bookmarks:changed", sync));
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
      title: "Download original",
      ariaLabel: "Download original",
      html: svg("M20.5 14.3 17.1 18V10h-2.2v8l-3.4-3.7-1.6 1.5L16 22.2l6.1-6.4zM25 24H7v2h18z"),
      onInit: (el, pswp) => {
        el.target = "_blank";
        el.rel = "noopener";
        el.setAttribute("download", "");
        pswp.on("change", () => { el.href = tileData(pswp).original || "#"; });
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
  });

  lightbox.on("close", () => {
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
