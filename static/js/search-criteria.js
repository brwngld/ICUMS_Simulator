// "Please provide at least one search criteria to continue." (2026-12-11).
// As in ICUMS, a search with every field empty shows that message instead of
// searching. A search area is marked [data-needs-criteria]: a form (checked on
// submit) or any block whose Search button carries [data-criteria-search]
// (checked on click, before the page's own search script runs). The message
// box is #search-criteria-dialog in core/base_simulator.html.
(() => {
  const dialog = document.querySelector("#search-criteria-dialog");
  if (!dialog) return;
  // Inside the page's content, where the simulator's dialog and button styles
  // apply, at the Warning pop-up's width (2026-12-18).
  (document.querySelector("#main-content") || document.querySelector("main") || document.body).append(dialog);
  dialog.style.width = "min(440px, calc(100vw - 24px))";
  dialog.querySelector("[data-close-criteria]")?.addEventListener("click", () => dialog.close());
  const fields = "input:not([type=hidden]):not([type=button]):not([type=submit]):not([type=radio]):not([type=checkbox]):not([readonly]), select, textarea:not([readonly])";
  // A dropdown left on its "-- Select One --" choice is empty, whatever its value.
  const isEmpty = (field) => field.value.trim() === ""
    || (field.tagName === "SELECT" && /^\s*--.*--\s*$/.test(field.selectedOptions[0]?.textContent || ""));
  const hasCriteria = (scope) => [...scope.querySelectorAll(fields)].some((field) => !isEmpty(field));
  const stop = (event) => {
    event.preventDefault();
    event.stopImmediatePropagation();
    if (!dialog.open) dialog.showModal();
  };
  document.addEventListener("submit", (event) => {
    const form = event.target.closest("form[data-needs-criteria]");
    if (form && !hasCriteria(form)) stop(event);
  }, true);
  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-criteria-search]");
    const scope = button?.closest("[data-needs-criteria]");
    if (scope && !hasCriteria(scope)) stop(event);
  }, true);
})();
