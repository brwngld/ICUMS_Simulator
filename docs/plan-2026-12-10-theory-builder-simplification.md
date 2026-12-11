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

- ~~**The inner "course" is called a Unit** (step 5).~~ Dropped: levels
  replace the inner courses (see "Revised direction" below).
- **Small edits open in a side panel** (step 3), so the outline stays
  visible; full screen on a phone.

## Revised direction: the level ladder (2026-12-10, later)

Steps 1 and 2 are done (commits 36db25b and b8919b1). Bernard then asked for
something simple "from beginners to advanced". A study of the dev data showed
every theory course has exactly **one inner course per level**, all
required; no module uses its own level, a prerequisite or a cover; none sits
outside a level. The inner "course" only repeats the level.

**The shape:** Course → **Levels** (the five: Beginner, Beginner to
Intermediate, Intermediate, Intermediate to Advanced, Advanced) → Modules →
Lessons, then a final exam. **Five levels** — Bernard's choice; an empty level
is not shown to learners.

What the proposal changes (prototype first, nothing built yet):

1. **New course asks for a name only.** The course page shows the five levels
   ready-made, each with "+ Add a module". No "Add a course" step, no level
   picker. A level may have an optional short title.
2. **A module is a title and a one-line description.** Its level is where it
   sits; its order is the learning order. Module level, "required before" and
   cover are dropped from the builder.
3. **Lessons unchanged** (the one-page editor).
4. **Module assessments exist automatically** (70% pass mark, 3 attempts);
   the instructor only adds questions. The lesson practice "also use in the
   module assessment" tick fills them.
5. **The final exam is the fixed last rung**; the instructor adds questions.
6. **Publish level by level** ("Beginner is ready — publish it"); replaces
   the Review page and step 4's dialog.
7. **Learner-facing course details** (description, audience, skills, weeks,
   cover) move to an optional "Course page for learners" panel.

Under the hood one hidden Course row per level stays, so level unlocking,
progress and certificates keep working and existing courses carry over.

This supersedes steps 3–5 above: the side panel (step 3) survives for module
and level titles; the "Unit" rename (step 5) is dropped, since levels replace
the inner courses.

## Build plan for the level ladder (approved 2026-12-11)

Prototype `design/prototype/theory-ladder.html` approved 2026-12-11. Bernard
confirmed the shape Course → Level → Module → Lesson (levels are fixed, not
built) and chose **publishing option A: live levels lock, later levels stay
editable.**

How publishing works today, and what changes:

- Today one Publish freezes the whole version (`status` → published); every
  builder view gates on `status == "draft"` (about 30 checks), and a change
  means "Start a new draft", a full copy that learners do not move onto.
- Learners only ever see rows with `is_published=True` (modules, lessons,
  assessments, courses); enrolment is made in the admin against any version,
  and nothing on the learner side filters on the version status. So a version
  can be partly live: a level is live when its hidden Course row and its
  modules, lessons and assessments are published.
- New rule: the version stays editable while any level is unpublished. A
  builder view refuses a change only when the thing being changed sits in a
  live level (its Course row `is_published`). The version becomes
  `published` (fully frozen) when all five levels and the final exam are live;
  fixing a live level still goes through "Start a new draft", as today.
- Levels publish in order: a level can go live only when the level before it
  is live and it has at least one module, every lesson finished and every
  module assessment has questions.

Steps:

1. **Five levels per course, made automatically.** Creating a theory course
   makes one hidden Course row per level (code = the level key). Existing
   versions get any missing level rows on first open of the course page;
   modules already sit in a level's row.
2. **Course page as the ladder** (template + view), replacing the
   course/module tree; "+ Add a module" per level; next-step banner.
3. **Panels:** add/edit module (title, description, level), level title,
   course page for learners. Retire the old course/module edit pages.
4. **Built-in assessments:** adding a module creates its assessment (70%, 3
   attempts); the final exam row is created with the course.
5. **Publish level by level:** the level-aware edit gate, the publish dialog,
   retire the Review page.
6. Retire leftovers, update tests, full suite, screenshots.
