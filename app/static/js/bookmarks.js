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

  // Behaviour of an album's photo grid.
  Alpine.data("gridTools", () => ({
    // In selection mode a tap chooses the photo instead of opening it. Runs in the capture phase, before
    // PhotoSwipe (which listens on the grid, bubbling) sees the click.
    onClick(e) {
      const tile = e.target.closest("a.tile");
      const selection = Alpine.store("selection");
      if (!tile || !selection.active) return;
      e.preventDefault();
      e.stopPropagation();
      selection.toggle(tile.dataset.photoId);
    },
  }));
});
