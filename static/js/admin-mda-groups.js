// Admin > Mda applications (2026-12-16): a heading row above each MDA's applications,
// e.g. "GSA, Ghana Standards Authority (22 applications)". The list is sorted by MDA
// (MdaApplicationAdmin.ordering). Clicking a heading folds that MDA's applications away.
document.addEventListener("DOMContentLoaded", () => {
  const table = document.querySelector("#result_list");
  if (!table) return;
  const columns = table.querySelectorAll("thead tr > *").length;
  const groups = [];
  table.querySelectorAll(":scope > tbody").forEach((body) => {
    const mda = body.querySelector(".field-mda")?.textContent.trim();
    if (!mda) return;
    if (groups.at(-1)?.mda !== mda) groups.push({ mda, bodies: [] });
    groups.at(-1).bodies.push(body);
  });
  groups.forEach(({ mda, bodies }) => {
    const head = document.createElement("tbody");
    head.innerHTML = `<tr><td colspan="${columns}" role="button" tabindex="0" aria-expanded="true" style="cursor:pointer;user-select:none;padding:9px 12px;font-weight:600;color:var(--color-primary-600,#4f46e5);background:rgba(99,102,241,.08)" class="border-t border-base-200 dark:border-base-800"><span data-caret style="display:inline-block;width:16px;transition:transform .15s">&#9662;</span><span data-mda></span> <span style="font-weight:500;opacity:.7" data-count></span></td></tr>`;
    head.querySelector("[data-mda]").textContent = mda;
    head.querySelector("[data-count]").textContent = `(${bodies.length} application${bodies.length === 1 ? "" : "s"})`;
    const cell = head.querySelector("td");
    const toggle = () => {
      const open = cell.getAttribute("aria-expanded") !== "true";
      cell.setAttribute("aria-expanded", String(open));
      head.querySelector("[data-caret]").style.transform = open ? "" : "rotate(-90deg)";
      bodies.forEach((body) => { body.hidden = !open; });
    };
    cell.addEventListener("click", toggle);
    cell.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") { event.preventDefault(); toggle(); }
    });
    bodies[0].before(head);
  });
});
