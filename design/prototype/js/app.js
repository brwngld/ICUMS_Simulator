/* Clear Desk prototype — shared behaviour.
   Works from file:// (double-click a page): no modules, no fetch.
   - Icon sprite injected once; pages use <svg class="icon"><use href="#i-name"></use></svg>.
   - [data-nav-toggle]: collapses the sidebar on desktop, opens it as a drawer below 1024px.
   - [data-nav-close] / .scrim: closes the drawer.
   - [data-menu-toggle="id"]: opens/closes a dropdown menu.
   - [role=tablist]: arrow-free click tabs; panels found by aria-controls.
   - [data-demo-set="key:value"]: sets <body data-key="value"> so CSS shows that state.
   - [data-demo-min]: minimises the demo panel. */
(function () {
  "use strict";
  // One copy per page: a second include would bind every toggle twice.
  if (window.__clearDesk) return;
  window.__clearDesk = true;

  var ICONS = {
    home: '<path d="M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
    book: '<path d="M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2z"/><path d="M4 19V5"/>',
    monitor: '<rect x="3" y="4" width="18" height="14" rx="2"/><path d="M8 21h8"/>',
    check: '<path d="M5 12l5 5L20 7"/>',
    checksq: '<path d="M9 11l3 3 8-8"/><path d="M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9"/>',
    award: '<circle cx="12" cy="8" r="5"/><path d="M8.5 12.5L7 22l5-3 5 3-1.5-9.5"/>',
    layers: '<path d="M3 7l9-4 9 4-9 4-9-4z"/><path d="M3 12l9 4 9-4"/><path d="M3 17l9 4 9-4"/>',
    bell: '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/>',
    menu: '<path d="M4 6h16M4 12h16M4 18h16"/>',
    panel: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/>',
    x: '<path d="M18 6L6 18M6 6l12 12"/>',
    chevdown: '<path d="M6 9l6 6 6-6"/>',
    chevright: '<path d="M9 18l6-6-6-6"/>',
    chevleft: '<path d="M15 18l-6-6 6-6"/>',
    user: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
    lock: '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
    help: '<circle cx="12" cy="12" r="9"/><path d="M9.5 9a2.5 2.5 0 0 1 4.9.7c0 1.7-2.4 2.3-2.4 3.8"/><path d="M12 17h.01"/>',
    logout: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="M16 17l5-5-5-5"/><path d="M21 12H9"/>',
    search: '<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/>',
    file: '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6"/>',
    cog: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    phone: '<path d="M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2"/>',
    mail: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 7l9 6 9-6"/>',
    share: '<circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><path d="M8.6 13.5l6.8 4M15.4 6.5l-6.8 4"/>',
    flag: '<path d="M4 21V4h12l-2 4 2 4H4"/>',
    video: '<rect x="3" y="6" width="13" height="12" rx="2"/><path d="M16 10l5-3v10l-5-3"/>',
    globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18"/>',
    grid: '<rect x="4" y="4" width="7" height="7" rx="1"/><rect x="13" y="4" width="7" height="7" rx="1"/><rect x="4" y="13" width="7" height="7" rx="1"/><rect x="13" y="13" width="7" height="7" rx="1"/>',
    star: '<path d="M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1-4.4-4.3 6.1-.9z"/>',
    calc: '<rect x="6" y="3" width="12" height="18" rx="1"/><path d="M10 8h4M10 12h4"/>',
    code: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 10h4v6H7zM13 10h4v6h-4z"/>',
    copy: '<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/>',
    cargo: '<rect x="8" y="3" width="8" height="6" rx="1"/><path d="M5 17c2-4 12-4 14 0"/><path d="M4 20h16"/><circle cx="12" cy="13" r="1.5"/>',
    ship: '<path d="M12 3v5"/><rect x="8" y="7" width="8" height="4"/><path d="M4 14h16l-2.5 5h-11z"/>',
    schedule: '<rect x="5" y="4" width="10" height="14"/><circle cx="15" cy="15" r="3.5"/><path d="M17.5 17.5l2.5 2.5"/>',
    manifest: '<path d="M4 7h6l2 2h8v11H4z"/><path d="M10 13h6M10 16h4"/>',
    download: '<path d="M12 4v11"/><path d="M7 10l5 5 5-5"/><path d="M5 20h14"/>',
    refresh: '<path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4v7h-7"/>',
    list: '<path d="M9 6h11M9 12h11M9 18h11"/><path d="M4 6h.01M4 12h.01M4 18h.01"/>',
    pencil: '<path d="M4 20l4-1 11-11-3-3L5 16z"/><path d="M14 6l3 3"/>',
    send: '<path d="M21 3L10 14"/><path d="M21 3l-7 18-4-7-7-4z"/>',
    shield: '<path d="M6 3h9l4 4v14H6z"/><path d="M13 13l3-1.5 3 1.5v3c0 2-1.5 3-3 3.5-1.5-.5-3-1.5-3-3.5z"/>'
  };

  function injectSprite() {
    var defs = Object.keys(ICONS).map(function (name) {
      return '<symbol id="i-' + name + '" viewBox="0 0 24 24">' + ICONS[name] + "</symbol>";
    }).join("");
    document.body.insertAdjacentHTML("afterbegin",
      '<svg aria-hidden="true" style="position:absolute;width:0;height:0;overflow:hidden">' + defs + "</svg>");
  }

  /* data-when="key:value [key:value]": visible while <body data-key="value">.
     Group values let one element cover several states. */
  var GROUPS = {
    "access:card": ["access:not-issued", "access:expiring", "access:expired"],
    "portal:not-in": ["portal:signed-out", "portal:signing-in"]
  };
  function applyStates() {
    var data = document.body.dataset;
    document.querySelectorAll("[data-when]").forEach(function (el) {
      var show = el.getAttribute("data-when").split(/\s+/).some(function (token) {
        return (GROUPS[token] || [token]).some(function (pair) {
          var kv = pair.split(":");
          return data[kv[0]] === kv[1];
        });
      });
      el.hidden = !show;
    });
    /* data-demo-set may hold several "key:value" pairs separated by spaces;
       a button shows as pressed when every pair is the current state. */
    document.querySelectorAll("[data-demo-set]").forEach(function (b) {
      var on = b.getAttribute("data-demo-set").split(/\s+/).every(function (pair) {
        var kv = pair.split(":");
        return data[kv[0]] === kv[1];
      });
      b.setAttribute("aria-pressed", String(on));
    });
  }

  var DESKTOP = window.matchMedia("(min-width: 1024px)");

  function setNavExpanded(expanded) {
    document.querySelectorAll("[data-nav-toggle]").forEach(function (btn) {
      btn.setAttribute("aria-expanded", String(expanded));
      btn.setAttribute("aria-label", expanded ? (DESKTOP.matches ? "Collapse sidebar" : "Close menu") : (DESKTOP.matches ? "Expand sidebar" : "Open menu"));
    });
  }

  function syncNav() {
    var body = document.body;
    if (DESKTOP.matches) {
      body.classList.remove("nav-open");
      setNavExpanded(!body.classList.contains("nav-collapsed"));
    } else {
      setNavExpanded(body.classList.contains("nav-open"));
    }
  }

  function closeMenus(except) {
    document.querySelectorAll(".menu.is-open").forEach(function (menu) {
      if (menu === except) return;
      menu.classList.remove("is-open");
      var owner = document.querySelector('[data-menu-toggle="' + menu.id + '"]');
      if (owner) owner.setAttribute("aria-expanded", "false");
    });
  }

  document.addEventListener("click", function (event) {
    var t = event.target;

    var navToggle = t.closest("[data-nav-toggle]");
    if (navToggle) {
      if (DESKTOP.matches) document.body.classList.toggle("nav-collapsed");
      else document.body.classList.toggle("nav-open");
      syncNav();
      return;
    }
    if (t.closest("[data-nav-close]")) {
      document.body.classList.remove("nav-open");
      syncNav();
      return;
    }

    var menuToggle = t.closest("[data-menu-toggle]");
    if (menuToggle) {
      var menu = document.getElementById(menuToggle.getAttribute("data-menu-toggle"));
      var open = !menu.classList.contains("is-open");
      closeMenus(menu);
      menu.classList.toggle("is-open", open);
      menuToggle.setAttribute("aria-expanded", String(open));
      return;
    }
    if (!t.closest(".menu")) closeMenus();

    var tab = t.closest('[role="tab"]');
    if (tab && tab.closest('[role="tablist"]')) {
      var list = tab.closest('[role="tablist"]');
      list.querySelectorAll('[role="tab"]').forEach(function (other) {
        var selected = other === tab;
        other.setAttribute("aria-selected", String(selected));
        var panelId = other.getAttribute("aria-controls");
        var panel = panelId && document.getElementById(panelId);
        if (panel) panel.hidden = !selected;
      });
      return;
    }

    /* [data-press]: a toggle button; inside [data-press-group] only one stays pressed. */
    var press = t.closest("[data-press]");
    if (press) {
      var group = press.closest("[data-press-group]");
      if (group) {
        group.querySelectorAll("[data-press]").forEach(function (b) { b.setAttribute("aria-pressed", String(b === press)); });
      } else {
        press.setAttribute("aria-pressed", String(press.getAttribute("aria-pressed") !== "true"));
      }
      return;
    }

    /* [data-save]: prototype Save. Fills the field named by data-save-fill with
       data-save-value and enables the button named by data-save-enable. */
    var save = t.closest("[data-save]");
    if (save) {
      var fill = document.querySelector(save.getAttribute("data-save-fill"));
      var enable = document.querySelector(save.getAttribute("data-save-enable"));
      if (fill) fill.value = save.getAttribute("data-save-value");
      if (enable) enable.disabled = false;
      return;
    }

    var demo = t.closest("[data-demo-set]");
    if (demo) {
      demo.getAttribute("data-demo-set").split(/\s+/).forEach(function (pair) {
        var kv = pair.split(":");
        document.body.setAttribute("data-" + kv[0], kv[1]);
      });
      applyStates();
      return;
    }
    if (t.closest("[data-demo-min]")) {
      t.closest(".demo").classList.toggle("is-min");
    }
  });

  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape") return;
    closeMenus();
    if (document.body.dataset.portal === "signing-in") {
      document.body.dataset.portal = "signed-out";
      applyStates();
    }
    if (document.body.classList.contains("nav-open")) {
      document.body.classList.remove("nav-open");
      syncNav();
    }
  });

  DESKTOP.addEventListener("change", syncNav);
  /* Light/Dark switch (dark theme mock-up, 2026-12-10). The choice is kept in
     localStorage so every prototype page opens in the same theme. Simulator
     pages keep their own light look, so they get no switch. */
  function setupTheme() {
    if (document.querySelector(".sim-top")) return;
    var root = document.documentElement;
    var saved = localStorage.getItem("proto-theme") === "dark" ? "dark" : "light";
    root.setAttribute("data-theme", saved);
    var demo = document.querySelector(".demo");
    if (!demo) {
      demo = document.createElement("div");
      demo.className = "demo";
      demo.setAttribute("aria-label", "Prototype controls");
      demo.innerHTML = '<div class="row row--between"><strong>Prototype</strong><button type="button" class="demo__toggle" data-demo-min>–</button></div><div class="demo__body"></div>';
      document.body.appendChild(demo);
    }
    var row = document.createElement("div");
    row.className = "demo__row";
    row.innerHTML = 'Theme: <button type="button" data-theme-pick="light">Light</button><button type="button" data-theme-pick="dark">Dark</button>';
    (demo.querySelector(".demo__body") || demo).insertBefore(row, (demo.querySelector(".demo__body") || demo).firstChild);
    function mark() {
      row.querySelectorAll("[data-theme-pick]").forEach(function (b) {
        b.setAttribute("aria-pressed", String(b.dataset.themePick === root.getAttribute("data-theme")));
      });
    }
    row.addEventListener("click", function (event) {
      var pick = event.target.closest("[data-theme-pick]");
      if (!pick) return;
      root.setAttribute("data-theme", pick.dataset.themePick);
      localStorage.setItem("proto-theme", pick.dataset.themePick);
      mark();
    });
    mark();
  }

  injectSprite();
  setupTheme();
  applyStates();
  syncNav();
})();
