const mda = document.querySelector("#opt-mda");
const branch = document.querySelector("#opt-branch");
const branchLookup = document.querySelector("#branch-lookup");
const branchLabel = document.querySelector("#opt-branch-label");
const branchMessage = document.querySelector("#branch-message");
// GSA's branches. GFZA's are not known yet, so its dropdown has only "-- Select One --".
const mdaBranchOptions = {
  GSA: [["AFO1", "AFLAO"], ["CUHQ", "CUSTOMS HEADQUARTERS"], ["ELU1", "ELUBO"], ["KIA1", "KIA"], ["KMS1", "KUMASI"], ["TKD1", "TAKORADI"], ["TMA1", "TEMA"]],
  GFZA: [],
};

// MDA Branch is a customs office search until an MDA is chosen, then that MDA's dropdown.
mda.addEventListener("change", () => {
  branchMessage.hidden = true;
  const options = mdaBranchOptions[mda.value];
  branchLookup.hidden = Boolean(options);
  branch.hidden = !options;
  branchLabel.htmlFor = options ? "opt-branch" : "opt-branch-code";
  branch.replaceChildren(new Option("-- Select One --", ""), ...(options || []).map(([code, name]) => new Option(name, code)));
});

// Importer Code search, as on the UCR: a TIN of at least 11 characters, looked up in the training directory.
const partyDialog = document.querySelector("#opt-party-dialog");
const partyResults = document.querySelector("#opt-party-results");
const errorDialog = document.querySelector("#opt-lookup-error");
let partyMatches = [];
function showLookupError(message) {
  document.querySelector("#opt-error-message").textContent = message;
  errorDialog.showModal();
}
function chooseImporter() {
  const record = partyMatches[Number(partyResults.querySelector("input:checked")?.value)];
  if (!record) return;
  document.querySelector("#opt-importer").value = record.code;
  document.querySelector("#opt-importer-name").value = record.name;
  document.querySelector("#opt-address").value = record.address;
  partyDialog.close();
}
document.querySelector("#opt-importer").addEventListener("input", () => { document.querySelector("#opt-importer-name").value = ""; });
document.querySelector("#opt-importer-search").addEventListener("click", async () => {
  const code = document.querySelector("#opt-importer").value.trim().toUpperCase();
  if (code.length < 11) {
    showLookupError("The code entered is an invalid code.( input at least 11 characters)");
    return;
  }
  try {
    const response = await fetch(`${window.optStakeholderLookupUrl}?code=${encodeURIComponent(code)}`, { headers: { Accept: "application/json" } });
    const data = await response.json();
    if (!response.ok) { showLookupError(data.error); return; }
    partyMatches = data.results;
    partyResults.replaceChildren();
    partyMatches.forEach((record, index) => {
      const row = document.createElement("tr");
      row.className = "is-pickable";
      const pick = document.createElement("td");
      const radio = document.createElement("input");
      radio.type = "radio";
      radio.name = "opt-party-choice";
      radio.value = String(index);
      radio.checked = index === 0;
      pick.append(radio);
      row.append(pick);
      [record.code, record.description, record.name].forEach((value) => {
        const cell = document.createElement("td");
        cell.textContent = value;
        row.append(cell);
      });
      row.addEventListener("click", () => { radio.checked = true; chooseImporter(); });
      partyResults.append(row);
    });
    partyDialog.showModal();
  } catch {
    showLookupError("The training directory could not be reached. Please try again.");
  }
});
document.querySelector("#opt-party-choose").addEventListener("click", chooseImporter);
document.querySelector("#opt-party-close").addEventListener("click", () => partyDialog.close());
document.querySelector("#opt-error-close").addEventListener("click", () => errorDialog.close());
document.querySelector("#opt-error-ok").addEventListener("click", () => errorDialog.close());

const productRows = document.querySelector("#product-group-rows");
let productCount = 0;
document.querySelector("#add-product-group").addEventListener("click", () => {
  if (mda.value === "GSA") return;
  productRows.querySelector(".product-empty")?.remove();
  productCount += 1;
  const row = document.createElement("tr");
  row.innerHTML = `<td>${productCount}</td><td><div class="lookup document-type-field"><input class="input" aria-label="Product group code ${productCount}"><button class="icon-btn" type="button" aria-label="Search product group ${productCount}"><svg class="icon"><use href="#i-search"></use></svg></button></div></td><td><input class="input" aria-label="Product group fee ${productCount}" type="number" min="0" step="0.01"></td><td><input class="input" aria-label="Currency ${productCount}" value="GHS" readonly></td><td><button class="btn btn--secondary document-delete-button" style="min-height:32px;padding:0 12px;font-size:13px" type="button">Delete</button></td>`;
  row.querySelector(".document-delete-button").addEventListener("click", () => {
    row.remove();
    if (!productRows.children.length) productRows.innerHTML = `<tr class="product-empty empty-row"><td colspan="5">No data found.</td></tr>`;
  });
  productRows.appendChild(row);
});

document.querySelector("#save-opt").addEventListener("click", () => {
  const message = document.querySelector("#opt-message");
  message.hidden = false;
  message.textContent = "Frontend preview saved for review only. No Opt In/Out request was submitted.";
});

document.querySelector("#submit-opt").addEventListener("click", () => {
  const products = [...document.querySelectorAll(".gsa-product-row")].map((row) => ({
    name: row.querySelector(".gsa-product-name").value,
    fee: row.querySelector(".gsa-product-fee").value,
  })).filter((product) => product.name && product.fee);
  if (mda.value !== "GSA" || !products.length) {
    const message = document.querySelector("#opt-message");
    message.hidden = false;
    message.textContent = "Select GSA and choose at least one Product Group before submitting.";
    return;
  }
  const record = {optNo: `OPTGSA-SIM-${Date.now().toString().slice(-8)}`, products};
  localStorage.setItem("icumsSimulatorOptRecord", JSON.stringify(record));
  window.location.href = document.querySelector("#submit-opt").dataset.detailUrl;
});
