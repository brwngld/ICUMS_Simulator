# Plan: a simpler Theory builder (agreed 2026-12-10)

Bernard chose all five simplifications. Today one theory course can take
about twelve pages to build; after this it takes five: the course list, the
course page, the lesson editor, the assessment editor, and publishing (a
dialog on the course page).

## Where things stand

| Page | Today | After |
|---|---|---|
| Your theory courses (list) | redesigned | stays |
| Course page (outline) | redesigned | stays; gains the edit panel and the publish dialog |
| Course details (`course_edit`) | old page | **panel** on the course page |
| Level course details (`programme_course_edit`) | old page | **panel** on the course page |
| Module edit (`module_edit`) | old page | **panel** on the course page |
| New lesson (`lesson_create`) | old page | **gone** — Add lesson opens the lesson editor |
| Lesson editor | redesigned | stays |
| Assessment edit + question form | old pages | redesigned next (own prototype) |
| Final exam create | old page | folds into the assessment editor |
| Review (`course_review`) | old page | **gone** — publish dialog on the course page |
| Practical builder pages (5) | old pages | **retired** |

## The steps, in order

Each step is its own commit. Steps 3 and 4 change what pages look like, so
each gets a prototype for approval first (as an update to
`design/prototype/theory-course.html`).

1. **Retire the old practical builder.** Remove `practical_builder_index`,
   `practical_builder`, `practical_create`, `practical_edit` and
   `practical_preview`, their templates and the practical rows on the course
   outline. Practicals are built in the Theory & Practical builder and the
   demonstration studio. The dev database has **0** theory practicals and 0
   attempts on them, so nothing is lost there. Learner pages that would show
   a theory practical stay for now; they show nothing when there are none.
2. **Skip the "New lesson" page.** "+ Add lesson" creates an untitled lesson
   in that module and opens the lesson editor with the title field ready.
   The lesson editor's checklist already asks for anything missing.
3. **Edit small things in a panel.** Course details, a level course's details
   and a module's details open in a side panel on the course page (wide on
   desktop, full screen on a phone), saved without leaving the page. The
   module panel holds its summary and prerequisites; its lessons are already
   ordered on the outline, and its assessment opens the assessment editor.
   *Prototype first.*
4. **Publish from the course page.** "Publish" opens a dialog listing what is
   ready and what still blocks publishing, with the same rule as the Review
   page today (ready modules can go live while others are still being
   written). The separate Review page goes. *Prototype first.*
5. **Clearer names.** The top level is a "course" that contains "courses".
   The inner one gets its own name everywhere an instructor sees it
   (outline, panel, add buttons, counts, checklist). *Copy change: needs the
   word agreed first.*

After these: the assessment editor redesign (module assessments and the
final exam, with their questions) as its own prototype.

## Decisions (2026-12-10)

- **The inner "course" is called a Unit** everywhere an instructor sees it
  (step 5). "Level" was taken (Beginner, Intermediate, Advanced) and "part"
  is used for the "parts ready" count.
- **Small edits open in a side panel** (step 3), so the outline stays
  visible; full screen on a phone.
