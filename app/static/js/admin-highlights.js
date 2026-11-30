// Admin > highlights across all albums: select liked photos to keep them out of (or allow them back into) the highlights,
// and click a ♥ count to see who liked the photo. Mirrors the selection on the album edit page.
const csrf = document.querySelector('meta[name="csrf-token"]')?.content ?? "";
const post = (url, body) =>
  fetch(url, { method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf }, body: JSON.stringify(body) });
const $ = (id) => document.getElementById(id);

const grid = $("grid");
if (grid) {
  const tiles = () => [...grid.querySelectorAll(".atile")];
  const chosen = () => [...grid.querySelectorAll(".atile.selected")];
  const bar = $("sel-bar"), block = $("sel-block"), allow = $("sel-allow");

  const refresh = () => {
    const picked = chosen();
    bar.hidden = picked.length === 0;
    $("sel-count").textContent = `${picked.length} selected`;
    // "Keep out" if any selected photo is still allowed, "Allow" if any is kept out (a mixed selection shows both).
    block.hidden = !picked.some((t) => !t.classList.contains("is-blocked"));
    allow.hidden = !picked.some((t) => t.classList.contains("is-blocked"));
  };
  const setSelected = (tile, on) => { tile.classList.toggle("selected", on); tile.setAttribute("aria-checked", on); };
  const toggle = (tile) => { setSelected(tile, !tile.classList.contains("selected")); refresh(); };

  const likers = JSON.parse($("likers-data")?.textContent ?? "{}");
  const panel = $("likers-panel");
  const showLikers = (tile) => {
    const id = tile.dataset.photoId;
    panel.textContent = `Photo ${id} liked by ${likers[id].length}: ` + likers[id].map((l) => `${l.name} <${l.email}>`).join(", ");
    panel.hidden = false;
  };

  grid.addEventListener("click", (e) => {
    const tile = e.target.closest(".atile");
    if (e.target.closest(".atile-likes")) return showLikers(tile);
    if (!tile || e.target.closest(".atile-open")) return; // the ↗ link opens the photo instead
    toggle(tile);
  });
  grid.addEventListener("keydown", (e) => {
    const tile = e.target.closest(".atile");
    if (tile && (e.key === " " || e.key === "Enter")) { e.preventDefault(); toggle(tile); }
  });
  $("sel-all").addEventListener("click", () => { tiles().forEach((t) => setSelected(t, true)); refresh(); });
  $("sel-none").addEventListener("click", () => { tiles().forEach((t) => setSelected(t, false)); refresh(); });

  // Keeping a photo out also takes it out of its album's featured set (the server does that); the photos stay in their albums.
  const noFeature = (button, on) => button.addEventListener("click", async () => {
    const picked = chosen();
    if (!picked.length) return;
    const r = await post("/admin/photos/no-feature", { ids: picked.map((t) => Number(t.dataset.photoId)), on });
    if (!r.ok) return alert("Could not update the photos. Try again.");
    location.reload();
  });
  noFeature(block, true);
  noFeature(allow, false);
  refresh();
}
