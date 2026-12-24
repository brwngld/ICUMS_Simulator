/* The guided practical (2026-12-03): one step at a time beside the whole
 * simulator page.
 *
 * Every step names the control it is about (its recorder identity), the
 * value that goes in it and the screen it is on. The guide finds that control
 * inside the simulator frame (same origin), highlights it, and checks it in
 * the learner's own browser as they work: a field holding the right value, a
 * box ticked, a row picked in a popup, a button clicked, a screen opened. The
 * learner's values never leave the browser. A step that saves a record is
 * checked by the server's own Check my work instead.
 *
 * The learner's place is kept on the server (open / advance), so the lesson
 * resumes where they stopped. When they come back to a form that was never
 * saved, the guide steps back to the first field that still needs filling.
 *
 * Control identities are matched with the same rules the demonstration
 * recorder uses to name them (static/js/demonstration-recorder.js: labelOf,
 * sectionOf, kindOf, identityOf). Keep the two in step.
 */
(function () {
  "use strict";

  var root = document.querySelector("[data-guide]");
  var stepsNode = document.getElementById("guide-steps");
  if (!root || !stepsNode) return;
  var steps = JSON.parse(stepsNode.textContent || "[]");
  var frame = root.querySelector("[data-hyb-frame]");
  var $ = function (selector) { return root.querySelector(selector); };
  var all = function (selector) { return Array.prototype.slice.call(root.querySelectorAll(selector)); };

  var attemptBase = root.getAttribute("data-attempt-base") || "";
  var attempt = null;
  var attemptNode = document.getElementById("hybrid-attempt-data");
  if (attemptBase && attemptNode) {
    try { attempt = JSON.parse(attemptNode.textContent); } catch (error) { attempt = null; }
  }
  var live = Boolean(attempt && attempt.id);

  var current = 0;
  var furthest = 0;
  var done = new Set();
  var checking = false;

  /* --- Server calls ---------------------------------------------------------- */
  function csrfToken() {
    var input = document.querySelector("#hyb-csrf input[name='csrfmiddlewaretoken']");
    return input ? input.value : "";
  }
  function post(path) {
    if (!live) return Promise.resolve({ ok: true, preview: true });
    return fetch(attemptBase + path, {
      method: "POST",
      headers: { "X-CSRFToken": csrfToken(), "Accept": "application/json" },
      credentials: "same-origin",
    }).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (data) {
        data.status = response.status;
        return data;
      });
    }).catch(function () { return { status: 0 }; });
  }

  /* --- Matching controls the way the recorder names them ---------------------- */
  var FIELDS = "input, select, textarea";
  var CLICKABLE = "button, a[href], [role='button'], input[type='button'], input[type='submit'], input[type='reset'], summary";
  var SECTION = "section, fieldset, dialog, .cargo-panel";
  var HEADING = "legend, h1, h2, h3";

  function clip(text) {
    text = String(text || "").replace(/\s+/g, " ").replace(/[\u0000-\u001f\u007f]/g, "").trim();
    return text.length > 120 ? text.slice(0, 120) : text;
  }
  function tagName(element) { return element && element.tagName ? String(element.tagName).toLowerCase() : ""; }
  function textOf(node) { return node ? clip(node.textContent) : ""; }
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
        if (type === "button" || type === "submit" || type === "reset") return "button";
        return "input";
      }
      case "form": return "form";
      default: return "button";
    }
  }
  function explicitLabel(element) {
    var doc = element.ownerDocument;
    var text = element.getAttribute("aria-label") || element.getAttribute("title") || "";
    if (!text) {
      var labelledby = element.getAttribute("aria-labelledby");
      if (labelledby) text = textOf(doc.getElementById(labelledby));
    }
    if (!text && element.labels && element.labels[0]) text = textOf(element.labels[0]);
    if (!text) {
      var id = element.getAttribute("id");
      if (id && window.CSS && CSS.escape) {
        var label = doc.querySelector("label[for='" + CSS.escape(id) + "']");
        if (label) text = textOf(label);
      }
    }
    return clip(text);
  }
  function isLabelNode(node) {
    var tag = tagName(node);
    /* As the recorder: the BOE screens name a field with <div class="kv__label">. */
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
    if (!text && !element.matches(FIELDS)) text = textOf(element);
    if (!text && element.matches(FIELDS)) text = layoutLabel(element);
    if (!text) text = textOf(element);
    if (!text) text = element.getAttribute("placeholder") || "";
    return clip(text);
  }
  function sectionOf(element) {
    var dialog = element.closest("dialog");
    var scope = dialog || element.closest(".sim-page") || element.closest(".sim-brandbar");
    if (!scope) return "";
    var found = "";
    Array.prototype.forEach.call(scope.querySelectorAll(HEADING), function (heading) {
      if (!dialog && heading.closest("dialog")) return;
      if (heading.contains(element)) return;
      if (heading.compareDocumentPosition(element) & Node.DOCUMENT_POSITION_FOLLOWING) {
        var text = textOf(heading);
        if (text) found = text;
      }
    });
    return found;
  }
  function semanticKey(element) {
    var label = labelOf(element);
    if (!label) return "";
    var section = sectionOf(element);
    return kindOf(element) + ":" + (section ? section + " › " : "") + label;
  }
  function selectionOf(element) {
    if (tagName(element) === "select") {
      var option = element.options && element.options[element.selectedIndex];
      return option ? clip(option.label || option.value) : "";
    }
    if (element.type === "checkbox") {
      return element.checked ? (element.value && element.value !== "on" ? element.value : "checked") : "unchecked";
    }
    if (element.type === "radio") return element.checked ? (element.value || "checked") : "";
    return "";
  }
  function rowText(row) {
    return clip(Array.prototype.map.call(row.cells || [], function (cell) { return clip(cell.textContent); })
      .filter(Boolean).join(" · ")).replace(/^\d+ · /, "");
  }

  /* The element a recorded identity names on this page, or null. */
  function resolve(doc, identity) {
    if (!doc || !identity) return null;
    try {
      if (/ row$/.test(identity)) return doc.querySelector(identity.replace(/ row$/, ""));
      if (identity.charAt(0) === "#") return doc.getElementById(identity.slice(1));
      var marked = /^\[data-rec-id=(.+)\]$/.exec(identity);
      if (marked) return doc.querySelector('[data-rec-id="' + marked[1] + '"]');
      var named = /^(?:form:(\S+) )?\[name=(.+)\]$/.exec(identity);
      if (named) {
        var form = named[1] ? (doc.getElementById(named[1]) || doc.querySelector('form[name="' + named[1] + '"]')) : doc;
        return form ? form.querySelector('[name="' + named[2] + '"]') : null;
      }
      var semantic = /^sem:(.+?)(?: \[(\d+)\])?$/.exec(identity);
      if (semantic) {
        if (/^row:/.test(semantic[1])) {
          var list = semantic[1].slice(4);
          return Array.prototype.find.call(doc.querySelectorAll("dialog"), function (dialog) {
            var heading = dialog.querySelector(HEADING);
            return heading && textOf(heading) === list;
          }) || null;
        }
        var key = semantic[1];
        var wanted = Number(semantic[2] || 1);
        var seen = 0;
        var candidates = doc.querySelectorAll(FIELDS + ", " + CLICKABLE);
        for (var i = 0; i < candidates.length; i++) {
          if (semanticKey(candidates[i]) === key && ++seen === wanted) return candidates[i];
        }
        return null;
      }
      return doc.querySelector(identity);
    } catch (error) {
      return null;
    }
  }

  /* A step's control. The options of a group share one name, so a chosen option
     is found by its value (2026-12-22). */
  function controlOf(doc, step) {
    var node = resolve(doc, step.target);
    if (!node || node.type !== "radio") return node;
    return Array.prototype.find.call(doc.querySelectorAll("input[type='radio']"), function (option) {
      return option.name === node.name && option.form === node.form &&
        // A list of the learner's own records has no set value: whichever row is selected.
        (step.value ? same(option.value || "checked", step.value) : option.checked);
    }) || node;
  }

  /* --- The frame ------------------------------------------------------------------ */
  function frameDoc() {
    try { return frame && frame.contentDocument && frame.contentDocument.body ? frame.contentDocument : null; } catch (error) { return null; }
  }
  function framePath() {
    try { return frame.contentWindow.location.pathname; } catch (error) { return ""; }
  }
  // A screen the learner opens directly has an address; a record's own
  // screen (UCR details, MDA application, BOE) has a pattern instead.
  function atScreen(step) {
    if (step.screen_url) return framePath() === step.screen_url;
    if (step.screen_path) {
      try { return new RegExp(step.screen_path).test(framePath()); } catch (error) { return false; }
    }
    return false;
  }
  function onScreen(step) {
    return (!step.screen_url && !step.screen_path) || atScreen(step);
  }
  function addStyle(doc) {
    if (!doc || doc.getElementById("tp-guide-style")) return;
    var style = doc.createElement("style");
    style.id = "tp-guide-style";
    style.textContent =
      ".tp-guide-target{outline:3px solid #f59e0b !important;outline-offset:3px;border-radius:4px;" +
      "box-shadow:0 0 0 7px rgba(245,158,11,.22) !important;transition:outline-color .2s}" +
      ".tp-guide-next{outline:2px dashed rgba(245,158,11,.55) !important;outline-offset:2px;border-radius:4px}" +
      ".tp-guide-done{outline:2px solid rgba(22,163,74,.45) !important;outline-offset:2px;border-radius:4px}";
    (doc.head || doc.documentElement).appendChild(style);
  }
  function clearMarks(doc) {
    if (!doc) return;
    Array.prototype.forEach.call(doc.querySelectorAll(".tp-guide-target, .tp-guide-next, .tp-guide-done"), function (node) {
      node.classList.remove("tp-guide-target", "tp-guide-next", "tp-guide-done");
    });
  }
  function visible(node) {
    return node.getClientRects().length > 0;
  }
  /* A visible link to a screen, for a step whose recorded link is hidden here
     (a menu that is folded, a tab that is not open). */
  function linkTo(doc, url) {
    return Array.prototype.find.call(doc.querySelectorAll("a[href]"), function (link) {
      return link.pathname === url && visible(link);
    }) || null;
  }
  function isField(step) { return step.action === "type" || step.action === "choose" || step.action === "tick" || step.action === "attach"; }

  /* Highlight the current step's control, and every other field this group
     still expects, so the learner sees the whole job on the page. */
  function highlight(scroll) {
    var doc = frameDoc();
    if (!doc) return null;
    addStyle(doc);
    clearMarks(doc);
    var step = steps[current];
    // A link that opens the step's screen sits on the page before it.
    var opener = step && step.action === "click" && step.opens_screen;
    if (!step || (!opener && !onScreen(step))) return null;
    steps.forEach(function (other, index) {
      if (index === current || other.group !== step.group || !isField(other) || !onScreen(other)) return;
      var node = controlOf(doc, other);
      if (node) node.classList.add(done.has(index) ? "tp-guide-done" : "tp-guide-next");
    });
    var target = controlOf(doc, step);
    if (target && step.action === "pick" && tagName(target) === "dialog" && !target.open) target = null;
    if (target && !visible(target)) target = null;
    if (!target && opener && step.screen_url) target = linkTo(doc, step.screen_url);
    if (target) {
      target.classList.add("tp-guide-target");
      if (scroll) {
        try { target.scrollIntoView({ block: "center", behavior: "smooth" }); } catch (error) { target.scrollIntoView(); }
      }
    }
    return target;
  }

  /* --- Is the current step done? ---------------------------------------------------- */
  function same(a, b) {
    return clip(a).toLowerCase() === clip(b).toLowerCase();
  }
  function fieldDone(step, doc) {
    var node = controlOf(doc, step);
    if (!node) return null;
    if (step.action === "type") return step.value ? same(node.value, step.value) : Boolean(clip(node.value));
    if (step.action === "choose" && !step.value) return Boolean(selectionOf(node));
    if (step.action === "choose") return same(selectionOf(node), step.value);
    if (step.action === "tick") return (step.value === "unchecked") === (selectionOf(node) === "unchecked");
    if (step.action === "attach") return Boolean(node.files && node.files.length);
    return null;
  }

  /* --- Rendering ---------------------------------------------------------------------- */
  function status(text, tone) {
    var line = $("[data-guide-status]");
    line.textContent = text || "";
    line.className = "tp-guide-status small" + (tone ? " tp-guide-status--" + tone : "");
  }
  function showHelp(which) {
    var any = false;
    ["goto", "check", "manual"].forEach(function (name) {
      var button = $("[data-guide-" + name + "]");
      button.hidden = which.indexOf(name) === -1;
      if (!button.hidden) any = true;
    });
    $("[data-guide-help]").hidden = !any;
  }
  function render() {
    var step = steps[current];
    all("[data-guide-step]").forEach(function (card) { card.hidden = Number(card.dataset.guideStep) !== current; });
    $("[data-guide-progress]").textContent = "Step " + (current + 1) + " of " + steps.length;
    $("[data-guide-group]").textContent = step ? step.group : "";
    $("[data-guide-bar]").style.width = Math.round((done.size / Math.max(steps.length, 1)) * 100) + "%";
    var count = $("[data-guide-count]");
    if (count) count.textContent = done.size + " of " + steps.length;
    $("[data-guide-back]").disabled = current === 0;
    $("[data-guide-next]").disabled = !done.has(current);
    $("[data-guide-next]").textContent = current === steps.length - 1 ? "Finish" : "Next →";
    all("[data-guide-jump]").forEach(function (button) {
      var index = Number(button.dataset.guideJump);
      button.disabled = index > furthest;
      button.classList.toggle("is-done", done.has(index));
      button.classList.toggle("is-now", index === current);
    });
    evaluate(false);
  }

  /* Work out where the learner stands on the current step and say so. */
  function evaluate(scroll) {
    var step = steps[current];
    if (!step) return;
    var show = $("[data-guide-show]");
    show.hidden = true;
    if (done.has(current)) {
      status(current === steps.length - 1 ? "Done ✓ Press Finish." : "Done ✓", "done");
      showHelp([]);
      highlight(false);
      return;
    }
    var doc = frameDoc();
    if (step.action === "open" || (step.opens_screen && step.action === "click")) {
      if (atScreen(step)) return complete();
      var target = step.target ? highlight(scroll) : null;
      show.hidden = !target;
      status(target ? "Click the highlighted link in the simulator." : "Open the " + step.screen_label + " screen in the simulator.");
      showHelp(step.screen_url ? ["goto"] : []);
      return;
    }
    if (!onScreen(step)) {
      status("This step is on the " + step.screen_label + " screen.");
      showHelp(step.screen_url ? ["goto"] : ["manual"]);
      highlight(false);
      return;
    }
    var node = highlight(scroll);
    show.hidden = !node;
    if (isField(step)) {
      var result = doc ? fieldDone(step, doc) : null;
      if (result === true) return complete();
      if (result === null) {
        status("This field isn't on the page yet. Do the step as described, then press I've done it.");
        showHelp(["manual"]);
        return;
      }
      status(step.action === "type" ? "Type it in the highlighted field." : step.action === "choose" ? "Choose it in the highlighted field." : "Use the highlighted box.");
      showHelp([]);
      return;
    }
    if (step.action === "pick") {
      status(node ? "Pick the row in the highlighted popup." : "Open the popup first (the step before opens it).");
      showHelp(node ? [] : ["manual"]);
      return;
    }
    // A click.
    if (step.server_check) {
      status(node ? "Click the highlighted button. Your work is checked when it saves." : "Do the step, then check your work.");
      showHelp(["check"]);
      return;
    }
    status(node ? "Click the highlighted button." : "Do the step as described, then press I've done it.");
    showHelp(node ? [] : ["manual"]);
  }

  function complete() {
    if (done.has(current)) return;
    done.add(current);
    var problem = $("[data-guide-error]");
    if (problem && !problem.dataset.stays) closeError();
    furthest = Math.max(furthest, Math.min(current + 1, steps.length - 1));
    render();
    // A finished step moves straight on; the learner can always step back.
    if (current < steps.length - 1) {
      var from = current;
      window.setTimeout(function () { if (current === from) next(); }, 650);
    }
  }

  function check() {
    if (checking) return;
    checking = true;
    status("Checking your work…");
    showHelp([]);
    var index = current;
    var tries = 6;
    (function attemptCheck() {
      post("/check/" + index + "/").then(function (result) {
        if (index !== current) { checking = false; return; }
        if (result.preview) { checking = false; complete(); return; }
        if (result.passed) { checking = false; complete(); return; }
        if (result.status === 409 && tries-- > 0) { window.setTimeout(attemptCheck, 400); return; }
        checking = false;
        var messages = (result.results || []).filter(function (item) { return !item.passed; }).map(function (item) { return item.message; });
        status(messages.join(" ") || result.error || "Not saved yet. Save in the simulator, then check again.", "warn");
        showHelp(["check"]);
      });
    })();
  }

  function go(index) {
    if (index < 0 || index >= steps.length) return;
    current = index;
    post("/open/" + index + "/");
    render();
    evaluate(true);
  }
  function next() {
    if (!done.has(current)) return;
    if (current === steps.length - 1) return finish();
    var from = current;
    post("/advance/" + from + "/").then(function (result) {
      if (result.status === 403) { status(result.message || "Check your work before moving on.", "warn"); return; }
      if (current === from) go(from + 1);
    });
  }
  function finish() {
    post("/acknowledge-theory/").then(function (result) {
      var box = $("[data-guide-finish]");
      box.hidden = false;
      if (!result.preview && !result.lesson_complete && result.practical_done && root.hasAttribute("data-guide-assessments")) {
        showAssessmentsNext();
      } else if (result.preview || result.lesson_complete) {
        box.className = "tp-result tp-result--pass tp-guide-finish";
        $("[data-guide-finish-title]").textContent = "Practical complete ✓";
        $("[data-guide-finish-text]").textContent = result.preview ? "That's the end of the steps. In the preview nothing is saved." : "You have finished every step of this lesson.";
      } else {
        box.className = "tp-result tp-result--fail tp-guide-finish";
        $("[data-guide-finish-title]").textContent = "Almost there";
        $("[data-guide-finish-text]").textContent = "A step that saves still needs to pass Check my work. Go back to it with All steps.";
      }
      box.scrollIntoView({ block: "nearest" });
    });
  }

  /* The practical is done but the lesson's assessments are still to pass. */
  function showAssessmentsNext() {
    var box = $("[data-guide-finish]");
    box.hidden = false;
    box.className = "tp-result tp-result--pass tp-guide-finish";
    $("[data-guide-finish-title]").textContent = "Practical complete ✓";
    $("[data-guide-finish-text]").textContent = "Now take the lesson's assessments. Pass each one to finish the lesson.";
    var button = $("[data-guide-to-assessments]");
    if (button) button.hidden = false;
  }

  /* --- Coming back: a form that was never saved starts again --------------------- */
  function rewindToUnfilled() {
    var step = steps[current];
    var doc = frameDoc();
    if (!step || !doc || !isField(step) || !onScreen(step)) return;
    var start = current;
    while (start > 0 && isField(steps[start - 1]) && steps[start - 1].screen === step.screen) start--;
    for (var index = start; index <= current; index++) {
      if (fieldDone(steps[index], doc) === false) {
        if (index < current) {
          for (var later = index; later <= current; later++) done.delete(later);
          current = index;
          render();
          status("Your form wasn't saved, so carry on from here.", "warn");
        }
        return;
      }
    }
  }

  /* --- Errors the simulator shows (2026-12-22) ----------------------------------------
     The instructors' Common errors list explains them: an entry is shown when
     a message in the frame contains one of its phrases. Messages come as
     browser alerts, the Warning popup, error lines, and a page's own notice. */
  var MESSAGES = "#sim-warning-message, [role='alert'], .form-status.is-error, [data-sim-notice]";
  var errorsNode = document.getElementById("guide-errors");
  var knownErrors = errorsNode ? JSON.parse(errorsNode.textContent || "[]") : [];
  function plain(text) {
    return String(text || "").replace(/[\u2018\u2019]/g, "'").replace(/\s+/g, " ").trim().toLowerCase();
  }
  function errorFor(message) {
    var text = plain(message);
    if (!text) return null;
    return knownErrors.filter(function (entry) {
      return entry.phrases.some(function (phrase) { return text.indexOf(plain(phrase)) !== -1; });
    })[0] || null;
  }
  function explain(message, stays) {
    var entry = errorFor(message);
    var card = $("[data-guide-error]");
    if (!entry || !card) return;
    $("[data-guide-error-title]").textContent = entry.title;
    $("[data-guide-error-why]").textContent = entry.why;
    $("[data-guide-error-todo]").textContent = entry.todo;
    card.hidden = false;
    // A page's own notice (an open Correction Query) outlasts the step that opened the page.
    card.dataset.stays = stays ? "1" : "";
    card.scrollIntoView({ block: "nearest" });
  }
  function closeError() {
    var card = $("[data-guide-error]");
    if (card) card.hidden = true;
  }
  function read(node) {
    if (!node || node.nodeType !== 1 || !node.matches(MESSAGES) || (node.hidden && !node.hasAttribute("data-sim-notice"))) return;
    var notice = node.getAttribute("data-sim-notice");
    explain(notice || node.textContent, Boolean(notice));
  }
  function watchMessages(doc) {
    if (!knownErrors.length) return;
    var view = doc.defaultView;
    var alertBox = view.alert;
    view.alert = function (message) {
      explain(message);
      return alertBox.call(view, message);
    };
    Array.prototype.forEach.call(doc.querySelectorAll(MESSAGES), read);
    new view.MutationObserver(function (changes) {
      changes.forEach(function (change) {
        var node = change.target.nodeType === 1 ? change.target : change.target.parentElement;
        read(node && node.closest(MESSAGES));
        Array.prototype.forEach.call(change.addedNodes, function (added) {
          if (added.nodeType !== 1) return;
          read(added);
          Array.prototype.forEach.call(added.querySelectorAll(MESSAGES), read);
        });
      });
    }).observe(doc.body, { childList: true, characterData: true, subtree: true, attributes: true, attributeFilter: ["hidden"] });
  }

  /* --- Watching the simulator ------------------------------------------------------- */
  var watched = null;
  function watch() {
    var doc = frameDoc();
    if (!doc || doc === watched) return;
    watched = doc;
    addStyle(doc);
    watchMessages(doc);
    var onChange = function () { if (!done.has(current)) window.setTimeout(function () { evaluate(false); }, 0); };
    doc.addEventListener("input", onChange, true);
    doc.addEventListener("change", onChange, true);
    doc.addEventListener("click", function (event) {
      var step = steps[current];
      if (!step || done.has(current)) return;
      if (step.action === "pick") {
        var row = event.target.closest && event.target.closest("tbody tr");
        if (row && same(rowText(row), step.value)) { complete(); return; }
        window.setTimeout(function () { evaluate(false); }, 300);   // a popup may have opened
        return;
      }
      if (step.action === "click" && !step.opens_screen) {
        var target = controlOf(doc, step);
        if (target && (target === event.target || target.contains(event.target))) {
          if (step.server_check) window.setTimeout(check, 1200);
          else complete();
          return;
        }
      }
      window.setTimeout(function () { evaluate(false); }, 300);
    }, true);
  }
  if (frame) {
    frame.addEventListener("load", function () {
      watch();
      evaluate(true);
      rewindToUnfilled();
    });
  }

  /* --- Controls ------------------------------------------------------------------------ */
  // A lesson without steps has no step controls.
  function on(selector, handler) {
    var node = $(selector);
    if (node) node.addEventListener("click", handler);
  }
  on("[data-guide-next]", next);
  on("[data-guide-back]", function () { go(current - 1); });
  on("[data-guide-check]", check);
  on("[data-guide-manual]", complete);
  on("[data-guide-error-close]", closeError);
  on("[data-guide-show]", function () { highlight(true); });
  on("[data-guide-goto]", function () {
    var step = steps[current];
    if (step && step.screen_url) frame.src = step.screen_url;
  });
  all("[data-guide-jump]").forEach(function (button) {
    button.addEventListener("click", function () { go(Number(button.dataset.guideJump)); });
  });

  /* Reading / Guided practical tabs. Starting the practical counts as having
     read the lesson. */
  function tab(name) {
    all("[data-guide-tab]").forEach(function (button) { button.setAttribute("aria-selected", String(button.dataset.guideTab === name)); });
    all("[data-guide-panel]").forEach(function (panel) { panel.hidden = panel.dataset.guidePanel !== name; });
  }
  all("[data-guide-tab]").forEach(function (button) {
    button.addEventListener("click", function () { tab(button.dataset.guideTab); });
  });
  on("[data-guide-to-assessments]", function () { tab("assessments"); });
  on("[data-guide-start]", function () {
    post("/acknowledge-theory/");
    if (attempt) attempt.theory_acknowledged = true;
    tab("practical");
  });

  /* --- Where the learner stands -------------------------------------------------------- */
  var practicalDone = root.hasAttribute("data-practical-done");
  if (!steps.length) { if (location.hash === "#assessments") tab("assessments"); return; }
  if (attempt) {
    current = Math.min(attempt.current_index || 0, steps.length - 1);
    for (var index = 0; index < current; index++) done.add(index);
    if (attempt.lesson_complete || practicalDone) steps.forEach(function (_step, position) { done.add(position); });
    furthest = attempt.lesson_complete || practicalDone ? steps.length - 1 : current;
  }
  tab(location.hash === "#assessments" ? "assessments" : attempt && !attempt.theory_acknowledged && current === 0 ? "reading" : "practical");
  render();
  if (attempt && attempt.lesson_complete) {
    $("[data-guide-finish]").hidden = false;
  } else if (practicalDone && root.hasAttribute("data-guide-assessments")) {
    showAssessmentsNext();
  } else {
    post("/open/" + current + "/");
  }
  watch();
})();
