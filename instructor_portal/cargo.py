"""BL & Manifests: the training manifests and BLs students find in Cargo Tracking (scenarios/cargo_tracking.py)."""

import json
from datetime import datetime
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from core.admin_dashboard import render_student_page
from scenarios.cargo_tracking import (
    MANIFEST_STAGES, CargoError, add_bl, clean_units, house_problems, master_problems, update_bl, bl_stages, manifest_number, progress, record_manifest_stage, record_stage,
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
    # A house or console BL picks a master BL already in the system.
    master_number = forms.CharField(label="Master BL No.", required=False, max_length=40,
                                    help_text="House and Console BLs only.",
                                    widget=forms.TextInput(attrs={"data-lookup": "master", "data-lookup-fill": "code", "autocomplete": "off"}))

    class Meta:
        model = CargoBl
        fields = ("number", "bl_type", "master_number", "cargo_type", "packages", "package_unit", "packing_type", "gross_weight", "net_weight",
                  "description", "shipper_name", "shipper_address", "importer_name", "importer_address",
                  "terminal_code", "terminal_name", "delivery_code", "delivery_name", "forwarder")
        # The terminal and the place of delivery come from the Location of Goods list.
        widgets = {"description": forms.Textarea(attrs={"rows": 3}),
                   "shipper_address": forms.Textarea(attrs={"rows": 2}), "importer_address": forms.Textarea(attrs={"rows": 2}),
                   "terminal_code": forms.TextInput(attrs={"data-lookup": "location", "data-name-field": "id_terminal_name"}),
                   "delivery_code": forms.TextInput(attrs={"data-lookup": "location", "data-name-field": "id_delivery_name"})}
        labels = {"number": "BL No.", "bl_type": "BL Type", "gross_weight": "Gross weight (KG)", "net_weight": "Net weight (KG)"}
        help_texts = {"number": GENERATED}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["number"].required = False
        # A house BL takes its master's packing type, so it is checked in clean().
        self.fields["packing_type"].required = False
        for name in ("shipper_name", "shipper_address", "importer_name", "importer_address"):
            self.fields[name].required = True
        self.fields["master_number"].initial = self.instance.master_number
        self.fields["containers_data"].initial = json.dumps(self.instance.containers)
        self.fields["vins_data"].initial = json.dumps(self.instance.vins)
        if self.instance.pk:
            self.fields["number"].disabled = True
            # The stages a BL goes through depend on its type, and its house BLs need it to stay a master.
            self.fields["bl_type"].disabled = self.instance.events.exists() or self.instance.houses.exists()

    def clean_number(self):
        return self.cleaned_data["number"].strip().upper()

    def clean(self):
        data = super().clean()
        master = None
        if data.get("bl_type") in (CargoBl.BlType.HOUSE, CargoBl.BlType.CONSOLE):
            number = (data.get("master_number") or "").strip().upper()
            master = CargoBl.objects.filter(number=number, bl_type=CargoBl.BlType.MASTER).first() if number else None
            if not number:
                self.add_error("master_number", "Choose the master BL of a House or Console BL.")
            elif not master or master.pk == self.instance.pk:
                self.add_error("master_number", "No master BL has this number.")
            elif not master.packing_type:
                self.add_error("master_number", f"Master BL {master.number} has no packing type yet.")
                master = None
            else:
                data["packing_type"] = master.packing_type
        elif data.get("bl_type") and not data.get("packing_type") and "packing_type" not in self.errors:
            self.add_error("packing_type", "This field is required.")
        self.instance.master = master
        if data.get("net_weight") is not None and data.get("gross_weight") is not None and data["net_weight"] > data["gross_weight"]:
            self.add_error("net_weight", "The net weight cannot be more than the gross weight.")
        if data.get("packing_type"):
            rows = _json(data.get("containers_data"))
            if master:
                # A house BL's containers carry their master's sizes and seals.
                on_master = {row["number"]: row for row in master.container_list}
                missing = []
                for row in rows:
                    number = str(row.get("number") or "").strip().upper() if isinstance(row, dict) else ""
                    if number in on_master:
                        row.update({key: on_master[number][key] for key in ("size", "seal") if key in on_master[number]})
                    elif number:
                        missing.append(f"Container {number} is not on master BL {master.number}.")
                if missing:
                    for error in missing:
                        self.add_error(None, error)
                    return data
            containers, vins, errors = clean_units(data["packing_type"], rows, _json(data.get("vins_data")))
            for error in errors:
                self.add_error(None, error)
            self.instance.containers, self.instance.vins = containers, vins
        return data

    def _post_clean(self):
        super()._post_clean()
        # With the instance filled in, check it against its master or its house BLs.
        if self.errors:
            return
        bl = self.instance
        for error in house_problems(bl) if bl.has_master else master_problems(bl):
            self.add_error(None, error)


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
        if make_number:
            save_with_number(instance, "number", make_number)
        elif instance.pk:
            update_bl(instance)
        else:
            add_bl(instance)
    except CargoError as error:
        form.add_error(error.field, str(error))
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
    if request.method == "POST" and form.is_valid() and _saved(request, form, form.instance, None, "BL"):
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


@login_required
@require_http_methods(["GET"])
def cargo_master_search(request):
    """Master BLs in the system for a house BL's Search button, with what the BL form fills in from them."""
    _require_instructor(request.user)
    code = request.GET.get("code", "").strip().upper()[:40]
    name = request.GET.get("name", "").strip()[:120]
    rows = CargoBl.objects.filter(bl_type=CargoBl.BlType.MASTER).select_related("manifest").prefetch_related("houses").order_by("-created_at")
    if request.GET.get("exact"):
        rows = rows.filter(number=code)
    elif code:
        rows = rows.filter(number__icontains=code)
    if name:
        rows = rows.filter(Q(manifest__number__icontains=name) | Q(manifest__vessel_name__icontains=name))
    exclude = request.GET.get("exclude", "")
    page = Paginator(rows, 10).get_page(request.GET.get("page", 1))
    results = []
    for master in page.object_list:
        others = [house for house in master.houses.all() if str(house.pk) != exclude]
        results.append({
            "code": master.number, "name": f"{master.manifest.number} · {master.manifest.vessel_name}",
            "packing_type": master.packing_type, "packing_label": master.get_packing_type_display(),
            "packages": master.packages, "package_unit": master.package_unit, "gross_weight": str(master.gross_weight),
            "used_packages": sum(house.packages for house in others), "used_weight": str(sum((house.gross_weight for house in others), Decimal(0))),
            "containers": master.container_list, "vins": master.vins if master.packing_type == CargoBl.PackingType.VEHICLE else [],
            "cargo_type": master.cargo_type, "shipper_name": master.shipper_name, "shipper_address": master.shipper_address,
            "terminal_code": master.terminal_code, "terminal_name": master.terminal_name,
        })
    return JsonResponse({"results": results, "total": page.paginator.count, "page": page.number, "page_count": page.paginator.num_pages})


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
