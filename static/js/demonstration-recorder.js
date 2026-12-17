/* Universal demonstration recorder — interaction capture.
 *
 * Served only on simulator pages whose server-side binding resolved to a live
 * recording in the capturing state (core.admin_dashboard._demonstration_recording),
 * so everything here runs inside an authorized context by construction — an
 * instructor's own demonstration, never a learner's session. The recorder works
 * on every simulator screen without per-page wiring: capture-phase listeners on
 * the document see controls added after load as readily as those in the
 * original markup.
 *
 * Evidence rules: what a control is (stable semantic identity, visible label),
 * what was done to it (activated, chosen, toggled, completed, picked,
 * submitted) and — because every value in a demonstration is fictional
 * training data the guide must show — the value it was left with. Values the
 * page fills in by itself (a lookup pick, a calculated total) are recorded
 * too, marked with where they came from. Controls whose names suggest secrets
 * — passwords, tokens, credentials, card data — are still skipped entirely.
 * The page's route name arrives from the server's own render; it travels as
 * context and is never treated as proof of the originating screen.
 *
 * Delivery: a single-flight FIFO queue flushes in bounded batches, with one
 * idempotency key per event so a lost response can be retried without
 * duplicates. pagehide flushes through fetch keepalive, so the last batch
 * survives navigation and tab close. A refusal (403) disables the recorder for
 * the rest of the page — silently, exactly like every other demonstration
 * boundary: recording never interrupts the instructor's browsing.
 */
