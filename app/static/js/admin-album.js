// Admin > edit an album (desktop): select photos to delete or feature, start groups, name the dancers in a
// group, and frame the featured photos shown on the album's card.
const csrf = document.querySelector('meta[name="csrf-token"]')?.content ?? "";
const post = (url, body) =>
  fetch(url, { method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf }, body: JSON.stringify(body) });
const $ = (id) => document.getElementById(id);

const grid = $("grid");
const hdata = $("featured-data") ? JSON.parse($("featured-data").textContent) : null;

// ---- Select photos: click toggles; then delete them or add/remove them as featured photos ------------------------
const tiles = () => [...grid.querySelectorAll(".atile")];
const chosen = () => grid.querySelectorAll(".atile.selected");
const ids = () => [...chosen()].map((t) => Number(t.dataset.photoId));
const del = $("sel-delete"), star = $("sel-star"), unstar = $("sel-unstar"), group = $("sel-group");
const block = $("sel-block"), allow = $("sel-allow");

// The selection tools live in a bar at the bottom of the screen that is only there while something is selected.
const bar = $("sel-bar");
const refresh = () => {
  const n = chosen().length;
  bar.hidden = n === 0;
  $("sel-count").textContent = `${n} selected`;
  del.textContent = n ? `Delete ${n}` : "Delete";
  group.disabled = n !== 1; // a group marker starts at exactly one photo
  // Only the opt-out button that makes sense for the selection: "Keep out" if any photo is still allowed, "Allow" if any is
  // kept out (a mixed selection shows both).
  const picked = [...chosen()];
  block.hidden = !picked.some((t) => !t.classList.contains("is-blocked"));
  allow.hidden = !picked.some((t) => t.classList.contains("is-blocked"));
};

const toggle = (tile) => {
  tile.classList.toggle("selected");
  tile.setAttribute("aria-checked", tile.classList.contains("selected"));
  refresh();
};

// Admin only: the ♥ count on a tile opens the list of members who liked that photo.
const likers = JSON.parse($("likers-data")?.textContent ?? "{}");
const panel = $("likers-panel");
const showLikers = (tile) => {
  const id = tile.dataset.photoId;
  panel.textContent = `Photo ${id} liked by ${likers[id].length}: ` + likers[id].map((l) => `${l.name} <${l.email}>`).join(", ");
  panel.hidden = false;
};

grid.addEventListener("click", (e) => {
  const tile = e.target.closest(".atile");
  const likes = e.target.closest(".atile-likes");
  if (likes) return showLikers(likes.closest(".atile"));
  if (!tile || e.target.closest(".atile-open")) return; // the ↗ link opens the photo instead
  toggle(tile);
});
grid.addEventListener("keydown", (e) => {
  const tile = e.target.closest(".atile");
  if (tile && (e.key === " " || e.key === "Enter")) { e.preventDefault(); toggle(tile); }
});
$("sel-all").addEventListener("click", () => { tiles().forEach((t) => { t.classList.add("selected"); t.setAttribute("aria-checked", "true"); }); refresh(); });
$("sel-none").addEventListener("click", () => { tiles().forEach((t) => { t.classList.remove("selected"); t.setAttribute("aria-checked", "false"); }); refresh(); });

del.addEventListener("click", async () => {
  const picked = [...chosen()];
  if (!picked.length || !confirm(`Delete ${picked.length} photo${picked.length === 1 ? "" : "s"}? This can't be undone.`)) return;
  const r = await post("/admin/photos/delete", { ids: picked.map((t) => Number(t.dataset.photoId)) });
  if (!r.ok) return alert("Could not delete. Try again.");
  location.reload(); // group markers may have moved on; reloading shows the true state
});

// "Keep out of highlights": the person in these photos would rather not be featured. It takes them out of the featured set
// and keeps them out of the members' highlights; the photos stay in the album. "Allow in highlights" undoes it.
const noFeature = (button, on) => button.addEventListener("click", async () => {
  const picked = [...chosen()];
  if (!picked.length) return;
  if (on && picked.some((t) => t.classList.contains("is-featured")) &&
      !confirm("Some of these are featured. Keeping them out of highlights also takes them out of the featured set. Go ahead?")) return;
  const r = await post("/admin/photos/no-feature", { ids: picked.map((t) => Number(t.dataset.photoId)), on });
  if (!r.ok) return alert("Could not update the photos. Try again.");
  location.reload();
});
noFeature(block, true);
noFeature(allow, false);

// Feature / un-feature the selected photos (in album order). Reloads so the frame dialog sees the new set.
const feature = (button, field) => button.addEventListener("click", async () => {
  const r = await post(`/admin/albums/${hdata.slug}/featured`, { [field]: ids() });
  if (r.ok) return location.reload();
  alert((await r.json().catch(() => ({}))).error || "Could not update the featured photos.");
});
if (hdata) {
  feature(star, "add");
  feature(unstar, "remove");
  // A marker before the selected photo starts a new group (couple) that runs to the next marker.
  group.addEventListener("click", async () => {
    const [start] = ids();
    const r = await post(`/admin/albums/${hdata.slug}/groups`, { start });
    if (!r.ok) return alert("Could not start a group there.");
    location.reload();
  });
}
refresh();

