// Theory builder list and course page (2026-12-09): dialogs, "⋯" menus,
// the status filter and confirmations. Same behaviour as the Theory &
// Practical course outline.
(() => {
  const open = (dialog) => {
    if (dialog.open) dialog.close();
    dialog.showModal();
    const invalid = dialog.querySelector('[aria-invalid="true"]');
    const first = invalid || dialog.querySelector("input:not([type=hidden]), textarea");
    if (first) first.focus();
  };
  document.querySelectorAll("[data-open-dialog]").forEach((el) => {
    el.addEventListener("click", (event) => {
      const dialog = document.getElementById(el.dataset.openDialog);
      if (!dialog) return;
      event.preventDefault();
      el.closest("details.tb-menu")?.removeAttribute("open");
      const course = dialog.querySelector('[name="course"]');
      if (course && el.dataset.course) course.value = el.dataset.course;
      // Side panels (2026-12-11): the opener says where the form posts
      // (data-action), what its fields hold (data-fill-<name>) and the
      // panel's own text (data-text-<key> into [data-text="<key>"]).
      const form = dialog.querySelector("form");
      if (form && el.dataset.action) form.action = el.dataset.action;
      Object.entries(el.dataset).forEach(([key, value]) => {
        if (key.startsWith("fill")) {
          const field = dialog.querySelector(`[name="${key.slice(4).toLowerCase()}"]`);
          if (field) field.value = value;
        } else if (key.startsWith("link")) {
          const link = dialog.querySelector(`[data-link="${key.slice(4).toLowerCase()}"]`);
          if (link) link.href = value;
        } else if (key.startsWith("text")) {
          const target = dialog.querySelector(`[data-text="${key.slice(4).toLowerCase()}"]`);
          if (target) { target.textContent = value; target.hidden = !value; }
        }
      });
      open(dialog);
    });
  });
  document.querySelectorAll("dialog.tp-dialog").forEach((dialog) => {
    dialog.querySelectorAll("[data-close-dialog]").forEach((b) => b.addEventListener("click", () => dialog.close()));
    dialog.addEventListener("click", (event) => { if (event.target === dialog) dialog.close(); });
    if (dialog.hasAttribute("open")) open(dialog);
  });
  document.querySelectorAll("form[data-confirm-submit]").forEach((form) => {
    form.addEventListener("submit", (event) => { if (!window.confirm(form.dataset.confirmSubmit)) event.preventDefault(); });
  });
  document.addEventListener("click", (event) => {
    document.querySelectorAll("details.tb-menu[open]").forEach((menu) => { if (!menu.contains(event.target)) menu.removeAttribute("open"); });
  });

  // List page: search and the status filter.
  const search = document.querySelector("[data-course-search]");
  const filters = [...document.querySelectorAll("[data-course-filter]")];
  const retired = document.querySelector("[data-retired-group]");
  const empty = document.querySelector("[data-course-empty]");
  let status = "all";
  const apply = () => {
    const query = (search?.value || "").trim().toLowerCase();
    let shown = 0;
    document.querySelectorAll("[data-course-row]").forEach((row) => {
      const visible = (status === "all" || row.dataset.status === status)
        && (!query || row.textContent.toLowerCase().includes(query));
      row.hidden = !visible;
      if (visible) shown += 1;
    });
    if (retired) {
      const any = [...retired.querySelectorAll("[data-course-row]")].some((row) => !row.hidden);
      retired.hidden = !any;
      if (status === "retired" || (query && any)) retired.open = true;
    }
    if (empty) empty.hidden = shown > 0;
  };
  filters.forEach((button) => button.addEventListener("click", () => {
    status = button.dataset.courseFilter;
    filters.forEach((other) => other.setAttribute("aria-pressed", String(other === button)));
    apply();
  }));
  search?.addEventListener("input", apply);
})();