(function () {
  "use strict";

  var script = document.getElementById("demonstration-recorder");
  if (!script || script.getAttribute("data-active") === "1") return;
  script.setAttribute("data-active", "1");

  var endpoint = script.getAttribute("data-endpoint") || "";
  var csrfToken = script.getAttribute("data-csrf") || "";
  var pageRoute = script.getAttribute("data-route") || "";
  if (!endpoint || !window.fetch) return;

  var FLUSH_SIZE = 20;        /* pending events that trigger a flush */
  var FLUSH_DELAY = 2000;     /* …or this many ms after the first pending one */
  var BATCH_LIMIT = 40;       /* the server's own batch ceiling */
  var QUEUE_LIMIT = 60;       /* bounded memory: beyond this, new events drop */
  var MAX_ATTEMPTS = 3;       /* transport retries per batch, then it drops */
  var TEXT_LIMIT = 120;       /* the server's bound for names and labels */
  var VALUE_LIMIT = 500;      /* the server's bound for a field value */

  var queue = [];
  var sending = false;
  var flushTimer = null;
  var disabled = false;

  /* Controls whose name, id or placeholder suggests a secret are never
     recorded — not even as "completed". */
  var SENSITIVE = /pass(word|wd)?|secret|token|csrf|auth|credential|api[-_]?key|card|cvv|cvc|ssn|social[-_]?sec|pin\b/i;

  var CLICKABLE = "button, a[href], [role='button'], input[type='button'], input[type='submit'], input[type='reset'], summary";
  var FIELDS = "input, select, textarea";
  var SECTION = "section, fieldset, dialog, .cargo-panel";
  var HEADING = "legend, h1, h2, h3";

  /* --- Capture scope: the simulator's own surfaces. The Unfold sidebar and
         admin chrome around a simulator page are not the demonstration. --- */
  function inScope(element) {
    if (!element || !element.closest) return false;
    if (element.closest(".sim-page") || element.closest(".sim-brandbar")) return true;
    /* Lookup and confirmation dialogs render after the page content, outside
       .sim-page; they are still the simulator's own. */
    var dialog = element.closest("dialog");
    return Boolean(dialog && !dialog.closest("#nav-sidebar, #header-inner"));
  }

  function tagName(element) {
    return element && element.tagName ? String(element.tagName).toLowerCase() : "";
  }

  function clip(text, limit) {
    text = String(text || "").replace(/\s+/g, " ").replace(/[\u0000-\u001f\u007f]/g, "").trim();
    limit = limit || TEXT_LIMIT;
    return text.length > limit ? text.slice(0, limit) : text;
  }

  function textOf(node) {
    return node ? clip(node.textContent) : "";
  }

  /* --- Labels: what the control shows the instructor. Explicit labelling
         first; then the label the layout places beside the control (the
         simulator's forms pair <label>Text</label><input> as siblings, or a
         header cell beside a data cell); then the control's own text. --- */
  function explicitLabel(element) {
    var text = element.getAttribute("aria-label") || element.getAttribute("title") || "";
    if (!text) {
      var labelledby = element.getAttribute("aria-labelledby");
      if (labelledby) text = textOf(document.getElementById(labelledby));
    }
    if (!text && element.labels && element.labels[0]) text = textOf(element.labels[0]);
    if (!text) {
      var id = element.getAttribute("id");
      if (id && window.CSS && CSS.escape) {
        var label = document.querySelector("label[for='" + CSS.escape(id) + "']");
        if (label) text = textOf(label);
      }
    }
    return clip(text);
  }

  function isLabelNode(node) {
    var tag = tagName(node);
    /* The BOE screens name a field with <div class="kv__label"> beside its
       <div class="kv__field">, not a <label>. */
    return tag === "label" || tag === "th" || tag === "dt"
      || Boolean(node.classList && node.classList.contains("kv__label"));
  }

  function layoutLabel(element) {
    var node = element;
    for (var level = 0; level < 3 && node; level++) {
      var sibling = node.previousElementSibling;
      while (sibling) {
        if (isLabelNode(sibling) && !sibling.querySelector(FIELDS)) return textOf(sibling);
        sibling = sibling.previousElementSibling;
      }
      /* A data cell takes its column header when no row label precedes it. */
      if (tagName(node) === "td") {
        var table = node.closest("table");
        var head = table && table.tHead && table.tHead.rows[0];
        if (head && head.cells[node.cellIndex]) return textOf(head.cells[node.cellIndex]);
      }
      var parent = node.parentElement;
      if (!parent || parent.matches(SECTION + ", form, table, .sim-page")) break;
      node = parent;
    }
    return "";
  }

  function labelOf(element) {
    var text = explicitLabel(element);
    if (!text && tagName(element) !== "input" && tagName(element) !== "select" && tagName(element) !== "textarea") text = textOf(element);
    if (!text && element.matches && element.matches(FIELDS)) text = layoutLabel(element);
    if (!text) text = textOf(element);
    if (!text) text = element.getAttribute("placeholder") || "";
    return clip(text);
  }

  /* The heading of the part of the form a control sits in ("Exporter",
     "Consignment Details"): it tells two "Country" fields apart and names the
     step. Forms often divide one large section with headings, so this is the
     nearest heading *before* the control in reading order — within its dialog
     when it sits in one, otherwise within the page outside every dialog. */
  function sectionOf(element) {
    if (!element.closest) return "";
    var dialog = element.closest("dialog");
    var root = dialog || element.closest(".sim-page") || element.closest(".sim-brandbar");
    if (!root) return "";
    var found = "";
    Array.prototype.forEach.call(root.querySelectorAll(HEADING), function (heading) {
      if (!dialog && heading.closest("dialog")) return;
      if (heading.contains(element)) return;
      if (heading.compareDocumentPosition(element) & Node.DOCUMENT_POSITION_FOLLOWING) {
        var text = textOf(heading);
        if (text) found = text;
      }
    });
    return found;
  }

  /* --- Stable semantic identity, in order of preference: the control's own
         id; an explicit recording id; its name inside its form; its section
         and label (with an occurrence number when the same pair repeats);
         only as a last resort a short structural path. Never coordinates.
         Everything but the last survives layout changes. --- */
  function identityOf(element) {
    var id = element.getAttribute("id");
    if (id) return "#" + id;
    var marked = element.getAttribute("data-rec-id");
    if (marked) return "[data-rec-id=" + marked + "]";
    var name = element.getAttribute("name");
    if (name) {
      var form = element.closest ? element.closest("form") : null;
      var formName = form ? (form.getAttribute("id") || form.getAttribute("name") || "") : "";
      return (formName ? "form:" + formName + " " : "") + "[name=" + name + "]";
    }
    var semantic = semanticIdentity(element);
    return semantic || structuralPath(element);
  }

  function semanticKey(element) {
    var label = labelOf(element);
    if (!label) return "";
    var section = sectionOf(element);
    return kindOf(element) + ":" + (section ? section + " › " : "") + label;
  }

  function semanticIdentity(element) {
    var key = semanticKey(element);
    if (!key) return "";
    var selector = element.matches(FIELDS) ? FIELDS : CLICKABLE;
    var root = element.closest("dialog") || element.closest(".sim-page") || element.closest(".sim-brandbar") || document;
    var occurrence = 0;
    var total = 0;
    Array.prototype.forEach.call(root.querySelectorAll(selector), function (other) {
      if (semanticKey(other) !== key) return;
      total++;
      if (other === element) occurrence = total;
    });
    return clip("sem:" + key + (total > 1 ? " [" + occurrence + "]" : ""));
  }

  function structuralPath(element) {
    var parts = [];
    var node = element;
    var depth = 0;
    while (node && node.nodeType === 1 && depth < 6) {
      if (node.getAttribute && node.getAttribute("id")) {
        parts.unshift("#" + node.getAttribute("id"));
        return parts.join(" > ");
      }
      var tag = tagName(node);
      var index = 1;
      var sibling = node;
      while ((sibling = sibling.previousElementSibling)) {
        if (tagName(sibling) === tag) index++;
      }
      parts.unshift(tag + ":nth-of-type(" + index + ")");
      node = node.parentElement;
      depth++;
    }
    return parts.join(" > ");
  }

  /* --- Values. A select reports its chosen option; a toggle its state; any
         other field the text it was left with. Demonstration data is
         fictional, so the value is the guide's content, not a secret. --- */
  function selectionOf(element) {
    if (tagName(element) === "select") {
      var option = element.options && element.options[element.selectedIndex];
      return option ? clip(option.label || option.value) : "";
    }
    if (element.type === "checkbox") {
      return element.checked ? (element.value && element.value !== "on" ? element.value : "checked") : "unchecked";
    }
    if (element.type === "radio") {
      return element.checked ? (element.value || "checked") : "";
    }
    return "";
  }

  function valueOf(element) {
    var tag = tagName(element);
    if (tag === "select" || element.type === "checkbox" || element.type === "radio") return selectionOf(element);
    if (element.type === "file") {
      return Array.prototype.map.call(element.files || [], function (file) { return file.name; }).join(", ");
    }
    return String(element.value || "").slice(0, VALUE_LIMIT);
  }

  function kindOf(element) {
    switch (tagName(element)) {
      case "select": return "select";
      case "textarea": return "textarea";
      case "a": return "link";
      case "tr": return "row";
      case "input": {
        var type = String(element.getAttribute("type") || "text").toLowerCase();
        if (type === "checkbox") return "checkbox";
        if (type === "radio") return "radio";
        if (type === "search") return "search";
        if (type === "file") return "file";
        if (type === "button" || type === "submit" || type === "reset") return "button";
        return "input";
      }
      case "form": return "form";
      default: return "button";
    }
  }

  function isSensitive(element) {
    var probe = [
      element.getAttribute("name"), element.getAttribute("id"),
      element.getAttribute("aria-label"), element.getAttribute("placeholder"),
    ].join(" ");
    return SENSITIVE.test(probe) || element.type === "password";
  }

  /* A field whose value belongs in the guide: visible-form data, not plumbing
     (hidden ids, buttons) and not a secret. */
  function isValueField(element) {
    if (!element || !element.matches || !element.matches(FIELDS)) return false;
    var type = String(element.getAttribute("type") || "text").toLowerCase();
    if (type === "hidden" || type === "button" || type === "submit" || type === "reset" || type === "image") return false;
    return inScope(element) && !isSensitive(element);
  }

  /* One innermost actionable control per click: spans inside buttons resolve
     to the button; checkboxes and radios resolve to nothing here — the change
     event records that toggle once, so one user action never yields two. */
  function clickableFrom(target) {
    if (!target || !target.closest) return null;
    var control = target.closest(CLICKABLE);
    if (!control) return null;
    if (control.type === "checkbox" || control.type === "radio") return null;
    return control;
  }

  /* A lookup pick: a row in a code list or result table that a page script
     turns into a choice. Rows carry no button, so they need their own rule:
     any table-body row inside a dialog, or a row the page made focusable, or
     one carrying a data code. */
  function pickRowFrom(target) {
    if (!target || !target.closest) return null;
    if (target.closest(CLICKABLE + ", " + FIELDS)) {
      /* A control inside the row speaks for itself — except a radio, which is
         how some result tables mark the chosen row. */
      if (!(target.type === "radio")) return null;
    }
    var row = target.closest("tbody tr");
    if (!row || !inScope(row)) return null;
    var picked = row.closest("dialog") || row.tabIndex >= 0 || row.hasAttribute("data-code") ||
      row.querySelector("[data-ucr], td.ucr-pick-cell");
    return picked ? row : null;
  }

  function rowText(row) {
    var cells = Array.prototype.map.call(row.cells || [], function (cell) { return clip(cell.textContent); })
      .filter(function (text) { return text; });
    return clip(cells.join(" · "));
  }

  function pickListName(row) {
    var dialog = row.closest("dialog");
    if (dialog) {
      var labelledby = dialog.getAttribute("aria-labelledby");
      var title = labelledby ? textOf(document.getElementById(labelledby)) : "";
      if (title) return title;
      var heading = dialog.querySelector(HEADING);
      if (heading) return textOf(heading);
    }
    return sectionOf(row);
  }

  function pickIdentity(row) {
    var holder = row.closest("dialog") || row.closest("table");
    var id = holder && holder.getAttribute("id");
    return id ? "#" + id + " row" : "sem:row:" + pickListName(row);
  }

  function uuid() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    var bytes = new Uint8Array(16);
    crypto.getRandomValues(bytes);
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    var hex = [];
    for (var i = 0; i < 16; i++) hex.push((bytes[i] + 0x100).toString(16).slice(1));
    return hex.slice(0, 4).join("") + "-" + hex.slice(4, 6).join("") + "-" + hex.slice(6, 8).join("") +
      "-" + hex.slice(8, 10).join("") + "-" + hex.slice(10, 16).join("");
  }

  function enqueue(item) {
    if (disabled || queue.length >= QUEUE_LIMIT) return;
    item.idempotency_key = uuid();
    item.at = Date.now();   /* when it happened; the batch's sent_at puts it on the server's clock */
    if (pageRoute) item.route_name = pageRoute;
    queue.push(item);
    if (queue.length >= FLUSH_SIZE) flush();
    else if (!flushTimer) flushTimer = setTimeout(flush, FLUSH_DELAY);
  }

  function flush() {
    if (flushTimer) { clearTimeout(flushTimer); flushTimer = null; }
    if (disabled || sending || !queue.length) return;
    var batch = queue.splice(0, BATCH_LIMIT);
    post(batch, 1);
  }

  function post(batch, attempt) {
    sending = true;
    /* Stamped at each attempt, so a retried batch's events keep their real age. */
    var body = JSON.stringify({ events: batch, sent_at: Date.now() });
    fetch(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken },
      credentials: "same-origin",
      body: body,
      keepalive: true,
    }).then(function (response) {
      sending = false;
      if (response.status === 403 || response.status === 401) { disable(); return; }
      if (!response.ok) retryOrDrop(batch, attempt);   /* 503s retry; 400s drop */
      else if (queue.length) flush();
    }).catch(function () {
      /* A network failure is not a response: release the single flight so a
         dropped batch can never stall every later flush on the page. */
      sending = false;
      retryOrDrop(batch, attempt);
    });
  }

  function retryOrDrop(batch, attempt) {
    if (attempt >= MAX_ATTEMPTS) {
      if (queue.length) flush();   /* bounded: drop this batch, keep the rest moving */
      return;
    }
    sending = true;   /* hold the line: a retry keeps its place ahead of later batches */
    setTimeout(function () {
      if (disabled) { sending = false; return; }
      post(batch, attempt + 1);
    }, 400 * attempt);
  }

  function disable() {
    disabled = true;
    queue = [];
    if (flushTimer) { clearTimeout(flushTimer); flushTimer = null; }
  }

  /* --- Field values the instructor did not type. A lookup pick, a "same as
         importer" box or a calculation writes fields by script, which fires
         no change event. The recorder keeps the last value it accounted for
         per field and, after every action, records any field that moved
         without one — attributed to the pick that just happened, if any. --- */
  var known = typeof WeakMap === "function" ? new WeakMap() : null;
  var ready = false;
  var lastPickAt = 0;

  function fieldsInScope() {
    var found = [];
    Array.prototype.forEach.call(document.querySelectorAll(".sim-page " + FIELDS + ", .sim-brandbar " + FIELDS + ", dialog " + FIELDS), function (field) {
      if (isValueField(field)) found.push(field);
    });
    return found;
  }

  function snapshot() {
    if (!known) return;
    fieldsInScope().forEach(function (field) { known.set(field, valueOf(field)); });
    ready = true;
  }

  function fieldEvent(field, action, source) {
    var item = {
      action: action,
      control_kind: kindOf(field),
      control_id: identityOf(field),
      label: labelOf(field),
    };
    var selection = selectionOf(field);
    if (selection) {
      item.selection = selection;
    } else {
      var value = valueOf(field);
      if (value) item.value = value;
    }
    if (source) item.source = source;
    var section = sectionOf(field);
    if (section) item.section = section;
    return item;
  }

  /* ``leaving`` is the page going away: a value still sitting in the focused
     field is then the instructor's last word on it, typed or not. */
  function sweep(leaving) {
    if (disabled || !known || !ready) return;
    var source = Date.now() - lastPickAt < 1500 ? "lookup" : "script";
    fieldsInScope().forEach(function (field) {
      var now = valueOf(field);
      if (!known.has(field)) { known.set(field, now); return; }   /* a field that just appeared */
      if (known.get(field) === now) return;
      var typing = field === document.activeElement && !field.readOnly;
      /* The field being typed in is still the instructor's: its change event
         will speak for it when they leave it. */
      if (typing && source === "script" && !leaving) return;
      known.set(field, now);
      /* The other radios of a group fall silent when one is chosen; the chosen
         one is the event. */
      if (field.type === "radio" && !field.checked) return;
      var tag = tagName(field);
      var action = tag === "select" ? "choose" : (field.type === "checkbox" || field.type === "radio") ? "toggle" : "complete";
      enqueue(fieldEvent(field, action, leaving && typing ? "" : source));
    });
  }

  function sweepSoon() {
    setTimeout(sweep, 0);
    setTimeout(sweep, 400);   /* lookups that fetch before they fill */
  }

  /* --- Capture: one listener per event type, on the document, in the capture
         phase. Dynamic interfaces need no re-wiring, and no page handler can
         prevent these observations. --- */

  document.addEventListener("click", function (event) {
    if (disabled) return;
    var row = pickRowFrom(event.target);
    if (row) {
      lastPickAt = Date.now();
      enqueue({
        action: "pick",
        control_kind: "row",
        control_id: clip(pickIdentity(row)),
        label: clip(pickListName(row)),
        selection: rowText(row),
      });
      sweepSoon();
      return;
    }
    var control = clickableFrom(event.target);
    if (!control || !inScope(control) || isSensitive(control)) { sweepSoon(); return; }
    sweep();   /* anything filled before this click is recorded before it */
    enqueue({
      action: "activate",
      control_kind: kindOf(control),
      control_id: identityOf(control),
      label: labelOf(control),
    });
    sweepSoon();
  }, true);

  document.addEventListener("change", function (event) {
    if (disabled) return;
    var control = event.target;
    if (!control || control.nodeType !== 1 || !isValueField(control)) return;
    var tag = tagName(control);
    var action = tag === "select" ? "choose" :
      (control.type === "checkbox" || control.type === "radio") ? "toggle" : "complete";
    if (action === "toggle" && control.type === "radio" && !control.checked) return;
    if (known) known.set(control, valueOf(control));
    enqueue(fieldEvent(control, action, ""));
    sweepSoon();   /* a choice that fills or resets other fields */
  }, true);

  /* Enter in a field that is not inside a form runs the page's own search;
     inside a form the browser's submit event records it instead. */
  document.addEventListener("keydown", function (event) {
    if (disabled || event.key !== "Enter") return;
    var field = event.target;
    if (!isValueField(field) || tagName(field) !== "input" || field.closest("form")) return;
    if (known && known.get(field) !== valueOf(field)) {
      known.set(field, valueOf(field));
      enqueue(fieldEvent(field, "complete", ""));
    }
    enqueue({
      action: "submit",
      control_kind: kindOf(field),
      control_id: identityOf(field),
      label: labelOf(field),
    });
    sweepSoon();
  }, true);

  document.addEventListener("submit", function (event) {
    if (disabled) return;
    var form = event.target;
    if (!form || tagName(form) !== "form" || !inScope(form)) return;
    sweep();
    enqueue({
      action: "submit",
      control_kind: "form",
      control_id: identityOf(form),
    });
  }, true);

  /* Page scripts settle their initial values on load; the baseline is what
     the instructor found, so only what changes after it is recorded. */
  if (document.readyState === "complete") setTimeout(snapshot, 0);
  else window.addEventListener("load", function () { setTimeout(snapshot, 0); });

  /* --- Delivery: single-flight FIFO keeps arrival order equal to observation
         order; the server's sequence counter then serializes batches against
         navigations and record outcomes on the one timeline. pagehide and
         hidden tabs flush through keepalive requests that survive unload. --- */

  function flushNow() {
    sweep(true);   /* a value typed and left in place still belongs to the guide */
    if (!disabled && queue.length) {
      var batch = queue.splice(0, Math.min(queue.length, BATCH_LIMIT));
      try {
        fetch(endpoint, {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken },
          credentials: "same-origin",
          body: JSON.stringify({ events: batch, sent_at: Date.now() }),
          keepalive: true,
        });
      } catch (error) { /* unloading: nothing further is possible */ }
    }
  }

  window.addEventListener("pagehide", flushNow);
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "hidden") flushNow();
  });
})();
