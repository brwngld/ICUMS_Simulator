"""The Customs desk: instructors stand in for the customs officers.

A submitted BOE waits here for each customs step (scenarios.customs_process).
An instructor sees their own students' BOEs; administrators see all of them.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.http import FileResponse, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_GET, require_POST

from core.admin_dashboard import render_student_page
from scenarios.boe_objection import open_objection, reply_to_objection
from scenarios.boe_print import build_training_boe_pdf
from scenarios.customs_process import CUSTOMS_STEPS, RISK_COLOURS, RISK_STEP, CustomsStepError, next_step, processing_history, record_step
from scenarios.models import BoeDeclaration, BoeObjectionFile, GhanaHSCode

from .views import _instructor_enrolments, _require_instructor


def _boes(user):
    """Submitted BOEs this person may process.

    Demonstration and practice-run records stay out: the UCR is a join, so its
    scopes are named here.
    """
    rows = (
        BoeDeclaration.objects.exclude(status=BoeDeclaration.Status.DRAFT)
        .filter(demonstration_session__isnull=True, ucr__demonstration_session__isnull=True, ucr__practice_attempt__isnull=True)
        .select_related("owner", "ucr", "idf__consignment_application")
    )
    if user.is_superuser or user.groups.filter(name="Administrator").exists():
        return rows
    students = _instructor_enrolments(user).order_by().values("student_id")
    return rows.filter(Q(owner=user) | Q(owner__in=students))


@login_required
@require_GET
def customs_desk(request):
    _require_instructor(request.user)
    rows = _boes(request.user)
    objected = Q(status=BoeDeclaration.Status.ASSESSED, objections__isnull=False, objections__replied_at__isnull=True)
    waiting = list(rows.filter(Q(status=BoeDeclaration.Status.SUBMITTED) | objected).distinct().prefetch_related("stage_events").order_by("submitted_at"))
    for row in waiting:
        row.next_step = next_step(row)
    done = (rows.exclude(status=BoeDeclaration.Status.SUBMITTED).exclude(pk__in=[row.pk for row in waiting])
            .order_by("-updated_at")[:20])
    return render_student_page(request, "instructor_portal/customs_desk.html", {
        "waiting": waiting, "done": done, "step_total": len(CUSTOMS_STEPS),
    })


@login_required
@require_GET
def customs_desk_boe(request, declaration_id):
    """One BOE: what the officers check, its history and the next step."""
    from scenarios.views import _boe_assessed_figures, _boe_declaration_context

    _require_instructor(request.user)
    declaration = get_object_or_404(_boes(request.user), pk=declaration_id)
    page = _boe_declaration_context(declaration)
    figures = _boe_assessed_figures(declaration)
    tariff = dict(GhanaHSCode.objects.filter(code__in=[row["hs_code"] for row in figures["items"]]).values_list("code", "description"))
    form_items = [item for item in (declaration.form_data or {}).get("items") or [] if isinstance(item, dict)]
    items = [
        {**figure, "tariff": tariff.get(figure["hs_code"], ""),
         "description": str(form_items[figure["index"]].get("description") or ""),
         "duty_rate": next((row["rate"] for row in figure["rows"] if row["code"] == "01"), "")}
        for figure in figures["items"]
    ]
    files = {}
    for attachment in declaration.ucr.attachments.all():
        files.setdefault(attachment.row_index, []).append(attachment)
    documents = [
        {"name": document.get("name") or document.get("code"), "reference": document.get("reference") or "", "files": files.get(index, [])}
        for index, document in enumerate(declaration.ucr.documents or []) if isinstance(document, dict)
    ]
    step = next_step(declaration)
    return render_student_page(request, "instructor_portal/customs_desk_boe.html", {
        "declaration": declaration,
        "summary_header": page["summary_header"],
        "importer": ", ".join(part for part in (page["importer_code"], page["importer_name"]) if part),
        "items": items,
        "documents": documents,
        "figures": figures,
        "history": processing_history(declaration),
        "objection": open_objection(declaration),
        "step": step,
        "step_total": len(CUSTOMS_STEPS),
        "risk_colours": RISK_COLOURS if step and step.number == RISK_STEP else (),
    })


@login_required
@require_POST
def customs_desk_step(request, declaration_id):
    """Record the step the instructor was shown."""
    _require_instructor(request.user)
    declaration = get_object_or_404(_boes(request.user), pk=declaration_id)
    number = request.POST.get("step", "")
    try:
        step = record_step(declaration.pk, request.user, int(number) if number.isdecimal() else 0, request.POST.get("risk", ""))
    except CustomsStepError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"{step.action or step.process} was recorded.")
    return redirect("customs-desk-boe", declaration_id=declaration.pk)


@login_required
@require_POST
def customs_desk_reply(request, declaration_id):
    """Answer the student's objection and issue the assessment again."""
    _require_instructor(request.user)
    declaration = get_object_or_404(_boes(request.user), pk=declaration_id)
    try:
        reply_to_objection(declaration.pk, request.POST.get("objection", ""), request.user, request.POST.get("reply", ""))
    except ValidationError as error:
        messages.error(request, error.messages[0])
    else:
        messages.success(request, "Your reply was sent and the assessment was issued again.")
    return redirect("customs-desk-boe", declaration_id=declaration.pk)


@login_required
@require_GET
def customs_desk_objection_file(request, declaration_id, file_id):
    _require_instructor(request.user)
    declaration = get_object_or_404(_boes(request.user), pk=declaration_id)
    file = get_object_or_404(BoeObjectionFile, pk=file_id, objection__declaration=declaration)
    return FileResponse(file.file.open("rb"), as_attachment=True, filename=file.original_name)


@login_required
@require_GET
def customs_desk_print(request, declaration_id):
    from scenarios.views import _boe_assessed_figures, _boe_declaration_context

    _require_instructor(request.user)
    declaration = get_object_or_404(_boes(request.user), pk=declaration_id)
    pdf = build_training_boe_pdf(_boe_declaration_context(declaration), _boe_assessed_figures(declaration), declaration.current_state)
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="training-boe-{declaration.declaration_no}.pdf"'
    response["Cache-Control"] = "private, no-store"
    return response


@login_required
@require_GET
def customs_desk_document(request, declaration_id, attachment_id):
    """A file the student attached to the BOE's UCR."""
    _require_instructor(request.user)
    declaration = get_object_or_404(_boes(request.user), pk=declaration_id)
    attachment = get_object_or_404(declaration.ucr.attachments, pk=attachment_id)
    return FileResponse(attachment.file.open("rb"), as_attachment=True, filename=attachment.original_name)
