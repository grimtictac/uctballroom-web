// Filters the members lists as you type (the tablet at the front of class). Searching opens the
// approved group, and a group with no matches hides its heading.
const input = document.getElementById("member-search");
const groups = [...document.querySelectorAll(".member-group")];
const items = [...document.querySelectorAll(".member-list li")];
const approved = document.getElementById("g-approved");
const fold = (s) => s.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase();
const names = items.map((li) => fold(li.textContent));

input?.addEventListener("input", () => {
  const words = fold(input.value).split(/\s+/).filter(Boolean);
  items.forEach((li, i) => { li.hidden = !words.every((w) => names[i].includes(w)); });
  if (approved) approved.open = words.length > 0;
  groups.forEach((g) => {
    g.hidden = words.length > 0 && ![...g.querySelectorAll("li")].some((li) => !li.hidden);
  });
});
