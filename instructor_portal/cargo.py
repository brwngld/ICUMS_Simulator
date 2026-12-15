"""BL & Manifests: the training manifests and BLs students find in Cargo Tracking (scenarios/cargo_tracking.py)."""

from datetime import datetime

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from core.admin_dashboard import render_student_page
from scenarios.cargo_tracking import STAGES, CargoError, add_bl, manifest_number, record_stage, save_with_number, tracking, undo_stage
from scenarios.models import CargoBl, CargoManifest

from .views import _require_instructor

GENERATED = "Leave blank and the system gives one."


class _Form(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            widget = field.widget
            widget.attrs["class"] = "select" if isinstance(widget, forms.Select) else "textarea" if isinstance(widget, forms.Textarea) else "input"

    def clean(self):
        data = super().clean()
        for name, value in data.items():
            if isinstance(value, str):
                data[name] = value.strip()
        return data


class ManifestForm(_Form):
    class Meta:
        model = CargoManifest
        fields = ("number", "carrier_code", "vessel_name", "voyage_no", "vessel_nationality", "rotation_no", "port_of_loading",
                  "port_of_discharge", "customs_office", "estimated_arrival", "carrier", "shipping_agent")
        widgets = {"estimated_arrival": forms.DateInput(attrs={"type": "date"})}
        labels = {"number": "Manifest No.", "voyage_no": "Voyage No.", "rotation_no": "Rotation No."}
        help_texts = {"number": GENERATED, "carrier_code": "Three letters, used in generated numbers."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["number"].required = False
        if self.instance.pk:
            self.fields["number"].disabled = True

    def clean_carrier_code(self):
        code = self.cleaned_data["carrier_code"].strip().upper()
        if len(code) != 3 or not code.isalpha():
            raise forms.ValidationError("Enter three letters.")
        return code

    def clean_number(self):
        return self.cleaned_data["number"].strip().upper()


class BlForm(_Form):
    class Meta:
        model = CargoBl
        fields = ("number", "bl_type", "cargo_type", "packages", "package_unit", "packing_type", "gross_weight", "net_weight",
                  "description", "terminal_code", "terminal_name", "delivery_code", "delivery_name", "forwarder")
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}
        labels = {"number": "BL No.", "bl_type": "BL Type", "gross_weight": "Gross weight (KG)", "net_weight": "Net weight (KG)"}
        help_texts = {"number": GENERATED}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["number"].required = False
        if self.instance.pk:
            self.fields["number"].disabled = True

    def clean_number(self):
        return self.cleaned_data["number"].strip().upper()

    def clean(self):
        data = super().clean()
        if data.get("net_weight") is not None and data.get("gross_weight") is not None and data["net_weight"] > data["gross_weight"]:
            self.add_error("net_weight", "The net weight cannot be more than the gross weight.")
        return data


def _manifests(user):
    rows = CargoManifest.objects.select_related("created_by")
    if user.is_superuser or user.groups.filter(name="Administrator").exists():
        return rows
    return rows.filter(created_by=user)


def _saved(request, form, instance, make_number, label):
    """Save a form whose number may be generated; a clash is shown on the number field."""
    try:
        save_with_number(instance, "number", make_number) if make_number else add_bl(instance)
    except CargoError as error:
        form.add_error("number", str(error))
        return False
    messages.success(request, f"{label} {instance.number} was saved.")
    return True


@login_required
@require_http_methods(["GET", "POST"])
def cargo_manifests(request):
    _require_instructor(request.user)
    form = ManifestForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        manifest = form.save(commit=False)
        manifest.created_by = request.user
        if _saved(request, form, manifest, lambda: manifest_number(manifest), "Manifest"):
            return redirect("instructor-cargo-manifest", manifest.pk)
    return render_student_page(request, "instructor_portal/cargo_manifests.html", {
        "manifests": _manifests(request.user).prefetch_related("bls"), "form": form,
    })


@login_required
@require_http_methods(["GET", "POST"])
def cargo_manifest(request, manifest_id):
    """One manifest: its details, its BLs and a new BL."""
    _require_instructor(request.user)
    manifest = get_object_or_404(_manifests(request.user), pk=manifest_id)
    editing = request.POST.get("form") == "manifest"
    form = ManifestForm(request.POST if editing else None, instance=manifest)
    bl_form = BlForm(request.POST if request.method == "POST" and not editing else None)
    if editing and form.is_valid():
        form.save()
        messages.success(request, f"Manifest {manifest.number} was saved.")
        return redirect("instructor-cargo-manifest", manifest.pk)
    if request.method == "POST" and not editing and bl_form.is_valid():
        bl = bl_form.save(commit=False)
        bl.manifest = manifest
        if _saved(request, bl_form, bl, None, "BL"):
            return redirect("instructor-cargo-bl", bl.pk)
    bls = list(manifest.bls.prefetch_related("events"))
    for bl in bls:
        bl.status = tracking(bl)["current_status"]
    return render_student_page(request, "instructor_portal/cargo_manifest.html", {
        "manifest": manifest, "form": form, "bl_form": bl_form, "bls": bls, "editing": editing,
    })


@login_required
@require_http_methods(["GET", "POST"])
def cargo_bl(request, bl_id):
    """One BL: its details and its stages."""
    _require_instructor(request.user)
    bl = get_object_or_404(CargoBl.objects.filter(manifest__in=_manifests(request.user)).select_related("manifest"), pk=bl_id)
    form = BlForm(request.POST or None, instance=bl)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"BL {bl.number} was saved.")
        return redirect("instructor-cargo-bl", bl.pk)
    view = tracking(bl)
    done = len(view["rows"])
    return render_student_page(request, "instructor_portal/cargo_bl.html", {
        "bl": bl, "form": form, "tracking": view,
        "next_stage": STAGES[done] if done < len(STAGES) else None, "last_stage": STAGES[done - 1] if done else None,
        "stage_total": len(STAGES), "now": timezone.localtime().strftime("%Y-%m-%dT%H:%M"),
    })


@login_required
@require_POST
def cargo_bl_stage(request, bl_id):
    _require_instructor(request.user)
    bl = get_object_or_404(CargoBl.objects.filter(manifest__in=_manifests(request.user)), pk=bl_id)
    number = request.POST.get("stage", "")
    try:
        at = request.POST.get("at", "").strip()
        at = timezone.make_aware(datetime.strptime(at, "%Y-%m-%dT%H:%M")) if at else None
        if request.POST.get("undo"):
            undo_stage(bl.pk, int(number))
            messages.success(request, "The latest stage was removed.")
        else:
            record_stage(bl.pk, request.user, int(number), at)
            messages.success(request, f"{STAGES[int(number) - 1].name} was recorded.")
    except ValueError:
        messages.error(request, "Enter a valid date and time.")
    except CargoError as error:
        messages.error(request, str(error))
    return redirect("instructor-cargo-bl", bl.pk)
