// Admin > Albums: drag the rows to set the order the public albums page uses.
const csrf = document.querySelector('meta[name="csrf-token"]')?.content ?? "";
const list = document.getElementById("admin-albums");

if (list) {
  let dragged = null;
  list.addEventListener("dragstart", (e) => {
    dragged = e.target.closest(".admin-album");
    if (!dragged) return;
    dragged.classList.add("dragging");
    e.dataTransfer.effectAllowed = "move";
  });
  list.addEventListener("dragover", (e) => {
    if (!dragged) return;
    e.preventDefault();
    const over = e.target.closest(".admin-album");
    if (!over || over === dragged) return;
    const r = over.getBoundingClientRect();
    over.parentNode.insertBefore(dragged, e.clientY - r.top > r.height / 2 ? over.nextSibling : over);
  });
  list.addEventListener("dragend", async () => {
    if (!dragged) return;
    dragged.classList.remove("dragging");
    dragged = null;
    const slugs = [...list.querySelectorAll(".admin-album")].map((row) => row.dataset.slug);
    const r = await fetch("/admin/albums/order", {
      method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf }, body: JSON.stringify({ slugs }),
    });
    if (!r.ok) alert("Could not save the new order.");
  });
}
