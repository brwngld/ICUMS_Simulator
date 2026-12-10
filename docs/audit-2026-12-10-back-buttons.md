# Audit: a way back on every page (2026-12-10)

Scope: every page built on `core/base_student.html` (learner and instructor
pages), 61 templates. Left out, as asked: the simulator pages
(`templates/scenarios/`, `core/base_simulator.html`) and Advanced Admin
(`/admin/`).

## What "a way back" looks like today

The pages redesigned since 2026-12-03 already share one pattern: a small
link at the very top, above the eyebrow, naming the page it returns to —
for example **← Your theory courses** or **← Customs Training**. Older pages
use other patterns, and 25 pages have none.

## A. Already have the top "← Parent" link (19)

hybrid: course_detail, course_publish, course_results, demonstration_studio,
final_editor, final_overview, final_review, lesson_editor, module_detail,
programme_detail, theory_workspace, workspace, assessment_run, final_run ·
instructor_portal: course_builder_detail, lesson_edit, course_view_published ·
learning: module_overview · assessments: take

## B. Have a back button, but in the old style (12)

A "Back to …" button among the header's action buttons, not the top link.

| Page | Today |
|---|---|
| accounts/credential | Back to settings |
| hybrid/journey_detail | Back to course |
| hybrid/journey_organizer | Back to course |
| instructor_portal/assessment_edit | Back to course |
| instructor_portal/course_edit | Back to course |
| instructor_portal/course_review | Back to editing |
| instructor_portal/lesson_create | Back to module lessons |
| instructor_portal/module_edit | Back to course |
| instructor_portal/practical_builder | Back to practicals |
| instructor_portal/programme_course_edit | Back to course |
| instructor_portal/student_profile | Back to students |
| registration/password_change_done | Back to dashboard |

## C. Back link only at the bottom of the page (1)

instructor_portal/credential_reveal — "← Back to student progress" is the last line.

## D. Only an instructor-preview banner, no learner way back (4)

assessments/assessment_preview, learning/lesson, learning/roadmap,
hybrid/builder_programme. Their "Back to … →" links show only when an
instructor previews; learners get nothing.

## E. No way back at all (25)

**Top-level pages** (reached from the sidebar): core/dashboard_unfold (Home),
core/my_programmes, accounts/notifications, accounts/settings,
hybrid/roadmap, hybrid/builder_index, hybrid/reference_library,
instructor_portal/dashboard, instructor_portal/course_builder,
instructor_portal/student_list.

**Pages one or more steps down**: assessments/result, core/orientation,
evaluations/detail, hybrid/journey_student, hybrid/theory,
instructor_portal/assessment_create, instructor_portal/assessment_question_form,
instructor_portal/lesson_practice_question_form,
instructor_portal/practical_builder_index, instructor_portal/practical_edit,
instructor_portal/student_detail, registration/password_change_form,
reports/certificate, reports/completion.

**Gate page**: onboarding/disclaimer (must be accepted before going on).

## Instructor sidebar

Compared with the learner sidebar:

- No icons. Learner links have an icon each; instructor links are text only,
  so the list sits further left than the brand and looks unbalanced
  (the "off" look in the 2026-12-10 screenshot).
- No way back to the learner side. The simulator's sidebar ends with
  "← Back to learning"; the instructor sidebar has nothing like it, so the
  only way to Home is the address bar or the brand → instructor dashboard.
- The brand reads "ICUMS Simulator / Instructor" on two lines; in the phone
  drawer it sits tight against the top edge beside the close button.
