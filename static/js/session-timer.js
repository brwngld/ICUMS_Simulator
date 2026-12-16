/* Sign-in idle countdown (accounts.idle_session, 2026-12-16).
   Counts down from the server's time left. Reset asks for 60 minutes. At zero it asks the server
   (a check that is not activity) whether time is really up, since another tab may have been
   active: if so the countdown carries on from the server's figure, otherwise the page reloads and
   the server shows you signed out. */
(() => {
  document.querySelectorAll("[data-account-session]").forEach((chip) => {
    const label = chip.querySelector("[data-session-left]");
    let deadline = Date.now() + Number(chip.dataset.seconds || 0) * 1000;
    let checking = false;
    const draw = async () => {
      const left = Math.max(0, Math.round((deadline - Date.now()) / 1000));
      label.textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
      if (left > 0 || checking) return;
      checking = true;
      const data = await fetch(chip.dataset.statusUrl, { headers: { Accept: "application/json" }, credentials: "same-origin" })
        .then((response) => response.json()).catch(() => ({ seconds_left: 0 }));
      if (data.seconds_left > 0) { deadline = Date.now() + data.seconds_left * 1000; checking = false; return; }
      window.location.reload();
    };
    setInterval(draw, 1000);
    draw();
    chip.querySelector("[data-session-reset]").addEventListener("click", async () => {
      const data = await fetch(chip.dataset.extendUrl, { method: "POST", headers: { "X-CSRFToken": chip.dataset.csrf, Accept: "application/json" }, credentials: "same-origin" })
        .then((response) => response.json()).catch(() => ({ seconds_left: 0 }));
      deadline = Date.now() + (data.seconds_left || 0) * 1000;
      draw();
    });
  });
})();
