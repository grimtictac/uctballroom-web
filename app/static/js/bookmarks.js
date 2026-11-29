// Bookmarks (logged-in members): one Alpine store holds the member's bookmarked photo ids, so every place that
// shows a bookmark (tile badges, the header count, the lightbox button) agrees. Loaded before Alpine itself.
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
});
