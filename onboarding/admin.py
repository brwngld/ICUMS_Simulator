from django.contrib import admin
from django.contrib.admin.options import IncorrectLookupParameters
from django.contrib.admin.views.main import ORDER_VAR
from django.contrib.auth.models import Group
from django.core.paginator import InvalidPage
from django.db.models import F, Value
from django.db.models.functions import Coalesce, Concat, Lower, NullIf, Trim

from audit.models import AuditEvent
from .models import DisclaimerAcceptance, DisclaimerVersion, Enrolment, Programme, ProgrammeVersion
from core.admin_pagination import ModelAdmin, PageSizeChangeList


@admin.register(Programme)
class ProgrammeAdmin(ModelAdmin):
    list_display = ("name", "code", "is_active")
    prepopulated_fields = {"code": ("name",)}


@admin.register(ProgrammeVersion)
class ProgrammeVersionAdmin(ModelAdmin):
    list_display = ("programme", "version", "status", "published_at")
    list_filter = ("status",)


# The name User.__str__ shows, so the list sorts by what is read.
STUDENT_NAME = Lower(Coalesce(
    NullIf(Trim(Concat("student__first_name", Value(" "), "student__last_name")), Value("")),
    F("student__username"),
))


class StudentChangeList(PageSizeChangeList):
    """One row per student with their courses together (approved mock-up,
    2026-12-30). A page holds whole students, so nobody's courses are split
    over two pages. Drawn by admin/onboarding/enrolment/change_list_results.html."""

    def get_results(self, request):
        if self._page_size is not None:
            self.list_per_page = self._page_size
        # Students in the order the list's sorting first meets them.
        students = list(dict.fromkeys(self.queryset.values_list("student_id", flat=True)))
        self.paginator = self.model_admin.get_paginator(request, students, self.list_per_page)
        self.can_show_all = len(students) <= self.list_max_show_all
        self.multi_page = len(students) > self.list_per_page
        if self.multi_page and not (self.show_all and self.can_show_all):
            try:
                students = list(self.paginator.page(self.page_num).object_list)
            except InvalidPage:
                raise IncorrectLookupParameters
        groups = {student: [] for student in students}
        for enrolment in self.queryset.filter(student_id__in=students):
            groups[enrolment.student_id].append(enrolment)
        self.result_list = []
        for enrolments in groups.values():
            if ORDER_VAR not in self.params:
                enrolments.sort(key=lambda enrolment: enrolment.enrolled_at)
            for enrolment in enrolments:
                enrolment.first_of_student = enrolment is enrolments[0]
                enrolment.last_of_student = enrolment is enrolments[-1]
                enrolment.student_courses = len(enrolments)
            self.result_list += enrolments
        self.result_count = self.queryset.count()
        self.show_full_result_count = self.model_admin.show_full_result_count
        self.full_result_count = self.root_queryset.count() if self.show_full_result_count else None
        self.show_admin_actions = not self.show_full_result_count or bool(self.full_result_count)


@admin.register(Enrolment)
class EnrolmentAdmin(ModelAdmin):
    list_display = ("student_name", "programme_version", "status", "enrolled_at", "enrolled_by")
    list_display_links = ("programme_version",)
    list_select_related = ("student", "programme_version__programme", "enrolled_by")
    list_filter = ("status", "programme_version")
    autocomplete_fields = ("student",)
    readonly_fields = ("enrolled_at", "enrolled_by")

    def get_changelist(self, request, **kwargs):
        return StudentChangeList

    def get_ordering(self, request):
        return (STUDENT_NAME.asc(),)

    @admin.display(description="Student", ordering=STUDENT_NAME)
    def student_name(self, enrolment):
        return str(enrolment.student)

    def save_model(self, request, obj, form, change):
        previous_status = Enrolment.objects.only("status").get(pk=obj.pk).status if change else None
        if not change:
            obj.enrolled_by = request.user
        super().save_model(request, obj, form, change)
        obj.student.groups.add(Group.objects.get(name="Student"))
        if not change or previous_status != obj.status:
            AuditEvent.objects.create(
                actor=request.user,
                action_code="enrolment.created" if not change else "enrolment.status_changed",
                target_type="enrolment",
                target_id=str(obj.pk),
                summary=f"{obj.student} enrolled in {obj.programme_version}." if not change else f"Enrolment status changed from {previous_status} to {obj.status}.",
            )

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(DisclaimerVersion)
class DisclaimerVersionAdmin(ModelAdmin):
    list_display = ("version", "title", "is_current", "published_at")
    list_filter = ("is_current",)


@admin.register(DisclaimerAcceptance)
class DisclaimerAcceptanceAdmin(ModelAdmin):
    list_display = ("user", "disclaimer", "accepted_at")
    readonly_fields = ("user", "disclaimer", "accepted_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
