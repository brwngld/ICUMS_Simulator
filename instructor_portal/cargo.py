"""BL & Manifests: the training manifests and BLs students find in Cargo Tracking (scenarios/cargo_tracking.py)."""

import json
from datetime import datetime

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from core.admin_dashboard import render_student_page
from scenarios.cargo_tracking import (
    MANIFEST_STAGES, CargoError, add_bl, clean_units, bl_stages, manifest_number, progress, record_manifest_stage, record_stage,
    save_with_number, tracking, undo_manifest_stage, undo_stage,
)
from scenarios.country_codes import COUNTRY_CODES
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
        # Ports, the customs office and the nationality are picked from the simulator's search lists.
        widgets = {"estimated_arrival": forms.DateInput(attrs={"type": "date"}),
                   "vessel_nationality": forms.TextInput(attrs={"data-lookup": "country"}),
                   "port_of_loading": forms.TextInput(attrs={"data-lookup": "port"}),
                   "port_of_discharge": forms.TextInput(attrs={"data-lookup": "port"}),
                   "customs_office": forms.TextInput(attrs={"data-lookup": "office"})}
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
    # The containers and VINs, kept as JSON by the page's script (_cargo_units.html).
    containers_data = forms.CharField(widget=forms.HiddenInput, required=False)
    vins_data = forms.CharField(widget=forms.HiddenInput, required=False)

    class Meta:
        model = CargoBl
        fields = ("number", "bl_type", "master_number", "master_packages", "master_gross_weight", "cargo_type", "packages", "package_unit", "packing_type", "gross_weight", "net_weight",
                  "description", "terminal_code", "terminal_name", "delivery_code", "delivery_name", "forwarder")
        # The terminal and the place of delivery come from the Location of Goods list.
        widgets = {"description": forms.Textarea(attrs={"rows": 3}),
                   "terminal_code": forms.TextInput(attrs={"data-lookup": "location", "data-name-field": "id_terminal_name"}),
                   "delivery_code": forms.TextInput(attrs={"data-lookup": "location", "data-name-field": "id_delivery_name"})}
        labels = {"number": "BL No.", "bl_type": "BL Type", "master_number": "Master BL No.", "master_packages": "Master packages",
                  "master_gross_weight": "Master gross weight (KG)", "gross_weight": "Gross weight (KG)", "net_weight": "Net weight (KG)"}
        help_texts = {"number": GENERATED, "master_number": "House and Console BLs only. " + GENERATED}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["number"].required = False
        self.fields["packing_type"].required = True
        self.fields["containers_data"].initial = json.dumps(self.instance.containers)
        self.fields["vins_data"].initial = json.dumps(self.instance.vins)
        if self.instance.pk:
            self.fields["number"].disabled = True
            # The stages a BL goes through depend on its type.
            self.fields["bl_type"].disabled = self.instance.events.exists()

    def clean_number(self):
        return self.cleaned_data["number"].strip().upper()

    def clean_master_number(self):
        return self.cleaned_data["master_number"].strip().upper()

    def clean(self):
        data = super().clean()
        if data.get("bl_type") == CargoBl.BlType.MASTER:
            data["master_number"], data["master_packages"], data["master_gross_weight"] = "", None, None
        else:
            for name in ("master_packages", "master_gross_weight"):
                if data.get(name) is None and name not in self.errors:
                    self.add_error(name, "Enter the master BL's figure for a House or Console BL.")
        if data.get("net_weight") is not None and data.get("gross_weight") is not None and data["net_weight"] > data["gross_weight"]:
            self.add_error("net_weight", "The net weight cannot be more than the gross weight.")
        if data.get("packing_type"):
            containers, vins, errors = clean_units(data["packing_type"], _json(data.get("containers_data")), _json(data.get("vins_data")))
            for error in errors:
                self.add_error(None, error)
            self.instance.containers, self.instance.vins = containers, vins
        return data


def _json(value):
    try:
        return json.loads(value or "[]")
    except ValueError:
        return []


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
        "country_codes": COUNTRY_CODES,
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
    events = list(manifest.events.all())
    next_stage, last_stage = progress(MANIFEST_STAGES, events)
    return render_student_page(request, "instructor_portal/cargo_manifest.html", {
        "country_codes": COUNTRY_CODES,
        "manifest": manifest, "form": form, "bl_form": bl_form, "bls": bls, "editing": editing,
        "stage_rows": [(stage, next((event for event in events if event.stage == stage.number), None)) for stage in MANIFEST_STAGES],
        "next_stage": next_stage, "last_stage": last_stage, "stage_total": len(MANIFEST_STAGES), "now": _now(),
        "stage_url": reverse("instructor-cargo-manifest-stage", args=(manifest.pk,)),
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
    stages = bl_stages(bl)
    next_stage, last_stage = progress(stages, bl.events.all())
    return render_student_page(request, "instructor_portal/cargo_bl.html", {
        "country_codes": COUNTRY_CODES,
        "bl": bl, "form": form, "tracking": tracking(bl),
        "next_stage": next_stage, "last_stage": last_stage, "stage_total": len(stages),
        "stage_position": stages.index(next_stage) + 1 if next_stage else None, "now": _now(),
        "stage_url": reverse("instructor-cargo-bl-stage", args=(bl.pk,)),
    })


def _now():
    return timezone.localtime().strftime("%Y-%m-%dT%H:%M")


def _stage_post(request, record, undo):
    """Record or remove a stage from the posted form."""
    try:
        number = int(request.POST.get("stage", ""))
        at = request.POST.get("at", "").strip()
        at = timezone.make_aware(datetime.strptime(at, "%Y-%m-%dT%H:%M")) if at else None
    except ValueError:
        messages.error(request, "Enter a valid date and time.")
        return
    try:
        if request.POST.get("undo"):
            undo(number)
            messages.success(request, "The latest stage was removed.")
        else:
            record(number, at)
            messages.success(request, "The stage was recorded.")
    except CargoError as error:
        messages.error(request, str(error))


@login_required
@require_POST
def cargo_bl_stage(request, bl_id):
    _require_instructor(request.user)
    bl = get_object_or_404(CargoBl.objects.filter(manifest__in=_manifests(request.user)), pk=bl_id)
    _stage_post(request, lambda number, at: record_stage(bl.pk, request.user, number, at), lambda number: undo_stage(bl.pk, number))
    return redirect("instructor-cargo-bl", bl.pk)


@login_required
@require_POST
def cargo_manifest_stage(request, manifest_id):
    _require_instructor(request.user)
    manifest = get_object_or_404(_manifests(request.user), pk=manifest_id)
    _stage_post(request, lambda number, at: record_manifest_stage(manifest.pk, request.user, number, at),
                lambda number: undo_manifest_stage(manifest.pk, number))
    return redirect("instructor-cargo-manifest", manifest.pk)
