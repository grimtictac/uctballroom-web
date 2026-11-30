// Admin > Panel: how the album cards' featured photos are displayed on the albums page, and the photo grid's double-tap wait.
const csrf = document.querySelector('meta[name="csrf-token"]')?.content ?? "";
const post = (url, body) =>
  fetch(url, { method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf }, body: JSON.stringify(body) });
const $ = (id) => document.getElementById(id);

// ---- Panel: how the featured photos are displayed --------------------------------------------
const panel = $("panel-form");
if (panel) {
  const preview = document.querySelector(".panel-preview");
  const seconds = panel.elements.seconds, output = $("panel-seconds"), status = $("panel-status");
  const current = () => ({ mode: panel.elements.mode.value, seconds: Number(seconds.value), shuffle: panel.elements.shuffle.checked,
    strip_click: panel.elements.strip_click.value, double_tap_ms: Number(panel.elements.double_tap_ms.value) });

  const apply = () => {  // the preview card follows the controls straight away
    const { mode, seconds: s } = current();  // (shuffle only takes effect on the next page load)
    output.textContent = `${s} s`;
    $("panel-double-tap").textContent = `${panel.elements.double_tap_ms.value} ms`;
    status.textContent = "";
    if (preview) {
      preview.dataset.mode = mode;
      preview.dataset.seconds = s;
      preview.dispatchEvent(new Event("featured:changed"));
    }
  };
  panel.addEventListener("input", apply);
  panel.addEventListener("submit", async (e) => {
    e.preventDefault();
    const r = await post(panel.dataset.save, current());
    status.textContent = r.ok ? "Saved" : "Could not save";
  });
}
