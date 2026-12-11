// Course list search and status filter, shared by the Theory builder and the
// Theory & Practical builder home pages (2026-12-11).
(() => {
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
