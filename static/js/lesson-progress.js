(() => {
  document.querySelectorAll('[data-completion-form]').forEach((form) => {
    form.addEventListener('submit', () => {
      const button = form.querySelector('button[type="submit"]');
      if (!button) return;
      button.disabled = true;
      button.setAttribute('aria-busy', 'true');
      button.textContent = 'Saving…';
    });
  });

  // Check response: one press sends the answer; the button stays off until the page answers.
  const checkButtons = () => document.querySelectorAll('[data-check-form] button[type="submit"]');
  document.querySelectorAll('[data-check-form]').forEach((form) => {
    form.addEventListener('submit', () => {
      const button = form.querySelector('button[type="submit"]');
      button.disabled = true;
      button.setAttribute('aria-busy', 'true');
    });
  });
  // Coming back with the browser's Back button can restore the page as it was left.
  window.addEventListener('pageshow', () => {
    checkButtons().forEach((button) => {
      button.disabled = false;
      button.removeAttribute('aria-busy');
    });
  });
})();
