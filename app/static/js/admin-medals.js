// Change/Edit panels float over the page; close them on a click elsewhere or Esc.
document.addEventListener("click", e => document.querySelectorAll("details.inline-details[open]").forEach(d => { if (!d.contains(e.target)) d.open = false; }));
document.addEventListener("keydown", e => { if (e.key === "Escape") document.querySelectorAll("details.inline-details[open]").forEach(d => d.open = false); });
