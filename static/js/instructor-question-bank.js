// Question bank page (assessment editor, 2026-12-11): filter the questions by
// lesson or module, search them, and open or close all their answers.
(() => {
  const bank = document.querySelector('[data-question-bank]');
  if (!bank) return;
  const groups = [...bank.querySelectorAll('[data-bank-group]')];
  const rows = [...bank.querySelectorAll('[data-bank-filter]')];
  const select = bank.querySelector('[data-bank-filter-select]');
  const search = bank.querySelector('[data-bank-search]');
  const toggle = bank.querySelector('[data-bank-toggle-all]');
  const questions = [...bank.querySelectorAll('[data-bank-question]')];
  let filter = 'all';

  const apply = () => {
    const words = (search?.value || '').trim().toLowerCase();
    groups.forEach((group) => {
      const inFilter = filter === 'all' || group.dataset.bankGroup === filter;
      let shown = 0;
      group.querySelectorAll('[data-bank-question]').forEach((question) => {
        const match = inFilter && (!words || question.textContent.toLowerCase().includes(words));
        question.closest('li').hidden = !match;
        if (match) shown += 1;
      });
      group.hidden = shown === 0;
    });
    rows.forEach((row) => row.setAttribute('aria-pressed', String(row.dataset.bankFilter === filter)));
    if (select) select.value = filter;
  };

  rows.forEach((row) => row.addEventListener('click', () => { filter = row.dataset.bankFilter; apply(); }));
  select?.addEventListener('change', () => { filter = select.value; apply(); });
  search?.addEventListener('input', apply);

  const syncToggle = () => {
    if (!toggle) return;
    const allOpen = questions.length > 0 && questions.every((question) => question.open);
    toggle.textContent = allOpen ? toggle.dataset.hideLabel : toggle.dataset.showLabel;
  };
  toggle?.addEventListener('click', () => {
    const open = !questions.every((question) => question.open);
    questions.forEach((question) => { question.open = open; });
    syncToggle();
  });
  questions.forEach((question) => question.addEventListener('toggle', syncToggle));
})();
