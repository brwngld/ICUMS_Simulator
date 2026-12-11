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

## Build plan for the level ladder (approved 2026-12-11) — SUPERSEDED

> Superseded the same day by "The course builder, Udemy/Coursera style" below.
> Only step 1 was committed (20a9573); the uncommitted ladder work is reworked
> as described there.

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

## The course builder, Udemy/Coursera style (agreed 2026-12-11)

Bernard's intent, after the ladder build: like Udemy or Coursera, **a course
has its own level**, chosen when it is made. Nothing is compulsory to fill.
Everything below was agreed in conversation on 2026-12-11.

### The shape

1. **New course:** name, summary and **level** (Beginner, Intermediate or
   Advanced). The level is the top of the course: a Beginner course has only
   Beginner; an Intermediate course has Beginner and Intermediate; an
   Advanced course has all three.
2. **In-between levels bridge.** All five levels stay in the system. A course
   setting **"Use in-between levels"** (off by default) adds "Beginner to
   Intermediate" and "Intermediate to Advanced". Courses already using them
   (Customs Training) have it on automatically. Nothing is deleted.
3. **Module:** name, summary ("what's expected") and **its level**, chosen
   from the course's levels. The course page groups modules by level (the
   ladder look, trimmed to the course's levels); an unused level is not shown
   to learners and blocks nothing.
4. **Lesson:** title, what's expected, content in the one-page editor
   (unchanged).
5. **Lesson quiz** at the end of the lesson: as many questions as the
   instructor wants, **untimed, does not count**, 70% shown as "well done".
   **Feedback only**: shows what was missed and why, never blocks the next
   lesson. Each question can be ticked **"also use in the module test"**
   (today's tick, unchanged).
6. **Module test:** a question bank; **every question is tagged with its
   lesson** (ticked lesson-quiz questions arrive tagged). Each sitting draws
   **up to 12 questions** (fewer if the bank is smaller), spread across the
   lessons by taking turns (5 lessons, 12 questions → 3, 3, 2, 2, 2; more
   lessons than questions → one each from randomly chosen lessons; a lesson
   that runs out is filled by the others). **Timed: 30 minutes by default**,
   changeable per test. **70% pass.** **3 attempts; after 3 failures the
   learner waits 24 hours, then gets 3 more.**
7. **Final exam:** a question bank; **every question is tagged with its
   module**. Each sitting draws **20 questions**, spread across modules the
   same way. **Timed: 60 minutes by default** (agreed; Bernard first suggested 2 hours;
   changeable per exam). **70% pass.** **3 attempts**, then
   the learner presses **"Request a resit"**: the instructor who enrolled them
   is notified and can allow another attempt (reuse the Theory & Practical
   grant idea, `hybrid.FinalGrant`).
8. **Timers:** when time runs out, the answers given so far are submitted.
   The time limit is enforced on the server (the deadline is stored when the
   sitting starts), not only in the browser.
9. **Each retake draws a fresh set.** The builder warns when a bank is too
   small to vary (for example fewer than 1½× the draw size).
10. **Publishing:** one **Publish** for the whole course. A published course
    can be opened as a new draft, edited, and the changes published;
    **learners move onto the new version keeping their progress**, exactly
    like Theory & Practical (`hybrid/updates.py`).

### What exists today (checked 2026-12-11)

- `Programme.difficulty` and `Module.difficulty` fields exist; levels are
  `Programme.Difficulty` (five values plus "Beginner to Advanced").
- Hidden `learning.Course` rows group modules by level for the learner
  roadmap; keep one row per level used.
- Lesson practice questions (`LessonCheck`) exist, placed after a section;
  no pass mark, no quiz screen at the end.
- `Assessment` has `pass_percentage`, `maximum_attempts`,
  `randomize_questions`; no time limit, no question tags, no draw size.
- `TheoryAttemptItem` already stores the questions of each sitting, so a
  per-learner draw fits; `TheoryAttempt.started_at` exists.
- Theory courses do not move learners to a new version today; Theory &
  Practical does (`hybrid/updates.py`, models differ, so theory needs its
  own mapping).

### Build order (each step tested and committed on its own)

1. **Rework the uncommitted ladder work.** Drop level-by-level publishing and
   the live-level locks; course page shows only the course's levels; bring
   back one Publish. Keep: modules made with their assessment, final exam made
   with the course, empty levels not blocking.
2. **Course level and module level.** Level on the new-course form and the
   course settings; "Use in-between levels" setting; module form gets a Level
   choice (from the course's levels); the hidden Course row per level is made
   when first needed. Change 20a9573's "five rows per course" to this.
3. **Lesson quiz.** Move practice questions to a quiz at the end of the
   lesson (learner screen with feedback, 70% "well done", no blocking);
   unlimited questions.
4. **Question banks with tags.** Module test items carry their lesson; final
   exam items carry their module (editor shows the choice; ticked lesson
   questions arrive tagged). Bank-size warning.
5. **The draw.** Per-sitting random draw (12 module / 20 final), spread by
   taking turns across lessons or modules; fresh draw per retake.
6. **Timers.** Time limit per test (30 / 60 min defaults); deadline stored on
   start; countdown on the learner screen; auto-submit on expiry; server
   rejects late answers.
7. **Attempts.** Module: 3, then a 24-hour wait, then 3 more. Final: 3, then
   "Request a resit" → notification to the enrolling instructor → instructor
   allows one more.
8. **Publish changes to learners.** New draft from a published course;
   publishing moves enrolled learners onto it, keeping progress (theory
   mapping modelled on `hybrid/updates.py`).
9. **Clean-up.** Retire the old Review page, course add/move/remove actions,
   and other leftovers; full test suite; screenshots.

Prototype first for the screens that are new: the course form with level,
module form with level, lesson quiz (learner), timed test with countdown
(learner), resit request (learner + instructor). Existing approved screens
are reused as they are.
