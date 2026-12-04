"""Instructor builder routes for the Theory & Practical curriculum.

Included by instructor_portal.urls under ``/instructor/hybrid/``. Every
route is instructor-gated and draft-scoped; the preview is read-only.
"""
from django.urls import path

from . import demonstration_views, instructor_views, reference_views
from . import library_views
from . import prototype_views

urlpatterns = [
    path("", instructor_views.builder_index, name="hybrid-builder"),
    # Milestone 1 of the UI-first full-programme prototype. Mock data only
    # (hybrid/prototype_data.py): no reads, no writes, no models.
    path("prototype/milestone1/", prototype_views.landing, name="hybrid-prototype-milestone1"),
    path("prototype/milestone1/programme/", prototype_views.programme, name="hybrid-prototype-milestone1-programme"),
    path("prototype/milestone1/course/", prototype_views.course, name="hybrid-prototype-milestone1-course"),
    path("prototype/milestone1/module/", prototype_views.module, name="hybrid-prototype-milestone1-module"),
    # Milestone 2: mock lesson authoring (both provisional lesson kinds) and
    # the instructor preview. Same rule: browser-side state only.
    path("prototype/milestone2/lesson/", prototype_views.lesson_editor, name="hybrid-prototype-milestone2-lesson"),
    path("prototype/milestone2/lesson/preview/", prototype_views.lesson_preview, name="hybrid-prototype-milestone2-preview"),
    # Milestone 3: the mock Demonstration Studio and the mock student
    # experience preview. Same rule: browser-side state only, no recording
    # endpoints, DEMONSTRATION_RECORDING_ENABLED untouched.
    path("prototype/milestone3/studio/", prototype_views.demonstration_studio, name="hybrid-prototype-milestone3-studio"),
    path("prototype/milestone3/student/", prototype_views.student_experience, name="hybrid-prototype-milestone3-student"),
    path("programmes/<uuid:programme_id>/", instructor_views.programme_detail, name="hybrid-programme-detail"),
    path("courses/<uuid:course_id>/edit/", instructor_views.course_edit, name="hybrid-course-edit"),
    path("courses/<uuid:course_id>/journeys/", instructor_views.course_journeys, name="hybrid-course-journeys"),
    path("journeys/<uuid:journey_id>/", instructor_views.journey_detail, name="hybrid-journey-detail"),
    path("modules/<uuid:module_id>/edit/", instructor_views.module_edit, name="hybrid-module-edit"),
    path("lessons/<uuid:lesson_id>/edit/", instructor_views.lesson_edit, name="hybrid-lesson-edit"),
    path("lessons/<uuid:lesson_id>/demonstration-studio/", instructor_views.lesson_demonstration_studio, name="hybrid-lesson-demonstration-studio"),
    path("courses/<uuid:course_id>/publish/", instructor_views.course_publish, name="hybrid-course-publish"),
    path("courses/<uuid:course_id>/results/", instructor_views.course_results, name="hybrid-course-results"),
    path("finals/<uuid:final_id>/review/<uuid:enrolment_id>/", instructor_views.final_review, name="hybrid-final-review"),
    path("finals/<uuid:final_id>/edit/", instructor_views.final_edit, name="hybrid-final-edit"),
    path("finals/<uuid:final_id>/studio/", instructor_views.final_studio, name="hybrid-final-studio"),
    path("lessons/<uuid:lesson_id>/preview/", instructor_views.lesson_preview, name="hybrid-lesson-preview"),
    # Demonstration recording lifecycle. Server-side authorization only; every
    # route is refused while DEMONSTRATION_RECORDING_ENABLED is off, and none of
    # them touches a simulator record.
    path("demonstration/start/<uuid:lesson_id>/", demonstration_views.demonstration_start, name="hybrid-demonstration-start"),
    path("demonstration/pause/", demonstration_views.demonstration_pause, name="hybrid-demonstration-pause"),
    path("demonstration/resume/", demonstration_views.demonstration_resume, name="hybrid-demonstration-resume"),
    path("demonstration/stop/", demonstration_views.demonstration_stop, name="hybrid-demonstration-stop"),
    path("demonstration/discard/", demonstration_views.demonstration_discard, name="hybrid-demonstration-discard"),
    path("demonstration/session/", demonstration_views.demonstration_session, name="hybrid-demonstration-session"),
    # Stage A: universal interaction capture. The recorder's batch endpoint —
    # the same gating as every lifecycle route, one ordered batch per flush.
    path("demonstration/interactions/", demonstration_views.demonstration_interactions, name="hybrid-demonstration-interactions"),
    # Stage 2B: converting a stopped recording into draft lesson steps.
    # Instructor-only, draft-lesson-scoped, refused while the flag is off.
    path("demonstration/proposals/<uuid:lesson_id>/<uuid:session_id>/", demonstration_views.demonstration_proposals, name="hybrid-demonstration-proposals"),
    path("demonstration/captured/<uuid:lesson_id>/<uuid:session_id>/", demonstration_views.demonstration_captured, name="hybrid-demonstration-captured"),
    path("demonstration/convert/<uuid:lesson_id>/<uuid:session_id>/", demonstration_views.demonstration_convert, name="hybrid-demonstration-convert"),
    # Stage 2F: reference UCR selection for the Studio.
    path("demonstration/reference/<uuid:lesson_id>/", demonstration_views.demonstration_reference, name="hybrid-demonstration-reference"),
    path("demonstration/reference/<uuid:lesson_id>/select/", demonstration_views.demonstration_reference_select, name="hybrid-demonstration-reference-select"),
    path("demonstration/reference/<uuid:lesson_id>/clear/", demonstration_views.demonstration_reference_clear, name="hybrid-demonstration-reference-clear"),
    # Stage R4-B: the instructor reference library. Instructor-only, JSON,
    # refused while DEMONSTRATION_RECORDING_ENABLED is off.
    path("reference-library/", reference_views.reference_library, name="hybrid-reference-library"),
    path("reference-library/<int:record_id>/", reference_views.reference_detail, name="hybrid-reference-detail"),
    path("reference-library/<int:record_id>/promote/", reference_views.reference_promote, name="hybrid-reference-promote"),
    path("reference-library/<int:record_id>/approve/", reference_views.reference_approve, name="hybrid-reference-approve"),
    path("reference-library/<int:record_id>/retire/", reference_views.reference_retire, name="hybrid-reference-retire"),
    path("reference-library-page/", library_views.reference_library_page, name="hybrid-reference-library-page"),
]
