"""Theory & Practical student routes.

The roadmap is the learning flow's entry point; the workspace serves one
lesson and its attempt endpoints. Every route resolves its own hybrid-track
enrolment via ``hybrid.services`` and never falls back across tracks.
"""
from django.urls import path

from . import views

urlpatterns = [
    path("", views.roadmap, name="hybrid-roadmap"),
    path("journeys/<uuid:journey_id>/", views.journey_student, name="hybrid-journey-student"),
    path("journeys/<uuid:journey_id>/advance/", views.journey_advance, name="hybrid-journey-advance"),
    path("journeys/<uuid:journey_id>/roles/<uuid:role_id>/eligible/", views.journey_role_eligible, name="hybrid-journey-role-eligible"),
    path("journeys/<uuid:journey_id>/roles/<uuid:role_id>/attribute/", views.journey_role_attribute, name="hybrid-journey-role-attribute"),
    path("lessons/<uuid:lesson_id>/theory/", views.lesson_theory, name="hybrid-lesson-theory"),
    path("lessons/<uuid:lesson_id>/", views.workspace, name="hybrid-workspace"),
    path("lessons/<uuid:lesson_id>/finish/", views.theory_submit, name="hybrid-theory-submit"),
    path("lessons/<uuid:lesson_id>/practise-again/", views.practise_again, name="hybrid-practise-again"),
    path("assessments/<uuid:assessment_id>/start/", views.assessment_start, name="hybrid-assessment-start"),
    path("assessment-runs/<uuid:run_id>/", views.assessment_run, name="hybrid-assessment-run"),
    path("assessment-runs/<uuid:run_id>/submit/", views.assessment_submit, name="hybrid-assessment-submit"),
    path("updates/<uuid:notice_id>/seen/", views.update_seen, name="hybrid-update-seen"),
    path("finals/<uuid:final_id>/", views.final_overview, name="hybrid-final"),
    path("finals/<uuid:final_id>/start/", views.final_start, name="hybrid-final-start"),
    path("final-runs/<uuid:run_id>/", views.final_run, name="hybrid-final-run"),
    path("final-runs/<uuid:run_id>/answers/", views.final_answers, name="hybrid-final-answers"),
    path("final-runs/<uuid:run_id>/submit/", views.final_submit, name="hybrid-final-submit"),
    path("attempts/<uuid:attempt_id>/open/<int:step_index>/", views.step_open, name="hybrid-step-open"),
    path("attempts/<uuid:attempt_id>/check/<int:step_index>/", views.step_check, name="hybrid-step-check"),
    path("attempts/<uuid:attempt_id>/advance/<int:step_index>/", views.step_advance, name="hybrid-step-advance"),
    path("attempts/<uuid:attempt_id>/acknowledge-theory/", views.acknowledge_theory, name="hybrid-acknowledge-theory"),
    path("attempts/<uuid:attempt_id>/stage-evidence/", views.stage_evidence, name="hybrid-stage-evidence"),
    path("attempts/<uuid:attempt_id>/hint/<int:step_index>/", views.step_hint, name="hybrid-step-hint"),
]
