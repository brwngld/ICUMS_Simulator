// Pay bills popup: enter the bill numbers, check what is owed, make the payment.
(() => {
  const dialog = document.querySelector("#pay-bills-dialog");
  if (!dialog) return;
  document.body.append(dialog);
  const form = dialog.querySelector("form");
  const numbers = form.elements.bills;
  const next = dialog.querySelector("#pay-bills-next");
  const back = dialog.querySelector("[data-pay-back]");
  const error = dialog.querySelector("#pay-bills-error");
  let step = "enter";

  function showError(message) {
    error.textContent = message;
    error.hidden = !message;
  }
  function show(name) {
    step = name;
    dialog.querySelectorAll("[data-pay-step]").forEach((part) => { part.hidden = part.dataset.payStep !== name; });
    next.textContent = { enter: "Check bills", review: "Make payment", done: "Close" }[name];
    next.disabled = false;
    back.hidden = name !== "review";
    showError("");
  }
  function open() {
    if (step === "done") numbers.value = "";
    show("enter");
    if (!dialog.open) dialog.showModal();
    numbers.focus();
  }
  async function send(url) {
    const response = await fetch(url, { method: "POST", body: new FormData(form), headers: { Accept: "application/json" } });
    // A signed-out session answers with the sign-in page instead of data.
    if (!(response.headers.get("content-type") || "").includes("json")) throw new Error("Refresh the page and sign in again.");
    const answer = await response.json();
    if (!response.ok) throw new Error(answer.error || "Something went wrong. Try again.");
    return answer;
  }
  // The taxes a General bill is made of.
  function breakdown(bill) {
    const part = dialog.querySelector("#pay-bills-tax-template").content.cloneNode(true);
    part.querySelector("summary").textContent = `Tax breakdown: ${bill.number}`;
    part.querySelector("tfoot th:last-child").textContent = bill.amount;
    part.querySelector("tbody").replaceChildren(...bill.taxes.map((tax) => {
      const row = document.createElement("tr");
      row.append(...["code", "name", "base", "tbc", "rate", "amount"].map((key) => {
        const cell = Object.assign(document.createElement("td"), { textContent: tax[key] });
        cell.style.padding = "6px 10px";
        if (["base", "rate", "amount"].includes(key)) cell.style.textAlign = "right";
        return cell;
      }));
      return row;
    }));
    return part;
  }
  function review(answer) {
    const rows = dialog.querySelector("#pay-bills-rows");
    rows.replaceChildren(...answer.bills.map((bill) => {
      const row = document.createElement("tr");
      const number = document.createElement("td");
      const name = Object.assign(document.createElement("strong"), { textContent: bill.number });
      name.style.whiteSpace = "nowrap";
      number.append(name);
      if (bill.problem) number.append(document.createElement("br"), Object.assign(document.createElement("span"), { className: "small c-error", textContent: bill.problem }));
      const amount = Object.assign(document.createElement("td"), { textContent: bill.amount });
      amount.style.textAlign = "right";
      row.append(number, ...[bill.type, bill.due].map((text) => Object.assign(document.createElement("td"), { textContent: text })), amount);
      return row;
    }));
    dialog.querySelector("#pay-bills-total").textContent = answer.total;
    dialog.querySelector("#pay-bills-taxes").replaceChildren(...answer.bills.filter((bill) => bill.taxes.length).map(breakdown));
    show("review");
    next.disabled = !answer.payable;
    if (!answer.payable) showError("Change or remove the bills that cannot be paid.");
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (step === "done") { dialog.close(); return; }
    next.disabled = true;
    showError("");
    try {
      if (step === "enter") {
        review(await send(dialog.dataset.checkUrl));
      } else {
        const answer = await send(dialog.dataset.payUrl);
        dialog.querySelector("#pay-bills-reference").textContent = answer.reference;
        dialog.querySelector("#pay-bills-amount").textContent = answer.amount;
        dialog.querySelector("#pay-bills-date").textContent = answer.paid_at;
        show("done");
      }
    } catch (problem) {
      showError(problem instanceof TypeError ? "The connection failed. Try again." : problem.message);
      next.disabled = false;
    }
  });
  back.addEventListener("click", () => { show("enter"); numbers.focus(); });
  dialog.querySelector("[data-pay-close]").addEventListener("click", () => dialog.close());
  document.querySelectorAll("[data-pay-open]").forEach((link) => link.addEventListener("click", (event) => { event.preventDefault(); open(); }));
})();
