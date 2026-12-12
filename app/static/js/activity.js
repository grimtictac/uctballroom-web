// The Activity screen (admin): a preview of a photo at full size while the pointer is over its thumbnail (`data-preview`), the slider's
// number, and "Fit to screen". The timeline itself is drawn by the server; htmx asks for it again as the slider moves (see
// templates/admin/activity.html), so none of the layout is done here.

const preview = document.createElement("img");
preview.className = "preview";
preview.alt = "";
document.body.append(preview);

const place = (e) => {
  const gap = 18, w = preview.offsetWidth || 0, h = preview.offsetHeight || 0;
  let x = e.clientX + gap, y = e.clientY + gap;
  if (x + w > innerWidth - 8) x = Math.max(8, e.clientX - gap - w);  // flip to the other side of the pointer near the screen edge
  if (y + h > innerHeight - 8) y = Math.max(8, innerHeight - 8 - h);
  preview.style.left = `${x}px`;
  preview.style.top = `${y}px`;
};

document.addEventListener("pointerover", (e) => {
  const thumb = e.target.closest?.("[data-preview]");
  if (!thumb || e.pointerType === "touch") return;
  preview.src = thumb.dataset.preview;
  preview.classList.add("preview--on");
  place(e);
});
document.addEventListener("pointermove", (e) => { if (preview.classList.contains("preview--on")) place(e); });
document.addEventListener("pointerout", (e) => { if (e.target.closest?.("[data-preview]")) preview.classList.remove("preview--on"); });

// The slider shows its number as it moves.
document.addEventListener("input", (e) => {
  if (e.target.id === "zoom") e.target.form.querySelector("output").value = e.target.value;
});

// Fit to screen: the biggest zoom at which the whole window still fits in the timeline's box (rounded down to the slider's step).
document.addEventListener("click", (e) => {
  const button = e.target.closest?.("#zoom-fit");
  if (!button) return;
  const slider = document.getElementById("zoom");
  const room = (document.getElementById("tl")?.clientWidth || innerWidth - 80) - 40; // 40: the last photo's width and a little air
  const fit = Math.floor(room / Number(button.dataset.minutes) / Number(slider.step)) * Number(slider.step);
  slider.value = Math.max(Number(slider.min), Math.min(Number(slider.max), fit));
  slider.dispatchEvent(new Event("input", { bubbles: true }));
});
