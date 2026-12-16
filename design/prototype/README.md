# Clear Desk prototype

Working HTML/CSS/JS for the UI redesign, converted from the two design canvases
(app screens and simulator screens). It is **not** part of the Django app:
nothing in `templates/` or `static/` uses it, and the theme/copy lock in
`AGENTS.md` still applies until each screen is approved and moved over.

## Open it

Double-click `index.html` — no server, no build. (Fonts load from Google Fonts
when online; offline it falls back to the system font.)

## Layout

| Path | What |
|---|---|
| `css/tokens.css` | Every colour, radius and type size. Change a token, every screen follows. |
| `css/app.css` | Shell (Unfold-style sidebar + header) and shared components. |
| `css/pages.css` | Per-screen arrangement only. |
| `js/app.js` | Icon sprite, sidebar collapse/drawer, account menu, tabs, prototype state switches. |
| `*.html` | One responsive page per screen. |

Breakpoints: base = phone, `768px` = tablet, `1024px` = desktop (sidebar
becomes static and collapsible; below it the same sidebar is a drawer).

## Screen status (2026-12-02)

| Screen | Status |
|---|---|
| Student dashboard | Approved |
| Lesson workspace | Partly approved — simulator pane needs the full UCR form |
| Simulator portal | In review |
| Create UCR, Foundations | Draft |
| Instructor dashboard (2026-12-10) | Approved — implemented 2026-12-10; row actions as buttons |
| Theory builder (2026-12-09) | Approved — implemented 2026-12-09 |
| Theory builder · lesson editor (2026-12-10) | Approved — implemented 2026-12-10 |
| Text editor toolbar (2026-12-10) | Approved — implemented 2026-12-10 |
| Instructor sidebar (2026-12-10) | Approved — implemented 2026-12-10 |
| Student record (2026-12-10) | In review |
| Simulator access issued (2026-12-10) | In review |
| Theory builder · level ladder (2026-12-10) | Approved 2026-12-11 |
| Dark theme, every app page (2026-12-10) | Approved — implemented 2026-12-10 |
| Help assistant chat (2026-12-16) — `help-assistant.html`, `css/help-chat.css`, `js/help-chat.js` | Approved 2026-12-16 — look and copy; answers are canned until the Claude backend is built; signed-out message added 2026-12-16 |

## States

Pages with states have a small "Prototype" panel bottom-right:
simulator access (not issued / expiring / expired / active) on the dashboard;
simulator sign-in (signed out / signing in / signed in) and service provider
(assigned / not assigned) on the portal. These panels are prototype-only.

Dark theme (approved and implemented 2026-12-10): every app page's Prototype
panel has a Theme switch (Light / Dark); the choice carries across pages. The
dark colours are in `css/tokens.css`. Simulator pages, and pictures of paper
documents, stay light.
