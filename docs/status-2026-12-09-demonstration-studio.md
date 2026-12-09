# Demonstration studio — status, 2026-12-09

Work on the studio is paused here so the Theory page redesign can start.
Latest commit: `ab7a9c5` on `feat/clear-desk-ui` (not pushed).
Previous audit: `docs/audit-2026-12-04-demonstration-recording.md`.

## Done and committed

- **Recording → guide steps** land on the right screens (Preparation and
  Consignment application screens, record screens); file uploads become
  *attach* steps; a record screen reached after a save folds into the save.
- **Event ordering fixed.** The recorder stamps each event (`at`) and each
  batch (`sent_at`); the server stores `DemonstrationEvent.occurred_at`.
  Conversion sorts by it when present; older recordings keep sequence order.
- **Popups closed without a pick** (e.g. a UCR search opened then closed)
  are dropped from the steps.
- **UCR handling on application screens:** UCR No. is search-only
  (read-only), the popup searches by `number`; Master No. is mandatory and
  editable only for Sub Consignment.
- **Earlier work in the studio:** while recording, Search UCR, the
  application UCR popup and the Preparation/Consignment application searches
  list the UCRs and applications from *all* the instructor's recordings;
  outside the studio none is listed. A recording can build on an earlier
  recording's UCR; a draft application, MDA request or BOE continued in a
  recording moves into it. A continued draft UCR stays on the recording that
  made it (the "A UCR I made before" reference design).
- **Discard** moves a UCR a later recording still uses into that recording
  instead of deleting it.
- Simulator UI pieces done alongside: application folder tabs, Item tab (List
  only; Item No. link; Item Price FCY editable; FOB over-limit alert on Tab),
  TIN/NID importer choice, ICUMS grid tables (eDocuments, Search UCR),
  action buttons keep their size, sidebar toggles fixed.

## Known limits

- The built-in browser pane suppresses `alert`/`confirm`, so save pop-ups
  that lead to the next tab don't show there; use Chrome for recording.
- Don't open simulator pages in the pane while a recording is bound to it —
  they get recorded.

## Still open

1. Re-record one full flow through to the BOE to confirm the ordering fix;
   consider discarding the old recording `566069d3` (the ~40 Search clicks).
2. UCR search on Master Application, Letter of Commitment and BOE
   (Clearance) — needs Bernard's ICUMS screenshots.
3. Audit leftovers: "New Master Request" radio label shows "consignment";
   MDA shows "Approved" before Submit; tab-click noise in steps.
4. Grid look for the other search-page tables (maybe later).
5. `.claude/skills/demonstration-studio/SKILL.md` (uncommitted) needs updating:
   ordering is fixed, earlier-work rules above, and the two corrections from
   the other agent (`lesson_workspace_context()`, `tests/demonstration_world.py`).
