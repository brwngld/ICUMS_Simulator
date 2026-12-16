// The simulator's Warning popup (2026-12-16): a message with a Close button, e.g.
// "This TIN can not be issued with the GSA's Inspection Report." Replies that carry
// {"warning": true} are shown here instead of in an alert.
(() => {
  let dialog = null;
  function build() {
    dialog = document.createElement("dialog");
    dialog.className = "dialog";
    dialog.id = "sim-warning-dialog";
    dialog.setAttribute("aria-labelledby", "sim-warning-title");
    dialog.style.width = "min(440px, calc(100vw - 24px))";
    dialog.innerHTML = '<div class="dialog__card"><div class="dialog__head"><h2 id="sim-warning-title" class="form-title">Warning</h2>'
      + '<button class="icon-btn" type="button" data-close aria-label="Close warning"><svg class="icon"><use href="#i-x"></use></svg></button></div>'
      + '<p class="small" id="sim-warning-message"></p>'
      + '<div class="dialog__actions"><button class="btn btn--secondary" type="button" data-close>Close</button></div></div>';
    dialog.querySelectorAll("[data-close]").forEach((button) => button.addEventListener("click", () => dialog.close()));
    // Inside the page's content, where the simulator's dialog styles apply.
    (document.querySelector("#main-content") || document.querySelector("main") || document.body).append(dialog);
  }
  window.showSimWarning = (message) => {
    if (!dialog) build();
    dialog.querySelector("#sim-warning-message").textContent = message;
    if (!dialog.open) dialog.showModal();
  };
})();
