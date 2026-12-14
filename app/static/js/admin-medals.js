// Change/Edit panels float over the page; close them on a click elsewhere or Esc.
document.addEventListener("click", e => document.querySelectorAll("details.inline-details[open]").forEach(d => { if (!d.contains(e.target)) d.open = false; }));
document.addEventListener("keydown", e => { if (e.key === "Escape") document.querySelectorAll("details.inline-details[open]").forEach(d => d.open = false); });

// Keep an opened panel on screen: shift it left if it would pass the right edge, and scroll it into view at the bottom.
document.addEventListener("toggle", e => {
  const d = e.target, panel = d.matches && d.matches("details.inline-details[open]") ? d.querySelector(":scope > .panel") : null;
  if (!panel) return;
  panel.style.transform = "";
  const over = panel.getBoundingClientRect().right - (document.documentElement.clientWidth - 8);
  if (over > 0) panel.style.transform = `translateX(${-over}px)`;
  panel.scrollIntoView({ block: "nearest" });
}, true);

// The Edit drawer: open it when its editor arrives; after a change made inside it, refresh the table behind it; a click on the dimmed area closes it.
document.addEventListener("htmx:afterSwap", e => {
  if (e.target.id !== "edit-drawer-body") return;
  const drawer = document.getElementById("edit-drawer");
  if (!drawer.open) drawer.showModal();
  if (e.detail.requestConfig && e.detail.requestConfig.verb === "post") {  // a change made inside the drawer: refresh the list behind it
    const filters = document.getElementById("filters");
    if (filters) htmx.trigger(filters, "submit");
    else if (document.getElementById("events-area")) htmx.ajax("GET", location.href, { target: "#events-area", select: "#events-area", swap: "outerHTML" });
  }
});
document.addEventListener("click", e => { if (e.target.id === "edit-drawer") e.target.close(); });

// Sticky filters and headings: tell the CSS how tall the site header and the filter bar are (the filter bar wraps on narrow screens).
(() => {
  const header = document.querySelector(".site-header"), filters = document.getElementById("filters");
  const measure = () => {
    if (header) document.documentElement.style.setProperty("--header-h", `${header.offsetHeight}px`);
    if (filters) document.documentElement.style.setProperty("--filters-h", `${filters.offsetHeight}px`);
  };
  measure();
  window.addEventListener("resize", measure);
  if (window.ResizeObserver) [header, filters].forEach(el => el && new ResizeObserver(measure).observe(el));
})();
