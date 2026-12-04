# Demonstration → guide plan

**Goal.** Everything in the simulator (links, forms, buttons, lookups, dates)
is recordable. An instructor records a demonstration in the Demonstration
Studio, and the recording becomes a course: a written and visual guide to
filling each form, submitting it, and the errors that can occur.

**Ground rules (agreed 2026-12-02)**
- Demonstration data is fictional, so demonstrations may record the values
  typed. Learner activity stays value-free: learners never get the recorder.
- Each lesson comes with a document pack (bill of lading, invoice, packing
  list, …) that students follow. Guide steps say which document field each
  value comes from.
- Phases 1–3 are piloted on one procedure first, **Import UCR → Consignment
  application**, before widening to every form.
- Templates, theme and copy stay locked (see `AGENTS.md`): any label, markup
  or text change is proposed and approved first.

Background: the 2026-12-02 audit (`tmp/recorder-audit-2026-12-02.md`, local
only) and the studio-frame fixes in commits `5821d07` and `44057d9`.

| Phase | Status |
|---|---|
| 1. Capture everything | **Mostly done**: built and committed (`e8ac1cd`); 3 items open |
| 2. Document pack per lesson | Not started |
| 3. Recordings become a real guide | **Mostly done** (2026-12-03, not committed); 2 items open |
| 4. Visuals | Not started (decision needed) |
| 5. Errors | Not started |

---

## Phase 1: Capture everything (mostly done)

Commit `e8ac1cd`, pushed to `feat/theory-experience-faithful`.

- [x] **Values in demonstrations.** Recorded for text, date, dropdown,
  checkbox and file-name fields, with the section each field sits in.
  Password-type and secret-named fields are still skipped.
- [x] **Lookup row picks.** The pick (list name plus the row's code and
  description) is recorded, along with every field the pick fills
  (`source: lookup`). Fields filled by script are marked `source: script`.
  Verified live on UCR create.
- [x] **Every simulator screen records its opening.** Screens are derived from
  the service-area URLconf, so new screens are included automatically. Screens
  without a named code record `screen.opened`. Write-only routes are excluded.
- [x] **Stable names and labels, without template edits.** Controls are named by
  section › label instead of DOM position. Probe of 22 screens: 0 positional
  names, 0 unlabelled controls, 0 shared names.
- [x] **Recorder reliability.** The network-failure stall is fixed. Text left
  in a focused field and Enter-to-search are recorded.
- [x] Recorder cache-busting version bumped in `base_simulator.html`
  (approved).

**Open before Phase 1 can be called complete**
- [ ] **Probe the screens that need an existing record:** BOE declaration,
  UCR detail and amend, MDA consignment application, consignment-document
  create. They need seeded demonstration records.
- [ ] **Guard against unnamed controls.** The planned test that fails when a
  control has no stable name needs a browser test runner, which the project
  doesn't have. Options: add Playwright to the test setup, or keep the live
  probe script as a documented manual check.
- [ ] **Batch admission.** One invalid event still drops its whole batch (up
  to 40 events), and a 403 silently switches the recorder off for the page.
  Decide whether to admit valid events individually.

**Known limits**
- A field identified by its label gets a new name if the label is renamed.
  Fields with an `id` or `name` don't.
- The studio timeline stores values but doesn't display them yet (Phase 3).

## Phase 2: Document pack per lesson

- [ ] Link the existing `BillOfLading` and `CommercialDocument` (invoice,
  packing list) models and their PDFs to `HybridLesson`. They currently
  belong to the older `ScenarioVersion`.
- [ ] The instructor picks or builds the pack for a lesson. Students download
  it beside the lesson.
- [ ] During review, link each recorded value that matches a document field to
  that field ("FOB 2,450.00 — Commercial Invoice → FOB").
- [ ] A second pack with different values becomes a practice exercise for the
  same guide.

## Phase 3: Recordings become a real guide

- [x] Conversion (`hybrid/conversion.py`) uses every event: navigation,
  interactions, picks and values. One step per action (open, click, type,
  choose, tick, pick), with the control (`PracticalStep.target`) and value.
- [x] Group the steps by screen and form section: *Open Create UCR → Regime: EX
  → Exporter TIN (from invoice) → … → Save → Submit*. ("From invoice" waits
  for Phase 2.)
- [x] Cover every form: UCR, consignment application, MDA, BOE. Steps come
  from the recorder's generic events; saves of all four are checked against
  the saved record. Only UCR has been tried live.
- [x] The instructor edits the step wording in the Review tab.
- [ ] The studio timeline (Record stage) shows the recorded values.
- [ ] Check published guides against the current simulator and flag steps
  whose control or screen no longer exists.

## Phase 4: Visuals (decision needed)

- [ ] Choose between:
  - **live highlight (recommended):** the student's simulator highlights the
    field each step refers to, through the existing guide panel. Always
    current.
  - **screenshots per step:** printable and exportable, but they go stale when
    screens change.
- [ ] Build the chosen option.

## Phase 5: Errors

- [ ] The instructor triggers simulator errors on purpose while recording, and
  each is captured as field + error code. The server currently refuses
  validation text by design, so this needs a code-based rule.
- [ ] These become "what can go wrong" steps.
- [ ] Later: a catalogue of real ICUMS errors that the same steps can point to.

---

## Related open items from the audit

- [ ] Simulator top menu: six tabs go nowhere (`href="#"`): Collection, Agent
  Management, e-Docs, Post Clearance Audit, AEO, DW Service. *Template, needs
  approval.*
- [ ] Portal page: 11 placeholder links and one form with `action="#"`.
  *Template, needs approval.*
- [ ] The admin logout form inside the studio frame really signs the
  instructor out before the frame bounces back.
- [ ] The UCR attachment filename link opens inside the frame and is bounced;
  the "View" link opens a new tab and works.
- [ ] `DEMONSTRATION_ROUTE_PERMISSIONS` lists `clearance-cpcs`, but the real
  route name is `clearance-cpc-search`.
