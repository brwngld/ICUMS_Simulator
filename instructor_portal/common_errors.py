"""The Common errors page: what the guided practical tells students when the simulator shows an error."""

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_GET, require_http_methods

from core.admin_dashboard import render_student_page
from hybrid.models import CommonError

from .views import _require_instructor

#: Shorter words would match messages that have nothing to do with the error.
SHORTEST_PHRASE = 8


class CommonErrorForm(forms.ModelForm):
    class Meta:
        model = CommonError
        fields = ("title", "phrases", "why", "what_to_do", "is_active")
        widgets = {
            "title": forms.TextInput(attrs={"class": "input"}),
            **{name: forms.Textarea(attrs={"class": "input", "rows": 3}) for name in ("phrases", "why", "what_to_do")},
        }

    def clean_phrases(self):
        lines = [" ".join(line.split()) for line in self.cleaned_data["phrases"].splitlines() if line.strip()]
        if any(len(line) < SHORTEST_PHRASE for line in lines):
            raise forms.ValidationError(f"Use at least {SHORTEST_PHRASE} characters on each line, so it doesn't match other messages.")
        return "\n".join(lines)


@login_required
@require_GET
def common_errors(request):
    """One list serves every instructor and student."""
    _require_instructor(request.user)
    return render_student_page(request, "instructor_portal/common_errors.html", {"errors": CommonError.objects.all()})


@login_required
@require_http_methods(["GET", "POST"])
def common_error_edit(request, error_id=None):
    _require_instructor(request.user)
    entry = get_object_or_404(CommonError, pk=error_id) if error_id else None
    form = CommonErrorForm(request.POST or None, instance=entry)
    if request.method == "POST" and form.is_valid():
        saved = form.save(commit=False)
        saved.changed_by = request.user
        saved.save()
        messages.success(request, f"{saved.title} was saved.")
        return redirect("common-errors")
    return render_student_page(request, "instructor_portal/common_error_edit.html", {"form": form, "entry": entry})
