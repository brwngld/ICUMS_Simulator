# Lesson authoring audit — 2026-12-03

What is built today for creating theory and practical content, measured
against the two lesson types Bernard wants:

1. **Theory lesson** — reading only, with optional attachments, shown in the
   two-panel layout (reading left, the other panel right).
2. **Theory & Practical lesson** — reading plus a practical made by recording
   in the Demonstration Studio.

Counts are from the local database on 2026-12-03.

---

## 1. What exists

There are **three separate authoring systems**, each with its own hierarchy,
its own learner pages and its own publishing rules.

### A. Theory builder (`/instructor/courses/`)

| Part | What it is |
|---|---|
| Hierarchy | Programme → edition (version) → course → module → lesson |
| Lesson editor | 4 tabs: Lesson details · Sections · Practice · Review |
| Lesson content | Summary, objectives (one per line), key terms (`Term :: definition`), and content blocks of three kinds (text, example, notice) shown as the sections Objectives / Concepts / Example / Note |
| Practice | Multiple-choice practice questions per lesson |
| Assessments | Module assessments and a final exam (question bank, versions) |
| Attachments | `Resource` = a title + **URL only**, no file upload, and only editable in `/admin/`. Shown as a link list on the lesson page |
| Practical | A separate "practical builder": a scenario state machine (stages, actions, simulator page per stage, saved-record state that proves completion, training documents with answer keys) |
| Learner view | `/theory/<module>/<lesson>/`: one-column lesson page, section by section. **No simulator panel** |
| Data | 5 programmes, 92 lessons, 1,100 content blocks, 38 assessments, 3 scenario practicals, **10 learner enrolments** |

### B. Theory & Practical builder (`/instructor/hybrid/`)

