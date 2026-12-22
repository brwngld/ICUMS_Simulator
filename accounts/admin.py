from django.contrib import admin, messages
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import Group

from audit.models import AuditEvent
from onboarding.models import Enrolment
from core.admin_pagination import ModelAdmin
from unfold.admin import TabularInline
from unfold.forms import AdminPasswordChangeForm, UserChangeForm, UserCreationForm
from . import removal
from .models import SimulatorCredential, User


class EnrolmentInline(TabularInline):
    model = Enrolment
    fk_name = "student"
    fields = ("programme_version", "status", "enrolled_at", "enrolled_by")
    readonly_fields = ("enrolled_at", "enrolled_by")
    extra = 1
    can_delete = False


@admin.register(User)
class SimulatorUserAdmin(UserAdmin, ModelAdmin):
    """Django's UserAdmin supplies the auth fieldsets; unfold's ModelAdmin and
    forms supply the admin theme (field styling and the add link)."""

    form = UserChangeForm
    add_form = UserCreationForm
    change_password_form = AdminPasswordChangeForm
    readonly_fields = ("student_id", "created_at", "updated_at")
    add_fieldsets = UserAdmin.add_fieldsets + (
        ("Personal info", {"fields": ("email", "first_name", "last_name")}),
    )
    fieldsets = UserAdmin.fieldsets + (
        ("Simulator record", {"fields": ("student_id", "created_at", "updated_at")}),
    )
    inlines = (EnrolmentInline,)
    actions = ("remove_students", "deactivate_accounts", "withdraw_from_courses", "delete_for_good")

    # --- Removing a student (Bernard, 2026-12-22; accounts/removal.py) ---------------

    def get_actions(self, request):
        # Django's "Delete selected" is replaced by Delete for good, with its two confirmations.
        actions = super().get_actions(request)
        actions.pop("delete_selected", None)
        return actions

    @admin.action(description="Remove student (withdraw from every course and deactivate)")
    def remove_students(self, request, queryset):
        for user in queryset:
            removal.remove_student(user, request.user)
        self.message_user(request, f"{queryset.count()} account(s) removed: withdrawn from every course and deactivated. Their history is kept.")

    @admin.action(description="Deactivate account (cannot sign in)")
    def deactivate_accounts(self, request, queryset):
        changed = sum(1 for user in queryset if removal.deactivate(user, request.user))
        self.message_user(request, f"{changed} account(s) deactivated.")

    @admin.action(description="Withdraw from every course")
    def withdraw_from_courses(self, request, queryset):
        count = sum(removal.withdraw(user, request.user) for user in queryset)
        self.message_user(request, f"{count} enrolment(s) withdrawn.")

    @admin.action(description="Delete for good…")
    def delete_for_good(self, request, queryset):
        if queryset.count() != 1:
            self.message_user(request, "Delete for good works on one account at a time.", messages.WARNING)
            return None
        return redirect("admin:accounts_user_delete_for_good", queryset.get().pk)

    def get_urls(self):
        return [path("<path:object_id>/delete-for-good/", self.admin_site.admin_view(self.delete_for_good_view), name="accounts_user_delete_for_good"),
                *super().get_urls()]

    def delete_view(self, request, object_id, extra_context=None):
        # The change page's Delete button leads to the same two confirmations.
        return redirect("admin:accounts_user_delete_for_good", object_id)

    def delete_for_good_view(self, request, object_id):
        """Two confirmations: type the phrase, then the account's username."""
        if not self.has_delete_permission(request):
            raise PermissionError("You may not delete accounts.")
        user = get_object_or_404(User, pk=object_id)
        change_url = reverse("admin:accounts_user_change", args=(user.pk,))
        step, error = "phrase", ""
        if request.method == "POST":
            phrase = request.POST.get("phrase", "")
            if phrase != removal.DELETE_PHRASE:
                error = f'Type "{removal.DELETE_PHRASE}" exactly as shown.'
            elif "username" not in request.POST:
                step = "username"
            elif request.POST.get("username", "") != user.get_username():
                step, error = "username", "The username does not match. Nothing was deleted."
            else:
                if user == request.user:
                    step, error = "username", "You cannot delete the account you are signed in with."
                else:
                    try:
                        removal.delete_for_good(user, request.user)
                    except removal.DeleteRefused as refused:
                        self.message_user(request, str(refused), messages.ERROR)
                        return redirect(change_url)
                    self.message_user(request, f"{user.get_username()} and all of their records were deleted for good.")
                    return redirect("admin:accounts_user_changelist")
        return TemplateResponse(request, "admin/accounts/user/delete_for_good.html", {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": "Delete for good",
            "account": user,
            "change_url": change_url,
            "phrase": removal.DELETE_PHRASE,
            "step": step,
            "error": error,
            "blockers": removal.blockers(user),
            "losses": removal.what_goes(user),
        })

    def save_formset(self, request, form, formset, change):
        if formset.model is not Enrolment:
            return super().save_formset(request, form, formset, change)
        instances = formset.save(commit=False)
        student_group = Group.objects.get(name="Student")
        for enrolment in instances:
            created = enrolment._state.adding
            previous_status = None
            if not created:
                previous_status = Enrolment.objects.only("status").get(pk=enrolment.pk).status
            if created:
                enrolment.enrolled_by = request.user
            enrolment.save()
            enrolment.student.groups.add(student_group)
            action_code = "enrolment.created" if created else "enrolment.status_changed"
            if created or previous_status != enrolment.status:
                AuditEvent.objects.create(
                    actor=request.user,
                    action_code=action_code,
                    target_type="enrolment",
                    target_id=str(enrolment.pk),
                    summary=f"{enrolment.student} enrolled in {enrolment.programme_version}." if created else f"Enrolment status changed from {previous_status} to {enrolment.status}.",
                )
        formset.save_m2m()


@admin.register(SimulatorCredential)
class SimulatorCredentialAdmin(ModelAdmin):
    """Credential status only: the password itself is shown once, on the instructor dashboard."""

    list_display = ("user", "student_id", "password_state_display", "issued_at", "expires_at", "is_current", "reset_requested_at")
    search_fields = ("user__username", "user__student_id", "user__first_name", "user__last_name")
    readonly_fields = ("password_hash", "revealed_at", "issued_at", "expires_at", "reset_requested_at")

    def get_readonly_fields(self, request, obj=None):
        # The user must be selectable when creating a credential; afterwards it is fixed.
        if obj is None:
            return ("password_hash", "revealed_at", "issued_at", "expires_at", "reset_requested_at")
        return ("user", "password_hash", "revealed_at", "issued_at", "expires_at", "reset_requested_at")

    @admin.display(description="Student ID")
    def student_id(self, obj):
        return obj.user.student_id

    @admin.display(description="Password")
    def password_state_display(self, obj):
        if obj.password_state == "not_issued":
            return "Not issued"
        if obj.password_state == "revealed":
            return f"Hidden — shown once {obj.revealed_at:%Y-%m-%d %H:%M}" if obj.revealed_at else "Hidden"
        return "Awaiting one-time display"

    def has_add_permission(self, request):
        return False
