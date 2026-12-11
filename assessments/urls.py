from django.urls import path

from . import views

urlpatterns = [
    path("<uuid:assessment_id>/", views.assessment_take, name="assessment-take"),
    path("attempts/<uuid:attempt_id>/", views.assessment_result, name="assessment-result"),
    path("<uuid:assessment_id>/resit/", views.resit_request, name="assessment-resit-request"),
]