| Part | What it is |
|---|---|
| Hierarchy | Programme → edition → course → module → lesson (a second, parallel set of tables) |
| Lesson kinds | "Guided Material Study" or "Interactive Practical", chosen when the lesson is created |
| Lesson editor | 4 tabs: Lesson details · Theory & guidance · Materials & knowledge checks (guided) **or** Practical activities (practical) · Review & publish |
| Theory | One rich-text reading (headings become the learner's section markers) |
| Guided material study | Uploaded files (`LessonMaterial`) + optional multiple-choice knowledge checks |
| Practical activities | Ordered steps: title, instruction, expected outcome, hint, simulator screen. Each step has checks: *saved record* (record type, status, exact field values), *screen opened*, or *stage evidence* |
| Practical workflows | On top of steps: workflows with start mode, step assignment, dependencies, record roles, and checkpoint-to-role binding. **Optional at runtime**: a step not in a workflow works on its own |
| Publishing | Per edition; readiness checks every lesson, course and workflow |
| Learner view | `/hybrid/lessons/<id>/`: the two-panel workspace. Left: reading, step journey, Previous / Hint / Check my work / Next. Right: the simulator (practical) or a **list of material links** (guided) |
| Data | 4 programmes (all test drafts), 4 lessons (all practical), 2 steps, 1 workflow, 0 materials, 0 knowledge checks, **0 learner enrolments** |

### C. Demonstration Studio (per practical lesson)

| Part | What it is |
|---|---|
| Recording | Start / pause / stop / discard; the instructor works in the real simulator inside the studio frame. Records every screen opened, records saved/updated, and field values, lookup picks and clicks (Phase 1 of `docs/demonstration-guide-plan.md`) |
| Conversion | A stopped recording becomes *proposed* steps: screens visited, then milestones for **UCR, consignment application, MDA and BOE** (save, submit). Each record milestone proposes a saved-record check, and a "what to type" table read from the saved demonstration record |
| Applying | The instructor ticks/edits proposals and applies them once; they become ordinary practical steps |
| Reference Library | A saved demonstration UCR can be kept as a reference (Working → Approved → Retired) |
| Data | 7 demonstration sessions |

### D. Practice Desk spike (`/test`)

A one-off page that already shows **theory beside the simulator** for a theory
lesson section and a guided practical. It is the closest thing to lesson type 1,
but it is a spike, not part of either builder.

---

## 2. Gaps against the two lesson types

### Lesson type 1 — Theory lesson with optional attachment

| Need | Today | Gap |
|---|---|---|
| One simple reading editor | Theory builder: summary + objectives + key terms + 3 block kinds + 4 sections. T&P builder: one rich reading ✔ | Theory builder is more than "write the reading" |
| Optional attachments (files) | Theory builder: URL links only, admin-only. T&P "Guided Material Study": file upload ✔ | Theory builder cannot upload a file |
| Two-panel layout (reading left, attachment right) | Theory lessons: single column. Guided study: two panels, but the right panel is a **link list**; files open in a new tab | No in-panel document viewer anywhere |
| Built in the same place as type 2 | Two builders | Two systems for one job |

**Closest match today:** a T&P "Guided Material Study" lesson. It needs an
in-panel viewer for the attachment, and it carries knowledge checks you did not
ask for.

### Lesson type 2 — Theory & Practical with the Demonstration Studio

| Need | Today | Gap |
|---|---|---|
| Record, then get steps | Works: record → proposals → apply ✔ | Proposals are generated for screens + UCR/consignment/MDA/BOE saves only; clicks and field-by-field values are captured but **not used** (Phase 3 open) |
| Steps read like a guide ("Regime: EX → Exporter TIN → … → Save") | One step per screen/milestone with a values table | No grouping by form section; no per-field steps |
| Edit steps after recording | Edited in the lesson editor's Practical activities tab, a separate page from the studio | Record and edit live on two pages |
| Simple checks | Saved-record checks need record type, status and exact field values chosen from dropdowns | Checks are derived automatically from a recording, but editing them by hand is technical |
| No workflow setup | Workflows, record roles, dependencies, binding are on their own page and block publishing when half-configured | Optional, but visible and confusing; adds publish blockers |
| Document pack (B/L, invoice, packing list) | Exists only for the older scenario practicals | Not linked to T&P lessons (Phase 2 open) |
| Visuals / errors | — | Phases 4 and 5 not started |
| Studio reliability items | Phase 1: 3 open items (probing record-dependent screens, unnamed-control guard, batch admission) | Open |

### Cross-cutting gaps

1. **Two hierarchies with editions.** Programme → edition → course → module →
   lesson exists twice. Editions (draft/published/new draft) add a step to
   every change.
2. **Two learner experiences.** Theory lessons (single column, sections,
   practice, assessments, roadmap) and T&P lessons (two-panel workspace) look
   and behave differently.
3. **Assessments only exist in the Theory builder.** T&P lessons have
   knowledge checks only; there are no module/final assessments there.
4. **The older scenario practicals** (state machine practicals in the Theory
   builder) overlap with T&P practical steps. Two ways to build a practical.
5. **Live content is all on the Theory side** (92 lessons, 10 enrolments). The
   T&P side holds only test drafts, so it can be reshaped freely; the Theory
   side needs a migration or freeze decision.

---

## 3. What can be reused as-is

- The T&P lesson model already has exactly the two shapes needed: one rich
  reading, plus either files (type 1) or steps (type 2).
- The two-panel learner workspace (resizable divider, phone pane switch,
  Check my work / Hint / Next).
- The rich-text editor with image upload.
- Recording, conversion and apply in the studio; the verification engine.
- Optional workflows: steps already run without one, so hiding workflows from
  instructors needs no engine change.

## 4. Decisions needed before planning

1. Existing Theory builder content (92 lessons, 10 learners): migrate into the
   new structure, or freeze the old builder for existing courses only?
2. Assessments: keep as they are, or bring them into the new builder?
3. Theory lesson right panel when there is no attachment: empty, or the
   simulator for free practice?
4. Reusing a record created in one lesson in a later lesson: needed? If not,
   workflows / record roles / dependencies can be dropped from authoring.
5. Practical steps: must "Check my work" pass before Next, or is following
   along enough?
6. Editions (draft → publish → new draft): keep, or publish lessons directly?
7. The older scenario practicals: retire in favour of studio-recorded lessons?
