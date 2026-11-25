// Filters the members list as you type (the tablet at the front of class).
const input = document.getElementById("member-search");
const items = [...document.querySelectorAll("#member-list li")];
const fold = (s) => s.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase();
const names = items.map((li) => fold(li.textContent));

input?.addEventListener("input", () => {
  const words = fold(input.value).split(/\s+/).filter(Boolean);
  items.forEach((li, i) => { li.hidden = !words.every((w) => names[i].includes(w)); });
});
