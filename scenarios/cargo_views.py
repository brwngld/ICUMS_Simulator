"""Cargo Tracking in the simulator: a student finds a training BL by its number or Cargo Reference No."""

from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_GET

from core.admin_dashboard import render_student_page

from .cargo_tracking import tracking, visible_bls


@login_required
@require_GET
def cargo_tracking(request):
    bl_no = request.GET.get("bl", "").strip().upper()[:40]
    manifest_no = request.GET.get("mn", "").strip().upper()[:24]
    sequence = request.GET.get("msn", "").strip()[:4]
    bl, searched = None, bool(bl_no or manifest_no)
    if bl_no:
        bl = visible_bls(request.user).filter(number=bl_no).first()
    elif manifest_no and sequence.isdigit():
        bl = visible_bls(request.user).filter(manifest__number=manifest_no, sequence=int(sequence)).first()
    return render_student_page(request, "scenarios/cargo_tracking.html", {
        "bl": bl, "searched": searched, "bl_no": bl_no, "manifest_no": manifest_no, "sequence": sequence,
        "tracking": tracking(bl) if bl else None,
    })
