// BOE form lookups (2026-12-11): each search button beside a code box opens one
// Common Code dialog. Ports and customs offices are searched on the server;
// countries come from the page's country list. Clicking a row fills the code
// and its name, as in ICUMS.
(() => {
  const dialog = document.querySelector("#boe-code-dialog");
  if (!dialog) return;
  const results = dialog.querySelector("#boe-code-results");
  const title = dialog.querySelector("#boe-code-title");
  const descHead = dialog.querySelector("#boe-code-desc-head");
  const codeFilter = dialog.querySelector("#boe-code-filter-code");
  const nameFilter = dialog.querySelector("#boe-code-filter-name");
  const pager = dialog.querySelector("#boe-code-pagination");
  const pageSize = 10;
  let kind = "port";
  let target = null;
  let page = 1;

  const countries = [...(document.querySelector("#country-options")?.options || [])]
    .map((option) => ({ code: option.value, name: option.textContent.trim() }));

  const sources = {
    port: { title: "Common Code", description: "Location Name Code", url: () => window.boePortSearchUrl },
    office: { title: "Customs Office", description: "", url: () => window.boeOfficeSearchUrl },
    country: { title: "Common Code", description: "Country Code", url: null },
    currency: { title: "Common Code", description: "Currency Code", url: null, local: () => (window.boeCurrencies || []).map(([code, name]) => ({ code, name })) },
    document: { title: "Common Code", description: "Document Type", url: null, local: () => (window.boeDocumentCodes || []).map(([code, name]) => ({ code, name })) },
    zone: { title: "Common Code", description: "Zone", url: null, local: () => (window.boeZones || []).map(([code, name]) => ({ code, name })) },
    regime: { title: "Common Code", description: "Regime(Customs) Code", url: null, local: () => (window.boeRegimes || []).map(([code, name]) => ({ code, name })) },
    tax: { title: "Common Code", description: "Tax Code", url: null, local: () => (window.boeTaxCodes || []).map(([code, name]) => ({ code, name })) },
    hs: { title: "HS Code", description: "", url: () => window.boeHsSearchUrl,
      params: (code, name, page) => ({ code: code.replace(/\D/g, ""), description: name, page }),
      map: (row) => ({ code: row.full_code || row.code, name: row.description }) },
    cpc: { title: "CPC", description: "", url: () => window.boeCpcSearchUrl,
      params: (code, name, page) => ({ regime: window.boeRegimeCode || "", code, description: name, page }),
      map: (row) => ({ code: row.code, name: row.description }) },
    area: { title: "Company", company: true, url: () => window.boeAreaSearchUrl },
    location: { title: "Company", company: true, url: () => window.boeLocationSearchUrl },
    master: { title: "Master BL", description: "", url: () => window.cargoMasterSearchUrl },
  };

  function message(text) {
    results.replaceChildren();
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 4;
    cell.className = "empty-row";
    cell.textContent = text;
    row.append(cell);
    results.append(row);
  }

  function choose(item) {
    if (!target) return;
    if (target.codeOnly) {
      // Only the code is filled (a master BL number on BL & Manifests).
      target.codeOnly.value = item.code;
      target.codeOnly.dispatchEvent(new Event("change", { bubbles: true }));
      dialog.close();
      return;
    }
    if (target.combined) {
      // One box holding "[CODE] Name" (BL & Manifests).
      target.combined.value = `[${item.code}] ${item.name}`;
      target.combined.dispatchEvent(new Event("change", { bubbles: true }));
      dialog.close();
      return;
    }
    target.code.value = item.code;
    target.name.value = item.name;
    target.name.dispatchEvent(new Event("change", { bubbles: true }));
    dialog.close();
  }

  function draw(items, total, pageCount, offset) {
    results.replaceChildren();
    if (!items.length) message("No data found.");
    const description = sources[kind].description;
    items.forEach((item, index) => {
      const row = document.createElement("tr");
      row.tabIndex = 0;
      const shown = kind === "port" && item.country_name ? `${item.name} - ${item.country_name}` : item.name;
      const cells = [String(offset + index + 1), item.code, shown];
      if (sources[kind].company) cells.push(item.address || "");
      else if (description) cells.push(description);
      cells.forEach((value) => {
        const cell = document.createElement("td");
        cell.textContent = value;
        row.append(cell);
      });
      row.addEventListener("click", () => choose(item));
      row.addEventListener("keydown", (event) => { if (event.key === "Enter") choose(item); });
      results.append(row);
    });
    window.drawDialogPager?.(pager, { total, page, pageCount, onPage: (next) => { page = next; search(); } });
  }

  async function search() {
    const code = codeFilter.value.trim();
    const name = nameFilter.value.trim();
    if (kind === "country" || sources[kind].local) {
      const list = sources[kind].local ? sources[kind].local() : countries;
      const found = list.filter((item) =>
        (!code || item.code.toUpperCase().includes(code.toUpperCase()))
        && (!name || item.name.toLowerCase().includes(name.toLowerCase())));
      const pageCount = Math.max(1, Math.ceil(found.length / pageSize));
      page = Math.min(page, pageCount);
      draw(found.slice((page - 1) * pageSize, page * pageSize), found.length, pageCount, (page - 1) * pageSize);
      return;
    }
    message("Loading…");
    try {
      const source = sources[kind];
      const query = new URLSearchParams(source.params ? source.params(code, name, String(page)) : { code, name, page: String(page) });
      const response = await fetch(`${source.url()}?${query}`, { headers: { Accept: "application/json" } });
      if (!response.ok) throw new Error("search failed");
      const data = await response.json();
      page = data.page;
      draw((data.results || []).map(source.map || ((row) => row)), data.total, data.page_count, (data.page - 1) * pageSize);
    } catch (_error) {
      message("The list could not be loaded. Please try again.");
    }
  }

  // Delegated, so rows added later (User Defined Attached Documents) work too.
  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-boe-lookup]");
    if (!button || button.disabled) return;
    kind = button.dataset.boeLookup;
    const combined = button.dataset.combinedField ? document.getElementById(button.dataset.combinedField) : null;
    const codeOnly = button.dataset.codeOnlyField ? document.getElementById(button.dataset.codeOnlyField) : null;
    target = codeOnly ? { codeOnly } : combined ? { combined } : {
      code: document.getElementById(button.dataset.codeField),
      name: document.getElementById(button.dataset.nameField),
    };
    if (!combined && !codeOnly && (!target.code || !target.name)) return;
    const company = Boolean(sources[kind].company);
    title.textContent = sources[kind].title;
    dialog.querySelector("#boe-code-code-head").textContent = company ? "Company Code" : "Code";
    dialog.querySelector("#boe-code-name-head").textContent = company ? "Company Name" : "Code Name";
    descHead.textContent = company ? "Company Address" : "Code Description";
    descHead.hidden = !company && !sources[kind].description;
    dialog.querySelector('label[for="boe-code-filter-code"]').textContent = company ? "Company Code" : "Code";
    dialog.querySelector('label[for="boe-code-filter-name"]').textContent = company ? "Company Name" : "Code Name";
    codeFilter.value = codeOnly ? codeOnly.value.trim() : combined ? (combined.value.match(/^\[([^\]]*)\]/)?.[1] || "") : target.code.value.trim();
    nameFilter.value = "";
    page = 1;
    search();
    dialog.showModal();
  });
  // Typing a code and pressing Tab fills its name when the code exists, as on
  // the UCR and application forms; anything else clears the name.
  const countryNames = new Map(countries.map((item) => [item.code.toUpperCase(), item.name]));
  async function resolve(lookup, code) {
    if (lookup === "country") return countryNames.get(code) || "";
    if (sources[lookup].local) return sources[lookup].local().find((item) => item.code.toUpperCase() === code)?.name || "";
    try {
      const source = sources[lookup];
      const query = new URLSearchParams(source.params ? source.params(code, "", "1") : { code });
      const response = await fetch(`${source.url()}?${query}`, { headers: { Accept: "application/json" } });
      if (!response.ok) return "";
      const data = await response.json();
      return (data.results || []).map(source.map || ((row) => row)).find((row) => String(row.code).toUpperCase() === code)?.name || "";
    } catch (_error) {
      return "";
    }
  }
  function bindLookup(button) {
    if (!button) return;
    const codeField = document.getElementById(button.dataset.codeField);
    const nameField = document.getElementById(button.dataset.nameField);
    if (!codeField || !nameField || codeField.readOnly) return;
    codeField.addEventListener("input", () => { nameField.value = ""; });
    // A saved code whose name isn't stored (e.g. Customs Area) shows its name on load.
    if (codeField.value.trim() && !nameField.value.trim()) {
      resolve(button.dataset.boeLookup, codeField.value.trim().toUpperCase()).then((name) => { if (!nameField.value) nameField.value = name; });
    }
    codeField.addEventListener("change", async () => {
      const code = codeField.value.trim().toUpperCase();
      codeField.value = code;
      nameField.value = code ? await resolve(button.dataset.boeLookup, code) : "";
      nameField.dispatchEvent(new Event("change", { bubbles: true }));
    });
  }
  document.querySelectorAll("[data-boe-lookup]").forEach(bindLookup);
  window.boeBindLookup = bindLookup;
  dialog.querySelector("#boe-code-close").addEventListener("click", () => dialog.close());
  dialog.querySelector("#boe-code-filter-submit").addEventListener("click", () => { page = 1; search(); });
  [codeFilter, nameFilter].forEach((field) => field.addEventListener("keydown", (event) => {
    if (event.key === "Enter") { event.preventDefault(); page = 1; search(); }
  }));
})();
