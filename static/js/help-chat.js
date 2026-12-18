/* Help assistant chat — approved 2026-12-16 (design/prototype/help-assistant.html,
   js/help-chat.js). Same markup and copy as the prototype; answers come from
   /assistant/ask/ (assistant/views.py), streamed as newline-delimited JSON.
   The script tag carries data-ask-url, data-login-url, data-csrf and data-assessment. */
(function () {
  "use strict";

  var script = document.currentScript;
  var ASK_URL = script.getAttribute("data-ask-url");
  var CSRF = script.getAttribute("data-csrf");
  var LOGIN_URL = script.getAttribute("data-login-url") || "/accounts/login/";
  var IN_ASSESSMENT = script.getAttribute("data-assessment") === "1";
  var STORE = "help-assistant";

  var SUGGESTIONS = [
    "What do I do in this step?",
    "What is a UCR and why do I need one?",
    "Where do I find the exporter's name?",
    "How do I use the simulator?"
  ];

  var ICONS = {
    help: '<circle cx="12" cy="12" r="9"/><path d="M9.5 9a2.5 2.5 0 0 1 4.9.7c0 1.7-2.4 2.3-2.4 3.8"/><path d="M12 17h.01"/>',
    x: '<path d="M18 6L6 18M6 6l12 12"/>',
    refresh: '<path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4v7h-7"/>',
    book: '<path d="M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2z"/><path d="M4 19V5"/>',
    lock: '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
    send: '<path d="M21 3L10 14"/><path d="M21 3l-7 18-4-7-7-4z"/>'
  };
  function icon(name, cls) {
    return '<svg class="icon ' + (cls || "") + '" viewBox="0 0 24 24" aria-hidden="true">' + ICONS[name] + "</svg>";
  }
  function esc(text) {
    return String(text).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; });
  }

  function pageTitle() {
    var el = document.querySelector("#content h1, main h1, .topbar__title strong, #header-inner h1");
    var text = (el && el.textContent.trim()) || document.title;
    return text.replace(/\s+/g, " ").slice(0, 200);
  }

  function newId() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, function (c) {
      var r = Math.random() * 16 | 0; return (c === "x" ? r : (r & 3 | 8)).toString(16);
    });
  }

  /* The chat continues across pages in the same browser tab. */
  var state = (function () {
    try { return JSON.parse(sessionStorage.getItem(STORE)) || null; } catch (e) { return null; }
  })() || { conversation: newId(), messages: [] };
  function save() {
    try { sessionStorage.setItem(STORE, JSON.stringify(state)); } catch (e) { /* storage full or blocked */ }
  }

  /* Answers use a small, safe subset of Markdown: paragraphs, "- " and "1. "
     lists, `code` and **bold**. Everything is escaped first. */
  function inline(text) {
    return esc(text).replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  }
  function render(text) {
    var html = [], list = null;
    function close() { if (list) { html.push("</" + list + ">"); list = null; } }
    text.split(/\n/).forEach(function (line) {
      var bullet = line.match(/^\s*[-*•]\s+(.*)$/), number = line.match(/^\s*\d+[.)]\s+(.*)$/);
      if (bullet || number) {
        var kind = bullet ? "ul" : "ol";
        if (list !== kind) { close(); html.push("<" + kind + ">"); list = kind; }
        html.push("<li>" + inline((bullet || number)[1]) + "</li>");
      } else if (!line.trim()) {
        close();
      } else {
        close();
        html.push("<p>" + inline(line) + "</p>");
      }
    });
    close();
    return html.join("");
  }

  /* ---------- DOM (as the approved prototype) ---------- */
  var root = document.createElement("div");
  root.className = "cd help-root";
  if (IN_ASSESSMENT) root.setAttribute("data-help-mode", "assessment");

  var launcher = document.createElement("button");
  launcher.type = "button";
  launcher.className = "help-launcher";
  launcher.setAttribute("aria-controls", "help-panel");
  launcher.setAttribute("aria-expanded", "false");
  launcher.setAttribute("aria-label", "Ask for help");
  launcher.setAttribute("title", "Ask for help");
  // An icon only (2026-12-18): faint until pointed at, and draggable so it never sits on a button.
  launcher.innerHTML = icon("help");

  var panel = document.createElement("section");
  panel.id = "help-panel";
  panel.className = "help-panel";
  panel.setAttribute("role", "dialog");
  panel.setAttribute("aria-label", "Help assistant");
  panel.innerHTML =
    '<header class="help-head">' +
      '<span class="help-head__mark">' + icon("help") + '</span>' +
      '<div class="help-head__title"><strong>Help assistant</strong><span>Knows this course and the simulator</span></div>' +
      '<button type="button" class="icon-btn" data-help-new aria-label="Start a new chat" title="New chat">' + icon("refresh") + '</button>' +
      '<button type="button" class="icon-btn" data-help-close aria-label="Close help">' + icon("x") + '</button>' +
    '</header>' +
    '<div class="help-context">' + icon("book", "icon--sm") + '<span>Helping with <b></b></span></div>' +
    '<div class="help-banner" role="note">' + icon("lock", "icon--sm") + '<span>You\'re in an assessment. I can explain ideas, but I won\'t give answers.</span></div>' +
    '<div class="help-log" aria-live="polite"></div>' +
    '<form class="help-compose">' +
      '<div class="help-compose__row">' +
        '<label class="sr-only" for="help-input">Your question</label>' +
        '<textarea id="help-input" rows="1" maxlength="2000" placeholder="Ask about this lesson or the simulator…"></textarea>' +
        '<button type="submit" class="help-send" aria-label="Send" disabled>' + icon("send") + '</button>' +
      '</div>' +
      '<p class="help-note">Answers can be wrong. If something looks off, ask your instructor.</p>' +
    '</form>';
  panel.querySelector(".help-context b").textContent = pageTitle();

  root.appendChild(launcher);
  root.appendChild(panel);
  document.body.appendChild(root);
  if (document.querySelector(".step-sheet")) document.body.classList.add("has-step-sheet");

  var log = panel.querySelector(".help-log");
  var input = panel.querySelector("textarea");
  var sendBtn = panel.querySelector(".help-send");
  var busy = false;
  var controller = null;

  function open() {
    document.body.classList.add("help-open");
    launcher.setAttribute("aria-expanded", "true");
    if (!log.children.length) redraw();
    setTimeout(function () { input.focus(); scroll(); }, 0);
  }
  function close() {
    document.body.classList.remove("help-open");
    launcher.setAttribute("aria-expanded", "false");
    launcher.focus();
  }
  function scroll() { log.scrollTop = log.scrollHeight; }

  function renderEmpty() {
    log.innerHTML = "";
    var box = document.createElement("div");
    box.className = "help-empty";
    box.innerHTML = '<h3>Stuck? Ask me anything.</h3><p>I can explain the current step, customs terms, your documents, or how to use the simulator.</p><div class="help-suggest"></div>';
    var list = box.querySelector(".help-suggest");
    SUGGESTIONS.forEach(function (q) {
      var b = document.createElement("button");
      b.type = "button"; b.textContent = q;
      b.addEventListener("click", function () { ask(q); });
      list.appendChild(b);
    });
    log.appendChild(box);
  }

  function addUser(text) {
    var m = document.createElement("div");
    m.className = "msg msg--user";
    var b = document.createElement("div");
    b.className = "msg__bubble"; b.textContent = text;
    m.appendChild(b);
    log.appendChild(m);
  }

  function addBot(text, source, href) {
    var m = document.createElement("div");
    m.className = "msg msg--bot";
    m.innerHTML = '<div class="msg__bubble"></div>';
    if (text === null) {
      m.firstChild.innerHTML = '<span class="typing" aria-label="Assistant is typing"><span></span><span></span><span></span></span>';
    } else {
      m.firstChild.innerHTML = render(text);
      addSource(m, source, href);
    }
    log.appendChild(m);
    return m;
  }

  function addSource(msg, source, href) {
    if (!source) return;
    var meta = document.createElement("div");
    meta.className = "msg__meta";
    meta.innerHTML = '<a class="msg__src" href="' + esc(href || "#") + '">' + icon("book", "icon--sm") + "From: " + esc(source) + "</a>";
    msg.appendChild(meta);
  }

  function redraw() {
    if (!state.messages.length) { renderEmpty(); return; }
    log.innerHTML = "";
    state.messages.forEach(function (m) {
      if (m.role === "user") addUser(m.text); else addBot(m.text, m.source, m.href);
    });
    scroll();
  }

  function showError(msg, q) {
    msg.classList.add("msg--error");
    msg.querySelector(".msg__bubble").textContent = "Sorry, I couldn't answer just now. Check your connection and try again.";
    var retry = document.createElement("button");
    retry.type = "button"; retry.className = "btn btn--secondary"; retry.textContent = "Try again";
    retry.addEventListener("click", function () { msg.remove(); answerTo(q); });
    msg.appendChild(retry);
    busy = false; syncSend(); scroll();
  }

  /* Signed out since the page opened (approved 2026-12-16). */
  function showSignedOut(msg) {
    msg.classList.add("msg--error");
    var href = LOGIN_URL + "?next=" + encodeURIComponent(location.pathname + location.search);
    msg.querySelector(".msg__bubble").innerHTML = "You've been signed out. <a href=\"" + esc(href) + "\">Sign in again</a> to keep chatting.";
    busy = false; syncSend(); scroll();
  }

  function answerTo(q) {
    busy = true; syncSend();
    var msg = addBot(null);
    scroll();
    var bubble = msg.querySelector(".msg__bubble");
    var text = "", source = "", href = "", failed = false, buffer = "";
    controller = window.AbortController ? new AbortController() : null;

    function handle(line) {
      if (!line.trim()) return;
      var ev;
      try { ev = JSON.parse(line); } catch (e) { return; }
      if (ev.type === "text") {
        text += ev.text;
        bubble.innerHTML = render(text);
        var last = bubble.lastElementChild;
        if (last) last.classList.add("caret");
        scroll();
      } else if (ev.type === "done") {
        source = ev.source || ""; href = ev.href || "";
      } else if (ev.type === "error") {
        failed = true;
      }
    }

    fetch(ASK_URL, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": CSRF },
      body: JSON.stringify({ question: q, conversation: state.conversation, page_path: location.pathname, page_title: pageTitle() }),
      signal: controller ? controller.signal : undefined
    }).then(function (res) {
      if (res.status === 401) { var out = new Error("signed out"); out.signedOut = true; throw out; }
      if (!res.ok || !res.body) throw new Error("HTTP " + res.status);
      var reader = res.body.getReader(), decoder = new TextDecoder();
      function pump() {
        return reader.read().then(function (r) {
          if (r.done) { handle(buffer); return; }
          buffer += decoder.decode(r.value, { stream: true });
          var lines = buffer.split("\n");
          buffer = lines.pop();
          lines.forEach(handle);
          return pump();
        });
      }
      return pump();
    }).then(function () {
      if (failed || !text) { showError(msg, q); return; }
      bubble.innerHTML = render(text);
      addSource(msg, source, href);
      state.messages.push({ role: "bot", text: text, source: source, href: href });
      save();
      busy = false; syncSend(); scroll();
    }).catch(function (err) {
      if (err && err.name === "AbortError") return;
      if (err && err.signedOut) { showSignedOut(msg); return; }
      showError(msg, q);
    });
  }

  function ask(q) {
    q = q.trim();
    if (!q || busy) return;
    var empty = log.querySelector(".help-empty");
    if (empty) empty.remove();
    addUser(q);
    state.messages.push({ role: "user", text: q });
    save();
    input.value = ""; grow(); syncSend();
    answerTo(q);
  }

  function newChat() {
    if (controller) controller.abort();
    busy = false;
    state = { conversation: newId(), messages: [] };
    save();
    renderEmpty(); syncSend();
    input.focus();
  }

  function syncSend() { sendBtn.disabled = busy || !input.value.trim(); }
  function grow() { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 140) + "px"; }

  // Dragging moves the button; a press without movement opens the chat.
  // The spot is remembered on this device.
  var POS_KEY = "help-launcher-pos";
  var drag = null, dragged = false;
  function place(x, y) {
    var w = launcher.offsetWidth, h = launcher.offsetHeight;
    x = Math.max(4, Math.min(window.innerWidth - w - 4, x));
    y = Math.max(4, Math.min(window.innerHeight - h - 4, y));
    launcher.style.left = x + "px"; launcher.style.top = y + "px";
    launcher.style.right = "auto"; launcher.style.bottom = "auto";
    return { x: x, y: y };
  }
  try {
    var saved = JSON.parse(localStorage.getItem(POS_KEY) || "null");
    if (saved && typeof saved.x === "number") place(saved.x, saved.y);
  } catch (e) { /* no saved spot */ }
  window.addEventListener("resize", function () {
    if (launcher.style.left) place(parseFloat(launcher.style.left), parseFloat(launcher.style.top));
  });
  launcher.addEventListener("pointerdown", function (event) {
    if (event.button !== 0) return;
    var rect = launcher.getBoundingClientRect();
    drag = { id: event.pointerId, dx: event.clientX - rect.left, dy: event.clientY - rect.top, sx: event.clientX, sy: event.clientY };
    dragged = false;
  });
  launcher.addEventListener("pointermove", function (event) {
    if (!drag || event.pointerId !== drag.id) return;
    if (!dragged && Math.abs(event.clientX - drag.sx) + Math.abs(event.clientY - drag.sy) < 6) return;
    if (!dragged) { dragged = true; launcher.setPointerCapture(event.pointerId); launcher.classList.add("is-dragging"); }
    place(event.clientX - drag.dx, event.clientY - drag.dy);
  });
  function endDrag(event) {
    if (!drag || event.pointerId !== drag.id) return;
    drag = null;
    launcher.classList.remove("is-dragging");
    if (dragged) {
      try { localStorage.setItem(POS_KEY, JSON.stringify({ x: parseFloat(launcher.style.left), y: parseFloat(launcher.style.top) })); } catch (e) { /* not saved */ }
    }
  }
  launcher.addEventListener("pointerup", endDrag);
  launcher.addEventListener("pointercancel", endDrag);
  launcher.addEventListener("click", function (event) {
    if (dragged) { dragged = false; event.preventDefault(); return; }
    open();
  });
  panel.querySelector("[data-help-close]").addEventListener("click", close);
  panel.querySelector("[data-help-new]").addEventListener("click", newChat);
  panel.querySelector("form").addEventListener("submit", function (e) { e.preventDefault(); ask(input.value); });
  input.addEventListener("input", function () { grow(); syncSend(); });
  input.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(input.value); }
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && document.body.classList.contains("help-open")) close();
  });
})();
