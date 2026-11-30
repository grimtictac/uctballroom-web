// The photo size pill: three levels of photo size in the grid. Changing it is instant (no reload), keeps the photo at the
// top of the screen where it was, and is remembered in a cookie, which the server reads to draw the grid at that size.
const grid = document.getElementById("grid");
const pill = document.querySelector(".zoom-pill");

if (grid && pill) {
  const row = Number(pill.dataset.row) || 240;
  const header = document.querySelector(".site-header");
  const headerHeight = () => (header ? header.offsetHeight : 0);

  // The first photo not hidden above the top of the screen (tiles are in page order: binary search).
  const topTile = () => {
    const tiles = grid.querySelectorAll("a.tile");
    const edge = headerHeight() + 1;
    let lo = 0, hi = tiles.length - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (tiles[mid].getBoundingClientRect().bottom > edge) hi = mid; else lo = mid + 1;
    }
    return tiles[lo];
  };

  const choose = (button) => {
    const level = button.dataset.level, factor = Number(button.dataset.factor);
    if (grid.dataset.zoom === level) return;
    const anchor = topTile();
    const before = anchor ? Math.max(anchor.getBoundingClientRect().top, headerHeight()) : 0; // that photo stays at the top
    grid.dataset.zoom = level;
    grid.style.setProperty("--zoom", factor);
    for (const b of pill.querySelectorAll("button")) b.setAttribute("aria-pressed", b === button);
    // The browser picks the image to download from `sizes`, so tell it how wide the tiles are now.
    for (const tile of grid.querySelectorAll("a.tile")) {
      const ar = parseFloat(tile.style.getPropertyValue("--ar")) || 1.5;
      const img = tile.querySelector("img");
      if (img) img.sizes = `${Math.round(ar * row * factor)}px`;
    }
    if (anchor) window.scrollBy({ top: anchor.getBoundingClientRect().top - before, behavior: "instant" }); // keep your place
    document.cookie = `zoom=${level}; path=/; max-age=31536000; samesite=lax${location.protocol === "https:" ? "; secure" : ""}`;
    document.dispatchEvent(new Event("zoom-changed"));
  };
  pill.addEventListener("click", (e) => {
    const button = e.target.closest("button[data-level]");
    if (button) choose(button);
  });
}
