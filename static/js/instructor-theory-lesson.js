// Theory lesson editor (approved 2026-12-10): objective and key-term rows,
// "⋯" menus, confirmations, and opening the section you are working on.
(() => {
  const form = document.getElementById("lesson-form");
  if (!form) return;

  // Objectives and key terms are stored one per line ("Term :: definition"
  // for key terms). The textarea stays the source of truth; the rows edit it.
  document.querySelectorAll("[data-rows]").forEach((card) => {
    const source = card.querySelector("[data-rows-source] textarea");
    const list = card.querySelector("[data-rows-list]");
    const add = card.querySelector("[data-rows-add]");
    const count = card.querySelector("[data-row-count]");
    if (!source || !list || !add) return;
    const terms = card.dataset.rows === "key-terms";
    const label = card.dataset.rowLabel;
    const rows = source.value.split(/\r?\n/).filter((line) => line.trim()).map((line) => {
      if (!terms) return { text: line.trim() };
      const at = line.indexOf("::");
      return at < 0 ? { term: line.trim(), definition: "" } : { term: line.slice(0, at).trim(), definition: line.slice(at + 2).trim() };
    });
    const sync = () => {
      source.value = rows.map((row) => (terms ? `${row.term.trim()} :: ${row.definition.trim()}` : row.text.trim()))
        .filter((line) => line.replace("::", "").trim()).join("\n");
      const filled = source.value ? source.value.split("\n").length : 0;
      if (count) count.textContent = `${filled} ${filled === 1 ? count.dataset.one : count.dataset.many}`;
    };
    const input = (value, name, onInput) => {
      const el = document.createElement("input");
      el.className = "input";
      el.type = "text";
      el.value = value;
      el.setAttribute("aria-label", name);
      el.addEventListener("input", () => { onInput(el.value); sync(); });
      return el;
    };
    const render = () => {
      list.replaceChildren();
      rows.forEach((row, index) => {
        const item = document.createElement("li");
        item.className = terms ? "tl-row tl-row--term" : "tl-row";
        const num = document.createElement("span");
        num.className = "tl-num";
        num.textContent = index + 1;
        item.append(num);
        if (terms) {
          item.append(input(row.term, `Term ${index + 1}`, (v) => { row.term = v; }));
          item.append(input(row.definition, `Definition ${index + 1}`, (v) => { row.definition = v; }));
        } else {
          item.append(input(row.text, `${label} ${index + 1}`, (v) => { row.text = v; }));
        }
        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "icon-btn";
        remove.setAttribute("aria-label", `Remove ${terms ? "term" : label.toLowerCase()} ${index + 1}`);
        remove.innerHTML = '<svg class="icon" aria-hidden="true"><use href="#i-x"></use></svg>';
        remove.addEventListener("click", () => { rows.splice(index, 1); sync(); render(); });
        item.append(remove);
        list.append(item);
      });
    };
    add.querySelector("button").addEventListener("click", () => {
      rows.push(terms ? { term: "", definition: "" } : { text: "" });
      render();
      list.querySelector("li:last-child input")?.focus();
    });
    card.querySelector("[data-rows-source]").hidden = true;
    list.hidden = false;
    add.hidden = false;
    render();
  });

  // A section the browser refuses to save (an empty heading) may be folded
  // shut: open it so the message can be seen.
  form.addEventListener("invalid", (event) => {
    event.target.closest("details.tl-section")?.setAttribute("open", "");
  }, true);

  // Open the section just added, or scroll back to where the change was made.
  // Wait for the page to finish loading: the text editors grow the sections
  // as they are built, which would move the place scrolled to.
  const opened = form.dataset.openSection && document.getElementById(`section-${form.dataset.openSection}`);
  if (opened) opened.open = true;
  const target = opened || (["sections", "practice"].includes(form.dataset.scrollTo) && document.getElementById(form.dataset.scrollTo));
  if (target) {
    const go = () => {
      target.scrollIntoView({ block: "start" });
      if (opened) opened.querySelector("input:not([type=hidden])")?.focus({ preventScroll: true });
    };
    if (document.readyState === "complete") go(); else window.addEventListener("load", go, { once: true });
  }

  document.querySelectorAll("form[data-confirm-submit]").forEach((target) => {
    target.addEventListener("submit", (event) => { if (!window.confirm(target.dataset.confirmSubmit)) event.preventDefault(); });
  });
  document.addEventListener("click", (event) => {
    document.querySelectorAll("details.tb-menu[open]").forEach((menu) => { if (!menu.contains(event.target)) menu.removeAttribute("open"); });
  });
  // A lesson just added from "+ Add a lesson" opens with its title selected,
  // ready to type over "Untitled lesson" (plan 2026-12-10, step 2).
  const params = new URLSearchParams(location.search);
  if (params.get("new") === "1") {
    const title = form.querySelector('input[name="title"]');
    // After load: the page's other scripts set up (and move focus) first.
    const pick = () => requestAnimationFrame(() => { if (title) { title.focus(); title.select(); } });
    if (document.readyState === "complete") pick(); else window.addEventListener("load", pick, { once: true });
    params.delete("new");
    history.replaceState(null, "", location.pathname + (params.toString() ? `?${params}` : "") + location.hash);
  }
})();
