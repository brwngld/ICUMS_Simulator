/* Help assistant chat (mock-up 2026-12-16, in review).
   Prototype only: answers are canned and "streamed" word by word to show how
   the real thing will feel. In the app, send() will POST to a Django view that
   calls Claude with the course content and the learner's current page. */
(function () {
  "use strict";

  var CONTEXT = { place: "Lesson 5.2 · Step 3 of 9", page: "Creating and Submitting an Import UCR" };

  var SUGGESTIONS = [
    "What do I do in this step?",
    "What is a UCR and why do I need one?",
    "Where do I find the exporter's name?",
    "How do I use the simulator?"
  ];

  /* Each answer: blocks to show, plus where the answer came from. */
  var ANSWERS = {
    step: {
      blocks: [
        { p: "In Step 3 you fill in the exporter's name on the UCR form." },
        { ol: [
          "Open the Commercial invoice from Your documents.",
          "Find box 1, \"Seller\". That company is the exporter.",
          "Type the name exactly as written into Exporter › Name. The field is highlighted in the simulator.",
          "Press Check my step."
        ] },
        { p: "Tip: use the Copy button next to `Volta Agro Exports Ltd` so the spelling matches." }
      ],
      src: "Lesson 5.2 · Step 3"
    },
    ucr: {
      blocks: [
        { p: "A UCR (Unique Consignment Reference) is a number that ties together every document and declaration for one consignment." },
        { p: "You create it once, before the declaration, and then quote it everywhere after: on the BOE, on payments and on releases. That lets customs follow one shipment from arrival to exit." }
      ],
      src: "Lesson 5.2 · Theory"
    },
    exporter: {
      blocks: [
        { p: "The exporter is the seller of the goods. You'll find the name on the Commercial invoice, box 1 \"Seller\"." },
        { p: "The bill of lading shows the same company as Shipper. If the two disagree, use the invoice and tell your instructor." }
      ],
      src: "Commercial invoice"
    },
    sim: {
      blocks: [
        { p: "The simulator is a practice copy of ICUMS. Nothing you enter goes to real customs." },
        { ul: [
          "The highlighted field shows where the current step happens.",
          "Required fields are marked with a red star (*).",
          "Use the search button next to a code field to look up countries, ports or HS codes.",
          "Open full screen gives you more room; your work is kept."
        ] }
      ],
      src: "Simulator guide"
    },
    fallback: {
      blocks: [
        { p: "I can help with this course and with the simulator: what a step asks for, where to find a value on your documents, or what a customs term means." },
        { p: "Could you tell me a bit more about what you're stuck on?" }
      ],
      src: null
    },
    assessmentRefuse: {
      blocks: [
        { p: "You're in an assessment, so I can't give answers or fill-in values." },
        { p: "I can still explain an idea, like what a field means or which document usually holds that kind of information. Want me to do that?" }
      ],
      src: null
    }
  };

  function pick(q, mode) {
    var s = q.toLowerCase();
    if (mode === "assessment" && /(answer|value|what (do|should) i (type|enter|put)|fill)/.test(s)) return ANSWERS.assessmentRefuse;
    if (/step|what do i do|stuck|next/.test(s)) return ANSWERS.step;
    if (/ucr|consignment reference/.test(s)) return ANSWERS.ucr;
    if (/exporter|seller|invoice|shipper/.test(s)) return ANSWERS.exporter;
    if (/simulator|icums|field|form|how do i use/.test(s)) return ANSWERS.sim;
    return ANSWERS.fallback;
  }

  /* ---------- DOM ---------- */
  function icon(name, cls) { return '<svg class="icon ' + (cls || "") + '" aria-hidden="true"><use href="#i-' + name + '"></use></svg>'; }

  document.body.classList.add("has-help");
  if (document.querySelector(".step-sheet")) document.body.classList.add("has-step-sheet");

  var launcher = document.createElement("button");
  launcher.type = "button";
  launcher.className = "help-launcher";
  launcher.setAttribute("aria-controls", "help-panel");
  launcher.setAttribute("aria-expanded", "false");
  launcher.setAttribute("aria-label", "Ask for help");
  launcher.innerHTML = icon("help") + '<span class="help-launcher__text">Ask for help</span>';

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
    '<div class="help-context">' + icon("book", "icon--sm") + '<span>Helping with <b>' + CONTEXT.place + '</b></span></div>' +
    '<div class="help-banner" role="note">' + icon("lock", "icon--sm") + '<span>You\'re in an assessment. I can explain ideas, but I won\'t give answers.</span></div>' +
    '<div class="help-log" aria-live="polite"></div>' +
    '<form class="help-compose">' +
      '<div class="help-compose__row">' +
        '<label class="sr-only" for="help-input">Your question</label>' +
        '<textarea id="help-input" rows="1" placeholder="Ask about this lesson or the simulator…"></textarea>' +
        '<button type="submit" class="help-send" aria-label="Send" disabled>' + icon("send") + '</button>' +
      '</div>' +
      '<p class="help-note">Answers can be wrong. If something looks off, ask your instructor.</p>' +
    '</form>';

  document.body.appendChild(launcher);
  document.body.appendChild(panel);

  var log = panel.querySelector(".help-log");
  var input = panel.querySelector("textarea");
  var sendBtn = panel.querySelector(".help-send");
  var busy = false;
  var runId = 0;

  function mode() { return document.body.getAttribute("data-help-mode") || "learning"; }

  function open() {
    document.body.classList.add("help-open");
    launcher.setAttribute("aria-expanded", "true");
    if (!log.children.length) renderEmpty();
    setTimeout(function () { input.focus(); }, 0);
  }
  function close() {
    document.body.classList.remove("help-open");
    launcher.setAttribute("aria-expanded", "false");
    launcher.focus();
  }

  function renderEmpty() {
    runId++; busy = false; syncSend();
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

  function addBot() {
    var m = document.createElement("div");
    m.className = "msg msg--bot";
    m.innerHTML = '<div class="msg__bubble"><span class="typing" aria-label="Assistant is typing"><span></span><span></span><span></span></span></div>';
    log.appendChild(m);
    scroll();
    return m;
  }

  function scroll() { log.scrollTop = log.scrollHeight; }

  function fmt(text) {
    var esc = text.replace(/[&<>]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]; });
    return esc.replace(/`([^`]+)`/g, "<code>$1</code>");
  }

  /* Types the answer out word by word, as streaming will. */
  function stream(msg, answer, done) {
    var my = ++runId;
    var bubble = msg.querySelector(".msg__bubble");
    var pieces = [];
    bubble.innerHTML = "";
    answer.blocks.forEach(function (bl) {
      if (bl.p) {
        var p = document.createElement("p"); bubble.appendChild(p); pieces.push({ el: p, text: bl.p });
      } else {
        var list = document.createElement(bl.ol ? "ol" : "ul"); bubble.appendChild(list);
        (bl.ol || bl.ul).forEach(function (t) { var li = document.createElement("li"); list.appendChild(li); pieces.push({ el: li, text: t }); });
      }
    });
    var i = 0, w = 0, words = pieces.length ? pieces[0].text.split(" ") : [];
    (function tick() {
      if (my !== runId) return;
      if (i >= pieces.length) {
        bubble.classList.remove("caret");
        pieces.forEach(function (pc) { pc.el.innerHTML = fmt(pc.text); });
        finish(msg, answer); done(); return;
      }
      w++;
      pieces[i].el.textContent = words.slice(0, w).join(" ");
      pieces[i].el.classList.add("caret");
      if (w >= words.length) {
        pieces[i].el.classList.remove("caret");
        i++; w = 0; words = i < pieces.length ? pieces[i].text.split(" ") : [];
      }
      scroll();
      setTimeout(tick, 28);
    })();
  }

  function finish(msg, answer) {
    var meta = document.createElement("div");
    meta.className = "msg__meta";
    if (answer.src) meta.innerHTML = '<a class="msg__src" href="#">' + icon("book", "icon--sm") + 'From: ' + answer.src + '</a>';
    msg.appendChild(meta);
    scroll();
  }

  function showError(msg, q) {
    msg.classList.add("msg--error");
    msg.querySelector(".msg__bubble").textContent = "Sorry, I couldn't answer just now. Check your connection and try again.";
    var retry = document.createElement("button");
    retry.type = "button"; retry.className = "btn btn--secondary"; retry.textContent = "Try again";
    retry.addEventListener("click", function () { msg.remove(); answerTo(q); });
    msg.appendChild(retry);
    busy = false; syncSend();
  }

  /* Signed out since the page opened (approved 2026-12-16). */
  function showSignedOut(msg) {
    msg.classList.add("msg--error");
    msg.querySelector(".msg__bubble").innerHTML = 'You\'ve been signed out. <a href="#">Sign in again</a> to keep chatting.';
    busy = false; syncSend(); scroll();
  }

  function answerTo(q) {
    busy = true; syncSend();
    var msg = addBot();
    var my = ++runId;
    setTimeout(function () {
      if (my !== runId) return;
      var fail = document.body.getAttribute("data-help-fail");
      if (fail === "signedout") { showSignedOut(msg); return; }
      if (fail === "on") { showError(msg, q); return; }
      stream(msg, pick(q, mode()), function () { busy = false; syncSend(); });
    }, 700);
  }

  function ask(q) {
    q = q.trim();
    if (!q || busy) return;
    var empty = log.querySelector(".help-empty");
    if (empty) empty.remove();
    addUser(q);
    input.value = ""; grow(); syncSend();
    answerTo(q);
  }

  function syncSend() { sendBtn.disabled = busy || !input.value.trim(); }
  function grow() { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 140) + "px"; }

  launcher.addEventListener("click", open);
  panel.querySelector("[data-help-close]").addEventListener("click", close);
  panel.querySelector("[data-help-new]").addEventListener("click", renderEmpty);
  panel.querySelector("form").addEventListener("submit", function (e) { e.preventDefault(); ask(input.value); });
  input.addEventListener("input", function () { grow(); syncSend(); });
  input.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(input.value); }
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && document.body.classList.contains("help-open")) close();
  });

  /* ---------- Prototype controls ---------- */
  function addDemoRow(label, attr, options) {
    var demo = document.querySelector(".demo");
    if (!demo) return;
    var row = document.createElement("div");
    row.className = "demo__row";
    row.appendChild(document.createTextNode(label + ": "));
    options.forEach(function (o) {
      var b = document.createElement("button");
      b.type = "button"; b.textContent = o[1];
      b.addEventListener("click", function () {
        o[2]();
        row.querySelectorAll("button").forEach(function (x) { x.setAttribute("aria-pressed", String(x === b)); });
      });
      row.appendChild(b);
    });
    row.querySelector("button").setAttribute("aria-pressed", "true");
    (demo.querySelector(".demo__body") || demo).appendChild(row);
  }

  function seedConversation() {
    open();
    renderEmpty();
    log.innerHTML = "";
    addUser("What is a UCR and why do I need one?");
    var m = addBot();
    var a = ANSWERS.ucr;
    var bubble = m.querySelector(".msg__bubble");
    bubble.innerHTML = a.blocks.map(function (b) { return "<p>" + fmt(b.p) + "</p>"; }).join("");
    finish(m, a);
    addUser("Where do I find the exporter's name?");
    answerTo("Where do I find the exporter's name?");
  }

  /* app.js builds the Prototype panel first (it is loaded before this file). */
  window.addEventListener("load", function () {
    addDemoRow("Help", "view", [
      ["closed", "Closed", function () { renderEmpty(); close(); }],
      ["empty", "Open", function () { renderEmpty(); open(); }],
      ["chat", "Conversation", seedConversation]
    ]);
    addDemoRow("Mode", "mode", [
      ["learning", "Learning", function () { document.body.setAttribute("data-help-mode", "learning"); }],
      ["assessment", "Assessment", function () { document.body.setAttribute("data-help-mode", "assessment"); open(); }]
    ]);
    addDemoRow("Network", "fail", [
      ["ok", "Working", function () { document.body.removeAttribute("data-help-fail"); }],
      ["fail", "Failing", function () { document.body.setAttribute("data-help-fail", "on"); }],
      ["signedout", "Signed out", function () { document.body.setAttribute("data-help-fail", "signedout"); }]
    ]);
  });
})();