// ---- Frame the featured photos: drag each photo around inside the card, or show photos uncropped -----------------
const frameButton = $("cover-edit");
if (hdata && hdata.slides.length) {
  frameButton.addEventListener("click", () => {
    const slides = hdata.slides.map((sl) => ({ ...sl })); // working copies: nothing changes until Save
    let k = 0;
    const dlg = document.createElement("dialog");
    dlg.className = "cover-dialog";
    dlg.innerHTML = `
      <div class="cover"><img class="slide is-active" alt="" draggable="false"></div>
      <div class="nav"${slides.length > 1 ? "" : " hidden"}><button type="button" id="cover-prev" aria-label="Previous">‹</button>
        <span id="cover-count"></span><button type="button" id="cover-next" aria-label="Next">›</button></div>
      <label><input type="checkbox" id="cover-full"> Show whole photos (no cropping)</label>
      <div class="row"><button type="button" id="cover-cancel">Cancel</button>
        <button type="button" id="cover-save" class="btn btn-primary">Save</button></div>`;
    document.body.append(dlg);
    const frame = dlg.querySelector(".cover"), img = dlg.querySelector("img"), full = dlg.querySelector("#cover-full");
    full.checked = hdata.fit === "full";
    frame.style.setProperty("--ar", (slides[0].w / slides[0].h).toFixed(4)); // the card takes its shape from the first photo

    const paint = () => {
      const sl = slides[k];
      if (img.getAttribute("src") !== sl.src) img.src = sl.src;
      img.style.objectPosition = `${sl.x}% ${sl.y}%`;
      frame.classList.toggle("cover--full", full.checked);
      dlg.querySelector("#cover-count").textContent = `${k + 1} / ${slides.length}`;
    };
    full.addEventListener("change", paint);
    dlg.querySelector("#cover-prev").addEventListener("click", () => { k = (k + slides.length - 1) % slides.length; paint(); });
    dlg.querySelector("#cover-next").addEventListener("click", () => { k = (k + 1) % slides.length; paint(); });

    let drag = null;
    frame.addEventListener("pointerdown", (e) => {
      if (full.checked) return;
      drag = { x: e.clientX, y: e.clientY, px: slides[k].x, py: slides[k].y };
      frame.setPointerCapture(e.pointerId);
    });
    frame.addEventListener("pointermove", (e) => {
      if (!drag) return;
      const sl = slides[k];
      const fw = frame.clientWidth, fh = frame.clientHeight;
      const scale = Math.max(fw / sl.w, fh / sl.h);               // how object-fit: cover scales the photo
      const overX = sl.w * scale - fw, overY = sl.h * scale - fh; // how much sticks out each way
      const clamp = (v) => Math.min(100, Math.max(0, v));
      if (overX > 0.5) sl.x = clamp(drag.px - ((e.clientX - drag.x) / overX) * 100);
      if (overY > 0.5) sl.y = clamp(drag.py - ((e.clientY - drag.y) / overY) * 100);
      paint();
    });
    frame.addEventListener("pointerup", () => (drag = null));

    const close = () => { dlg.close(); dlg.remove(); };
    dlg.querySelector("#cover-cancel").addEventListener("click", close);
    dlg.addEventListener("cancel", () => dlg.remove());
    dlg.querySelector("#cover-save").addEventListener("click", async () => {
      const fit = full.checked ? "full" : "crop";
      const body = hdata.fallback
        ? { fit, x: slides[0].x, y: slides[0].y }
        : { fit, items: slides.map((sl) => ({ photo_id: sl.id, x: sl.x, y: sl.y })) };
      const r = await post(`/admin/albums/${hdata.slug}/crop`, body);
      if (!r.ok) return alert("Could not save.");
      hdata.fit = fit;
      hdata.slides = slides;
      close();
    });
    paint();
    dlg.showModal();
  });
} else {
  frameButton.disabled = true;
  frameButton.title = "Feature a photo first, or this album has no photos";
}

// ---- Name the dancers in a group ------------------------------------------------------------------------------
document.addEventListener("click", (e) => {
  const head = e.target.closest(".group-edit")?.closest(".group-head");
  if (!head) return;
  const id = head.dataset.group;
  const names = JSON.parse(head.dataset.people);
  const dlg = document.createElement("dialog");
  dlg.className = "cover-dialog";
  dlg.innerHTML = `
    <h3>Dancers in this group</h3>
    <div class="people-rows"></div>
    <button type="button" id="people-add">+ Add a dancer</button>
    <div class="row" style="margin-top:1rem"><button type="button" id="group-remove" class="danger">Remove group</button>
      <button type="button" id="people-cancel">Cancel</button>
      <button type="button" id="people-save" class="btn btn-primary">Save</button></div>`;
  document.body.append(dlg);
  const rows = dlg.querySelector(".people-rows");
  const addRow = (value = "") => {
    const input = document.createElement("input");
    input.setAttribute("list", "people-list"); // suggests people already used elsewhere
    input.placeholder = "Name";
    input.value = value;
    rows.append(input);
    return input;
  };
  (names.length ? names : ["", ""]).forEach(addRow);
  const close = () => { dlg.close(); dlg.remove(); };
  dlg.querySelector("#people-add").addEventListener("click", () => addRow().focus());
  dlg.querySelector("#people-cancel").addEventListener("click", close);
  dlg.addEventListener("cancel", () => dlg.remove());
  dlg.querySelector("#people-save").addEventListener("click", async () => {
    const list = [...rows.querySelectorAll("input")].map((i) => i.value.trim()).filter(Boolean);
    const r = await post(`/admin/groups/${id}/people`, { names: list });
    if (r.ok) location.reload();
    else alert("Could not save the names.");
  });
  dlg.querySelector("#group-remove").addEventListener("click", async () => {
    if (!confirm("Remove this group marker? The photos stay where they are.")) return;
    const r = await post(`/admin/groups/${id}/delete`, {});
    if (r.ok) location.reload();
    else alert("Could not remove the group.");
  });
  dlg.showModal();
  rows.querySelector("input")?.focus();
});
