// Admin photo pages: the view switches ("Whole photos / Cropped", "List / Grid"). A choice is remembered in this browser.
// The buttons carry data-pref and data-value; the choice lands on the grid as a data attribute that the CSS reads.
const grid = document.getElementById("grid");
if (grid) {
  const DEFAULTS = { shape: "whole", view: "list" };
  const buttons = [...document.querySelectorAll("button[data-pref]")];
  const valuesOf = (pref) => buttons.filter((b) => b.dataset.pref === pref).map((b) => b.dataset.value);
  const apply = (pref, value) => {
    grid.dataset[pref] = value;
    for (const b of buttons) if (b.dataset.pref === pref) b.setAttribute("aria-pressed", b.dataset.value === value);
  };
  for (const pref of new Set(buttons.map((b) => b.dataset.pref))) {
    let value = DEFAULTS[pref];
    try { value = localStorage.getItem(`admin-${pref}`) ?? value; } catch { /* private mode: the default */ }
    apply(pref, valuesOf(pref).includes(value) ? value : DEFAULTS[pref]);
  }
  for (const b of buttons) {
    b.addEventListener("click", () => {
      apply(b.dataset.pref, b.dataset.value);
      try { localStorage.setItem(`admin-${b.dataset.pref}`, b.dataset.value); } catch { /* not remembered */ }
    });
  }
}
