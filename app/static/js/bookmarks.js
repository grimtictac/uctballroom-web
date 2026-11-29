// Bookmarks (logged-in members): one Alpine store holds the member's bookmarked photo ids, so every place that
// shows a bookmark (tile badges, the header count, the lightbox button) agrees. Loaded before Alpine itself.

// One toast for the page. It is a popover in the browser's top layer, so it also shows above the lightbox.
const toastEl = document.getElementById("toast");
let toastTimer;
function toast(message) {
  if (!toastEl) return;
  toastEl.textContent = message;
  if (!toastEl.matches(":popover-open")) toastEl.showPopover();
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toastEl.hidePopover(), 1500);
}

// What each change says. A change that was rolled back says nothing (the alert already explained).
document.addEventListener("bookmarks:changed", (e) => {
  const { ids, on, reverted } = e.detail ?? {};
  if (reverted || !ids?.length) return;
  const many = ids.length > 1;
  toast(on ? (many ? `${ids.length} bookmarked` : "Bookmarked") : (many ? `${ids.length} removed` : "Bookmark removed"));
});
document.addEventListener("alpine:init", () => {
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content ?? "";
  const seed = JSON.parse(document.getElementById("bookmark-data")?.textContent ?? "[]");

  const send = (add, remove) =>
    fetch("/bookmarks", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
      body: JSON.stringify({ add, remove }),
    });

  Alpine.store("bookmarks", {
    ids: new Set(seed),

    get count() { return this.ids.size; },
    has(id) { return this.ids.has(Number(id)); },

    // Change several at once. The page updates straight away; if the server says no, it is put back.
    async set(photoIds, on) {
      const ids = photoIds.map(Number);
      const before = new Set(this.ids);
      for (const id of ids) (on ? this.ids.add(id) : this.ids.delete(id));
      document.dispatchEvent(new CustomEvent("bookmarks:changed", { detail: { ids, on } }));
      let ok = false;
      try {
        const r = await send(on ? ids : [], on ? [] : ids);
        ok = r.ok;
        if (r.status === 401) location.href = "/login";
      } catch { /* offline: handled below */ }
      if (!ok) {
        this.ids = before;
        document.dispatchEvent(new CustomEvent("bookmarks:changed", { detail: { ids, on: !on, reverted: true } }));
        alert("Could not save your bookmark. Check your connection and try again.");
      }
      return ok;
    },

    toggle(id) { return this.set([id], !this.has(id)); },
  });

  // Selection mode on an album: tap photos to choose several, then bookmark or un-bookmark them together.
  Alpine.store("selection", {
    active: false,
    ids: new Set(),

    get count() { return this.ids.size; },
    has(id) { return this.ids.has(Number(id)); },

    start(id) {
      this.active = true;
      if (id !== undefined) this.ids.add(Number(id));
    },
    done() {
      this.active = false;
      this.ids = new Set();
    },
    toggle(id) {
      id = Number(id);
      if (this.ids.has(id)) this.ids.delete(id);
      else this.ids.add(id);
    },
    // Bookmark (on) or un-bookmark (off) everything chosen, then clear the choice; the mode stays until Done.
    async apply(on) {
      const ids = [...this.ids];
      if (!ids.length) return;
      this.ids = new Set();
      await Alpine.store("bookmarks").set(ids, on);
    },
  });

  // The small menu for one photo (opened by a long-press): bookmark, select, download.
  const MENU_W = 224, MENU_H = 150;
  Alpine.store("menu", {
    photoId: 0,
    original: "",

    bookmarked() { return Alpine.store("bookmarks").has(this.photoId); },

    // Open next to the touch point, above the finger when there is room so it is not hidden under it.
    show(tile, { x, y }) {
      const el = document.getElementById("tile-menu");
      if (!el) return;
      this.photoId = Number(tile.dataset.photoId);
      this.original = tile.dataset.original || "";
      el.style.left = `${Math.max(8, Math.min(x - MENU_W / 2, innerWidth - MENU_W - 8))}px`;
      el.style.top = `${y > MENU_H + 40 ? y - MENU_H - 16 : Math.min(y + 24, innerHeight - MENU_H - 8)}px`;
      if (!el.matches(":popover-open")) el.showPopover();
    },
    hide() {
      const el = document.getElementById("tile-menu");
      if (el?.matches(":popover-open")) el.hidePopover();
    },
    toggleBookmark() {
      const id = this.photoId;
      this.hide();
      return Alpine.store("bookmarks").toggle(id);
    },
    select() {
      const id = this.photoId;
      this.hide();
      Alpine.store("selection").start(id);
    },
  });

  // Behaviour of an album's photo grid.
  const TIP_KEY = "uct-press-tip"; // set once someone has used a long-press or dismissed the tip
  const LONG_PRESS_MS = 500; // how long to hold
  const MOVE_TOLERANCE = 10; // px a finger may drift and still count as holding
  // The "press and hold" tip (touch devices only, by CSS): shown until dismissed or until a long-press has been used.
  Alpine.data("pressTip", () => ({
    show: false,
    init() {
      try { this.show = !localStorage.getItem(TIP_KEY); } catch { this.show = true; }
    },
    dismiss() {
      try { localStorage.setItem(TIP_KEY, "1"); } catch { /* private mode: it shows again next time */ }
      this.show = false;
    },
  }));

  Alpine.data("gridTools", () => ({
    timer: null,
    press: null,
    lastType: "",
    suppressClick: false,
    more: { visible: false, x: 0, y: 0, tile: null }, // the "..." button that follows the mouse (desktop)

    // Long-press: touch and pen only. A mouse has the "..." button instead.
    pressStart(e) {
      this.lastType = e.pointerType;
      if (e.pointerType === "mouse" || Alpine.store("selection").active) return;
      const tile = e.target.closest("a.tile");
      if (!tile) return;
      this.cancel();
      this.press = { tile, x: e.clientX, y: e.clientY };
      this.timer = setTimeout(() => this.fire(), LONG_PRESS_MS);
    },
    pressMove(e) {
      if (this.press && Math.hypot(e.clientX - this.press.x, e.clientY - this.press.y) > MOVE_TOLERANCE) this.cancel();
    },
    cancel() {
      clearTimeout(this.timer);
      this.timer = null;
      this.press = null;
    },
    fire() {
      const { tile, x, y } = this.press;
      this.cancel();
      this.suppressClick = true; // the release that follows must not open the lightbox
      setTimeout(() => { this.suppressClick = false; }, 600);
      navigator.vibrate?.(15);
      try { localStorage.setItem(TIP_KEY, "1"); } catch { /* private mode: the tip just shows again */ }
      Alpine.store("menu").show(tile, { x, y });
    },

    // Desktop: one "..." button floats at the corner of the photo under the mouse and opens the same menu.
    hover(e) {
      if (e.pointerType !== "mouse" || Alpine.store("selection").active) return;
      const tile = e.target.closest("a.tile");
      if (!tile) {
        if (!e.target.closest(".tile-more")) this.more.visible = false; // moving onto the button itself keeps it
        return;
      }
      const r = tile.getBoundingClientRect();
      this.more = { visible: true, tile, x: Math.round(r.right - 38), y: Math.round(r.top + 6) };
    },
    leave() { this.more.visible = false; },
    openMore() {
      if (!this.more.tile) return;
      Alpine.store("menu").show(this.more.tile, { x: this.more.x, y: this.more.y + 34 });
    },

    // Stop the browser's own image/link menu on a touch press (a mouse right-click is left alone).
    onContextMenu(e) {
      if (e.target.closest("a.tile") && (this.lastType === "touch" || this.lastType === "pen" || this.suppressClick)) e.preventDefault();
    },

    // A tap on a photo: swallowed right after a long-press, and in selection mode it chooses the photo instead of
    // opening it. Runs in the capture phase, before PhotoSwipe (listening on the grid, bubbling) sees the click.
    onClick(e) {
      const tile = e.target.closest("a.tile");
      if (!tile) return;
      const selection = Alpine.store("selection");
      if (this.suppressClick) {
        this.suppressClick = false;
        e.preventDefault();
        e.stopPropagation();
        return;
      }
      if (!selection.active) return;
      e.preventDefault();
      e.stopPropagation();
      selection.toggle(tile.dataset.photoId);
    },
  }));
});
