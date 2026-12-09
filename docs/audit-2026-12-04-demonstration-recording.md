# Audit — demonstration recording, end-to-end run (2026-12-04)

Status at pause: **nothing below is committed.** Work resumes Wednesday
2026-12-09. No fixes were made after Bernard asked to stop; this file only
records state, findings and open decisions.

## 1. What was changed today (uncommitted)

| Area | Change | Files |
|---|---|---|
| Consignment save while recording | Recording save/submit now reuse the ordinary parser (empty numbers accepted, every field kept); UCR lookup scoped to the recording; submit applies the last changes before submitting. Fixed the 500 "'' value must be a decimal number". | `scenarios/views.py`, `scenarios/demonstration_consignment.py` |
| UCR attachments while recording | Attachments are accepted and validated like the ordinary save; files are deleted when a recording is discarded. | `scenarios/demonstration_ucr.py` |
| Marking UCR documents | A document row the instructor attached a file to can be an assessment check (`document:<code>`): same reference **and** a file attached. Rows without a file are not offered. | `hybrid/assessments.py`, `hybrid/conversion.py` |
| Self-filled values | Values the page fills in are noted once per section ("Service Provider fills in: …"); repeated/cleared refills are dropped. | `hybrid/conversion.py` |
| Step screens | Preparation Application (create/search) and the direct consignment route are guide screens. Record screens (UCR details, MDA application, BOE declaration) may be named by steps; the learner guide matches them by address pattern. A screen a save moves to is still not its own step. | `scenarios/bindings.py`, `hybrid/conversion.py`, `hybrid/models.py`, `hybrid/forms.py`, `hybrid/views.py`, `static/js/guided-practical.js` (v=20261204-1) |
| Attachments in guides | File inputs record as kind `file`; conversion makes one "Attach a file in Attached file" step per file (demo file name not shown); guide completes when a file is chosen. New step action `attach` + migration `0025_step_attach_action` (applied to the dev DB). | `static/js/demonstration-recorder.js` (v=20261204-1), `templates/core/base_simulator.html`, `hybrid/demonstrations.py`, `hybrid/migrations/0025_step_attach_action.py` |

Tests: new `tests/test_demonstration_consignment_save.py`,
`tests/test_assessment_document_checks.py`, 7 new cases in
`tests/test_demonstration_conversion.py`; updated UCR save/submit, stage2e and
`test_hybrid_workspace.py` (its "forbidden screen" example moved from
`ucr-detail`, now allowed, to `hybrid-roadmap`).
Full suite: **1581 passed, 1 skipped**; deselected the known pre-existing
flaky `test_stage3_opening_lifecycle::test_concurrent_first_opening_returns_the_one_persisted_generation`.

## 2. The built-in browser pop-up message (×6)

Bernard's reading is correct. These Save buttons report through
`window.alert(...)`, which the built-in browser pane cannot display:

- `static/js/application-form.js` — application created, item saved, save/submit results.
- `templates/scenarios/single_window_create_consignment_application.html` — application created/copied.
- `templates/scenarios/boe_declaration.html` — "Saved as draft…", save failures.

In the second recording **every Save/Submit click has a matching saved
record**, so the six pop-ups were success messages, not errors. Chrome shows
them normally. Not a bug in the simulator; only a limit of the pane.

## 3. Second recording reviewed

Session `f0233e4c-8476-40b5-a122-a567b4c2d4f6`, lesson "course lesson",
stopped, 315 events → **107 proposed steps**. Flow captured: UCR (fill, Save,
Submit) → Preparation Application → consignment application (General,
Transport, Invoice, 3 items + duplicate + update, Confirmation) → MDA request
created (MOTI · IDF1 · IDF09) → MDA application (Save, Approval, I Agree,
Submit). **No BOE** in this recording; the consignment application itself was
not submitted (the MDA request was created from Confirmation).

What converts correctly: screens, typed values, choices, popup picks, the
self-filled notes (e.g. Invoice NCY values, HS code name), item rows, the MDA
screen as its own step screen.

### Findings (not fixed)

1. **Events arrive out of order (main open problem).** Saves and page-opens
   are logged by the server instantly; the clicks that caused them are sent by
   the recorder in batches, so they often land *after*. Effects seen in this
   recording:
   - Step 38 "Click Search UCR" is said to open the consignment application
     screen; it was really "Create Application Form" (step 40).
   - MDA saves are paired with the wrong clicks: steps 98/99 (Transport,
     Invoice tabs) claim "MDA application is saved"; step 106 (Confirmation)
     claims the save; step 107 **Submit** gets no check at all.
   - Step 96 (the PCD… link) doesn't register as opening the MDA screen.
   - Proposed fix (needs approval): the recorder stamps each action with its
     on-screen time and conversion orders events by that time (or the recorder
     sends clicks immediately). Nothing visible changes for the instructor.
2. **Wrong radio label.** Step 37 reads "Choose New Master Request — shows
   'consignment'"; the recorder took a radio group's label/value from the
   wrong text on the Preparation Application screen. Needs a look at how
   `demonstration-recorder.js` labels radios there.
3. **MDA status wording.** Step 106 says "saved as AP, Approved" before Submit.
   Check whether the simulator auto-approves the MDA application on
   Confirmation, and whether that matches the ICUMS documents.
4. **Tab clicks become steps.** "Click Transport / Invoice / Item / Approval"
   are kept as steps (fine as navigation), but tab re-visits (steps 65–67)
   add noise. Decide whether repeated tab clicks should collapse.
5. **Popup search without a pick.** Steps 51–53 (port of departure search,
   typed "IRELAND", closed) stay as separate steps because nothing was picked.
   Acceptable, but could be folded or dropped.

## 4. Open decisions / pending work for Wednesday

- Approve (or not) the event-ordering fix in §3.1 — it should come first, then
  re-record.
- Findings §3.2–3.5: which to fix.
- Service Provider: shown for demonstration only, not recorded as a learner
  value; per-account assignment for now (auto-assign later).
- Exporter "Contact No." blank between fills — left to my judgement; the
  "typed again keeps the last value" rule now covers it.
- Preparation Application guidance (which MDA an HS code needs) is not built yet.
- Unfinished answer: where the "MDA Branch list"
  (`static/js/opt-in-out-branches.js`) values are used by lessons/assessments/finals.
- A BOE leg still needs recording to check that part of the chain.
- Commit today's work once Bernard approves (branch `feat/clear-desk-ui`).
