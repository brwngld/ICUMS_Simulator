// Timed module tests and final exams (course builder plan, 2026-12-11): shows
// the time left and submits the answers when it runs out. The server keeps
// the real deadline and refuses late answers, so this is only the display.
(() => {
  const clock = document.querySelector("[data-deadline]");
  const form = document.getElementById("quiz-form");
  if (!clock || !form) return;
  const deadline = Date.parse(clock.dataset.deadline);
  let sent = false;
  const tick = () => {
    const left = Math.max(0, Math.round((deadline - Date.now()) / 1000));
    const minutes = Math.floor(left / 60);
    const seconds = String(left % 60).padStart(2, "0");
    clock.textContent = `${minutes}:${seconds}`;
    clock.classList.toggle("c-error", left <= 60);
    if (left === 0 && !sent) {
      sent = true;
      form.submit();
    }
  };
  tick();
  setInterval(tick, 1000);
})();
