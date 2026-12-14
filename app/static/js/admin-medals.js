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

// Entries table columns: hide, reorder (the Columns menu or drag a heading) and resize (drag a heading's edge). Kept in this browser (localStorage) and
// applied again after every htmx swap of the table. Name and Actions always show. The cells carry data-col keys, so only their order changes.
(() => {
  const KEY = "medals-entries-columns", ALWAYS = ["name", "actions"];
  const area = () => document.querySelector("#entries-area .entries-table");
  const load = () => { try { return { order: [], hidden: [], widths: {}, ...JSON.parse(localStorage.getItem(KEY) || "{}") }; } catch { return { order: [], hidden: [], widths: {} }; } };
  const save = st => localStorage.setItem(KEY, JSON.stringify(st));
  const keysOf = t => (t.dataset.columns || "").split(",").filter(Boolean);  // the columns in the order the page was sent (the DOM may be reordered)
  const labelOf = (t, k) => { const th = t.querySelector(`thead th[data-col="${k}"]`), l = th.querySelector(".th-label"); return (l || th).textContent.trim(); };

  function order(t, st) {  // the stored order, minus columns that no longer exist; a column you have not placed goes after its neighbour in the default order
    const have = keysOf(t), result = st.order.filter(k => have.includes(k));
    have.forEach((k, i) => { if (!result.includes(k)) result.splice(i && result.includes(have[i - 1]) ? result.indexOf(have[i - 1]) + 1 : 0, 0, k); });
    return result;
  }
  function apply() {
    const t = area();
    if (!t) return;
    const st = load(), ord = order(t, st);
    const sorter = el => ord.indexOf(el.dataset.col);
    t.querySelectorAll("colgroup, tr").forEach(group => {
      const cells = [...group.children];
      if (cells.length !== ord.length) return;  // the "no entries" row has one wide cell
      cells.sort((a, b) => sorter(a) - sorter(b)).forEach(c => group.appendChild(c));
    });
    let style = document.getElementById("column-style");
    if (!style) { style = document.createElement("style"); style.id = "column-style"; document.head.appendChild(style); }
    style.textContent = st.hidden.filter(k => !ALWAYS.includes(k)).map(k => `.entries-table [data-col="${k}"] { display: none; }`).join("\n");
    t.querySelectorAll("col[data-col]").forEach(c => { if (st.widths[c.dataset.col]) c.style.width = st.widths[c.dataset.col] + "px"; });
    t.querySelectorAll("thead th[data-col]").forEach(th => {
      th.draggable = true;
      th.querySelectorAll("a").forEach(a => { a.draggable = false; });
      if (!th.querySelector(".col-resize")) th.insertAdjacentHTML("beforeend", '<span class="col-resize" aria-hidden="true"></span>');
    });
    menu(t, st, ord);
  }
  function menu(t, st, ord) {
    const box = document.getElementById("columns-list");
    if (!box) return;
    box.innerHTML = ord.map((k, i) => `<li><label><input type="checkbox" data-show="${k}"${st.hidden.includes(k) ? "" : " checked"}${ALWAYS.includes(k) ? " disabled" : ""}> ${labelOf(t, k)}</label>
      <button type="button" class="btn btn--small" data-move="${k}" data-by="-1"${i === 0 ? " disabled" : ""} aria-label="Move ${labelOf(t, k)} left">◀</button>
      <button type="button" class="btn btn--small" data-move="${k}" data-by="1"${i === ord.length - 1 ? " disabled" : ""} aria-label="Move ${labelOf(t, k)} right">▶</button></li>`).join("");
  }
  function move(key, to, after) {  // put `key` next to `to`
    const t = area(), st = load(), ord = order(t, st).filter(k => k !== key);
    ord.splice(ord.indexOf(to) + (after ? 1 : 0), 0, key);
    save({ ...st, order: ord });
    apply();
  }

  document.addEventListener("change", e => {
    if (!e.target.matches("[data-show]")) return;
    e.stopPropagation();  // not a filter: keep it from refreshing the table
    const st = load(), k = e.target.dataset.show;
    st.hidden = e.target.checked ? st.hidden.filter(h => h !== k) : [...new Set([...st.hidden, k])];
    save(st); apply();
  }, true);
  document.addEventListener("click", e => {
    const mv = e.target.closest("[data-move]");
    if (mv) {
      const t = area(), ord = order(t, load()), i = ord.indexOf(mv.dataset.move), by = Number(mv.dataset.by);
      if (ord[i + by]) move(mv.dataset.move, ord[i + by], by > 0);
    }
    if (e.target.id === "columns-reset") { localStorage.removeItem(KEY); document.querySelectorAll(".entries-table col").forEach(c => { c.style.width = ""; }); location.reload(); }
  });

  // Drag a heading onto another to move it there.
  let dragging = null;
  document.addEventListener("dragstart", e => { const th = e.target.closest && e.target.closest(".entries-table th[data-col]"); if (th) { dragging = th.dataset.col; e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", dragging); } });
  document.addEventListener("dragover", e => { if (dragging && e.target.closest && e.target.closest(".entries-table th[data-col]")) e.preventDefault(); });
  document.addEventListener("drop", e => {
    const th = dragging && e.target.closest && e.target.closest(".entries-table th[data-col]");
    if (!th || th.dataset.col === dragging) { dragging = null; return; }
    e.preventDefault();
    const ord = order(area(), load());
    move(dragging, th.dataset.col, ord.indexOf(dragging) < ord.indexOf(th.dataset.col));
    dragging = null;
  });
  document.addEventListener("dragend", () => { dragging = null; });

  // Drag a heading's right edge to resize. Every column is first fixed at its current width so the others stay where they are.
  document.addEventListener("mousedown", e => {
    const grip = e.target.closest && e.target.closest(".col-resize");
    if (!grip) return;
    e.preventDefault();
    const t = area(), th = grip.parentElement, st = load(), startX = e.clientX, widths = {};
    t.querySelectorAll("thead th[data-col]").forEach(h => { if (h.offsetWidth) widths[h.dataset.col] = h.offsetWidth; });
    const startW = widths[th.dataset.col];
    const set = () => t.querySelectorAll("col[data-col]").forEach(c => { if (widths[c.dataset.col]) c.style.width = widths[c.dataset.col] + "px"; });
    const onMove = ev => { widths[th.dataset.col] = Math.max(40, startW + ev.clientX - startX); set(); };
    const onUp = () => { document.removeEventListener("mousemove", onMove); document.removeEventListener("mouseup", onUp); save({ ...st, widths }); };
    set();
    document.addEventListener("mousemove", onMove); document.addEventListener("mouseup", onUp);
  });

  document.addEventListener("htmx:afterSettle", e => { if (e.target.id === "entries-area" || e.target.closest("#entries-area")) apply(); });
  apply();
})();

// The details panel under each entry: the ▸ in the Name cell opens it. A row with something to approve starts open. What you open or close is kept for
// the visit (sessionStorage) and applied again after every htmx swap of the table; "Expand all" / "Collapse all" in the filter bar set every one.
(() => {
  const KEY = "medals-panels";
  const state = () => { try { return JSON.parse(sessionStorage.getItem(KEY) || "{}"); } catch { return {}; } };
  const store = st => sessionStorage.setItem(KEY, JSON.stringify(st));
  const show = (btn, on) => {
    const panel = document.getElementById(btn.getAttribute("aria-controls"));
    if (!panel) return;
    panel.hidden = !on;
    btn.setAttribute("aria-expanded", on ? "true" : "false");
    btn.textContent = on ? "▾" : "▸";
  };
  const apply = () => {
    const st = state();
    document.querySelectorAll(".row-toggle").forEach(b => { const id = b.getAttribute("aria-controls"); show(b, id in st ? st[id] : b.dataset.openByDefault === "1"); });
  };
  document.addEventListener("click", e => {
    const btn = e.target.closest(".row-toggle");
    if (btn) {
      const st = state(), on = btn.getAttribute("aria-expanded") !== "true";
      st[btn.getAttribute("aria-controls")] = on;
      store(st); show(btn, on);
    }
    const all = e.target.closest("[data-panels]");
    if (all) {
      const on = all.dataset.panels === "open", st = state();
      document.querySelectorAll(".row-toggle").forEach(b => { st[b.getAttribute("aria-controls")] = on; show(b, on); });
      store(st);
    }
  });
  document.addEventListener("htmx:afterSettle", e => { if (e.target.id === "entries-area" || e.target.closest("#entries-area")) apply(); });
  apply();
})();

// Filters in the column headings: their controls belong to the form above the table (form="filters"), and a change does not reach that form's own
// listener, so submit it here. A filter menu that was open is opened again after the table is swapped; a click elsewhere closes it.
(() => {
  let openKey = null;
  document.addEventListener("change", e => {
    if (!e.target.matches || !e.target.matches('[form="filters"]')) return;
    const form = document.getElementById("filters");
    if (form && window.htmx) htmx.trigger(form, "submit");
  });
  document.addEventListener("toggle", e => {
    if (e.target.matches && e.target.matches("details.th-filter")) {
      if (e.target.open) { openKey = e.target.dataset.key; document.querySelectorAll("details.th-filter[open]").forEach(d => { if (d !== e.target) d.open = false; }); }
      else if (openKey === e.target.dataset.key) openKey = null;
    }
  }, true);
  document.addEventListener("click", e => {
    if (!e.target.closest(".th-filter")) { openKey = null; document.querySelectorAll("details.th-filter[open]").forEach(d => { d.open = false; }); }
  });
  document.addEventListener("htmx:afterSettle", () => {
    if (!openKey) return;
    const d = document.querySelector(`details.th-filter[data-key="${openKey}"]`);
    if (d) d.open = true;
  });
})();
