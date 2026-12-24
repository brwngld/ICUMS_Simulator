from django.contrib import messages
from django.contrib.auth import get_user_model, login as auth_login
from django.contrib.auth.decorators import login_required
from django.core.validators import validate_email
from django.http import Http404, HttpResponse, JsonResponse, FileResponse
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError, Q, Max
from django.db.models.functions import Coalesce
from django.db.models import Case, Exists, IntegerField, OuterRef, Value, When
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render

from core import throttle
from core.admin_dashboard import render_student_page
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST
from django.utils import timezone
from django.core.serializers.json import DjangoJSONEncoder
from functools import wraps
from decimal import Decimal, ROUND_HALF_UP


def _q2(value):
    return Decimal(str(value or 0)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
from datetime import date, timedelta
import json
import os

from onboarding.services import active_enrolments, enrolment_for_request, needs_disclaimer_acceptance, programme_param

from .country_codes import COUNTRY_CODES, COUNTRY_CODE_SET
from . import simulator_session

COUNTRY_DISPLAY_NAMES = dict(COUNTRY_CODES)
from .currency import CURRENCY_NAMES, current_rates, rate_valid_until, rates_for, refresh_if_due
from .customs_process import QUERY_ACTION, processing_history, query_waits_for_declarant, receive_boe
from .demonstration_boe_actions import recorded_boe_action
from .demonstration_record_actions import own_records, record_action, recorded_action, recording_session
from .models import CUSTOMS_ZONES
from .models import CustomsOfficeCode as CustomsOfficeCodeModel
from .models import CustomsAreaCode
from .models import (BillOfLading, CommercialDocument, ScenarioActionDefinition, ScenarioAttempt, ScenarioDocument,
                     ScenarioVersion, TrainingStakeholder, TrainingServiceProvider, UcrDeclaration, UcrDocumentAttachment,
                     allocate_ucr_number, purge_expired_ucr_drafts)
from .models import BoeBill, BoeCancellationRequest, BoeDeclaration, BoeObjectionFile, ConsignmentApplication, CustomsProcedureCode, CustomsRegime, GhanaHSCode, MdaAgency, MdaApplication, MdaConsignmentRequest, MdaProcess, MdaStatus, PortCode, allocate_application_number, allocate_boe_number, allocate_job_number
from django.core.files.base import ContentFile
from .boe_bills import at_rates, update_bills
from .boe_objection import open_objection, submit_objection
from . import boe_cancellation, vehicle
from .boe_print import build_assessment_notice_pdf, build_bill_pdf, build_opt_in_out_pdf, build_training_boe_pdf
from . import opt_in_out
from .pdfs import build_bill_of_lading_pdf, build_commercial_document_pdf, build_fictitious_document_pdf, build_mda_application_pdf
from assessment.models import TaxCode
from assessment.service import boe_tax_figures, tax_catalog
from .services import available_actions, perform_action, practical_is_unlocked, record_hint, start_or_resume_attempt
from .bindings import SIMULATOR_BINDING_ROUTES
from . import guides
from .verification import mark_step_verified, record_step_open, verify_step
from accounts.models import SimulatorCredential
from django.utils.http import url_has_allowed_host_and_scheme


def _is_simulator_author(user):
    return user.is_authenticated and (user.is_staff or user.is_superuser or user.groups.filter(name__in=("Instructor", "Administrator")).exists())


def _has_simulator_access(request):
    if _is_simulator_author(request.user):
        return True
    if not request.user.is_authenticated or request.session.get("simulator_user_id") != str(request.user.pk):
        return False
    credential = SimulatorCredential.objects.filter(user=request.user).first()
    return bool(credential and credential.is_current)


def _review_target(request):
    """Staff review mode: the student whose simulator work the signed-in staff member is viewing.

    Review sessions are strictly view-only; every write endpoint refuses them.
    """
    if not request.user.is_authenticated or not _is_simulator_author(request.user):
        return None
    target_id = request.session.get("simulator_review_user_id")
    if not target_id:
        return None
    return get_user_model().objects.filter(pk=target_id).first()


def _effective_owner(request):
    return _review_target(request) or request.user


def _review_json_guard(request):
    if _review_target(request) is None:
        return None
    return JsonResponse({"error": "Review access is view-only. Exit student review to make changes."}, status=403)


def _review_form_guard(request):
    if _review_target(request) is None:
        return None
    messages.error(request, "Review access is view-only. Exit student review to make changes.")
    return redirect("simulator-portal")


def _safe_simulator_next(request):
    """Pop and validate the post-login simulator destination.

    Only same-app ``/practical/`` paths pass: no scheme, no netloc, no
    scheme-relative ``//`` tricks (url_has_allowed_host_and_scheme with an
    empty allowed set rejects anything carrying a host). Anything else is
    discarded so the login flow can never become an open redirect.
    """
    candidate = request.session.pop("simulator_login_next", "")
    if not isinstance(candidate, str) or not candidate:
        return ""
    if not candidate.startswith("/practical/") or candidate.startswith("//"):
        return ""
    if not url_has_allowed_host_and_scheme(candidate, allowed_hosts=None):
        return ""
    return candidate


def _frame_for_practice_desk(request, response):
    """Let this origin frame a simulator page inside a guided-practice pane.

    The permission is granted per response, only when the browser itself reports
    that this document is being loaded as a frame (``Sec-Fetch-Dest: iframe``),
    so it survives the simulator's own POST-then-redirect navigation (save a
    draft, land on its detail page) that a query-string marker could not.
    ``DENY`` stays the default for every other request and for the rest of the
    site; Django's clickjacking middleware leaves a header that the view has
    already set alone, so no settings change is involved.

    The name still points at the /test desk spike that introduced it, but the
    shipped Theory & Practical workspace (``hybrid-workspace``) depends on the
    same behaviour, so removing the desk does not make this dead code.
    """
    if request.method == "GET" and request.headers.get("Sec-Fetch-Dest", "") == "iframe":
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
    return response


def simulator_access_required(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not _has_simulator_access(request):
            messages.warning(request, "Enter your current simulator credentials to continue.")
            requested = request.get_full_path()
            if requested.startswith("/practical/") and not requested.startswith("//"):
                request.session["simulator_login_next"] = requested
            return redirect(f"{reverse('simulator-portal')}?login=1")
        return _frame_for_practice_desk(request, view(request, *args, **kwargs))
    return wrapped


def simulator_portal(request):
    student_id_hint = request.user.student_id if request.user.is_authenticated else ""
    response = render_student_page(request, "scenarios/portal.html", {"simulator_access": _has_simulator_access(request), "student_id_hint": student_id_hint})
    return _frame_for_practice_desk(request, response)


def simulator_more_information(request):
    """Public explainer shown where the service-area menu would otherwise be.

    Reachable without an account: it is the answer to "is this the real
    ICUMS?", so it has to be readable before anyone can sign in.
    """
    from onboarding.services import current_disclaimer

    return render_student_page(request, "scenarios/more_information.html", {
        "disclaimer": current_disclaimer(),
        "simulator_access": _has_simulator_access(request),
    })


@require_POST
def simulator_review_login(request):
    """Staff-only: browse one student's simulator work with view-only access."""
    if not _is_simulator_author(request.user):
        raise PermissionDenied("Student review is a staff feature.")
    query = request.POST.get("student", "").strip()
    if not query:
        messages.error(request, "Enter the student's ID or name to review their work.")
        return redirect("simulator-portal")
    query_lower = query.lower()
    matches = []
    for credential in SimulatorCredential.objects.select_related("user"):
        user = credential.user
        haystacks = [user.student_id or "", user.username, user.first_name, user.last_name, user.get_full_name()]
        if any(field.strip().lower() == query_lower for field in haystacks):
            matches.append(user)
    if not matches:
        messages.error(request, f"No simulator student matches “{query}”.")
    elif len(matches) > 1:
        messages.error(request, f"Several students match “{query}” — use the Student ID instead.")
    else:
        student = matches[0]
        request.session["simulator_review_user_id"] = str(student.pk)
        messages.success(request, f"Reviewing the work of {student.get_full_name() or student.username} ({student.student_id or 'no ID'}) — view only.")
    return redirect("simulator-portal")


@require_POST
def simulator_review_exit(request):
    if not _is_simulator_author(request.user):
        raise PermissionDenied("Student review is a staff feature.")
    request.session.pop("simulator_review_user_id", None)
    messages.info(request, "Student review ended; you are back to your own workspace.")
    return redirect("simulator-portal")


@require_POST
def simulator_login(request):
    student_id = request.POST.get("student_id", "").strip().upper()
    password = request.POST.get("password", "")
    address = throttle.client_address(request)
    if throttle.exhausted("sim-login:id", student_id, throttle.SIMULATOR_ID_LIMIT, throttle.SIMULATOR_WINDOW_SECONDS) or throttle.exhausted(
        "sim-login:address", address, throttle.SIMULATOR_ADDRESS_LIMIT, throttle.SIMULATOR_WINDOW_SECONDS
    ):
        messages.error(request, "Too many failed simulator sign-in attempts. Please wait a few minutes and try again.")
        return redirect("simulator-portal")
    credential = SimulatorCredential.objects.select_related("user").filter(user__student_id=student_id).first()
    if not credential or not credential.matches(password):
        throttle.record("sim-login:id", student_id, throttle.SIMULATOR_WINDOW_SECONDS)
        throttle.record("sim-login:address", address, throttle.SIMULATOR_WINDOW_SECONDS)
        messages.error(request, "The Student ID or simulator password is invalid or expired.")
        return redirect("simulator-portal")
    user = credential.user
    if not user.is_active:
        messages.error(request, "This student account is inactive.")
        return redirect("simulator-portal")
    throttle.clear("sim-login:id", student_id)
    auth_login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    request.session["simulator_user_id"] = str(user.pk)
    simulator_session.touch(request)
    messages.success(request, "Simulator access granted.")
    next_path = _safe_simulator_next(request)
    if next_path:
        return redirect(next_path)
    return redirect("simulator-portal")


@require_POST
def simulator_keepalive(request):
    """The top bar's Reset: restart the 30-minute simulator countdown.

    The idle-timeout middleware has already counted this request as activity
    (it is under /practical/); the answer is the fresh time left, or 0 when
    the sign-in had already ended.
    """
    from django.http import JsonResponse

    left = simulator_session.seconds_left(request)
    return JsonResponse({"seconds_left": left or 0})


@require_POST
def simulator_logout(request):
    """Sign out is decided by the session type, not by the account's privileges.

    Review mode ends back at the staff member's own workspace; a simulator
    credential session (a student login) always signs out; bare staff sessions
    have permanent simulator access and therefore nothing to sign out of.
    """
    if _review_target(request) is not None:
        request.session.pop("simulator_review_user_id", None)
        messages.info(request, "Student review ended; you are back to your own workspace.")
        return redirect("simulator-portal")
    if request.session.get("simulator_user_id"):
        request.session.pop("simulator_user_id", None)
        messages.info(request, "You have signed out of the simulator workspace.")
        return redirect("simulator-portal")
    if _is_simulator_author(request.user):
        messages.warning(
            request,
            "Staff and administrators have permanent simulator access, so simulator sign-out is unavailable. Use the main account sign-out to end your session.",
        )
        return redirect("simulator-portal")
    messages.info(request, "You have signed out of the simulator workspace.")
    return redirect("simulator-portal")


@require_POST
def simulator_reset_request(request):
    student_id = request.POST.get("student_id", "").strip().upper()
    credential = SimulatorCredential.objects.filter(user__student_id=student_id).first()
    if credential:
        credential.reset_requested_at = timezone.now()
        credential.save(update_fields=("reset_requested_at",))
    messages.success(request, "If the Student ID is registered, the instructor dashboard now shows your reset request.")
    return redirect("simulator-portal")


@simulator_access_required
def cargo_direct_delivery(request):
    """Frontend-only Sea Import > Discharge > Direct Delivery screen."""
    return render_student_page(request, "scenarios/cargo_direct_delivery.html")


@simulator_access_required
def cargo_service_request(request):
    """Frontend-only Cargo > Sea Import > Service Request flow."""
    return render_student_page(request, "scenarios/cargo_service_request.html")


CARGO_REFERENCE_PAGES = {
    "vessel-arrival": ("Vessel Arrival", "Sea Import · Tracking", ["Vessel Name", "Voyage No.", "Port of Arrival", "Arrival Date"], ["Vessel", "Voyage", "Port", "ETA", "Status"]),
    "vessel-schedule": ("Vessel Schedule", "Sea Import · Tracking", ["Vessel Name", "Voyage No.", "Port of Loading", "Port of Discharge"], ["Vessel", "Voyage", "Loading Port", "Discharge Port", "Schedule"]),
    "manifest-status": ("Sea Manifest Status", "Sea Import · Tracking", ["Manifest No.", "Vessel Name", "Voyage No.", "Status"], ["Manifest No.", "Vessel", "Voyage", "Submitted", "Status"]),
    "boe-status": ("BOE Status", "Sea Import · Tracking", ["BOE No.", "IMP. CODE/EXP. CODE"], ["BOE No.", "Importer/Exporter Code", "Declaration No.", "Status"]),
    "sea-export": ("Sea Export", "Cargo · Sea Export", ["Manifest No.", "Exporter Code or Name", "BL Number", "Status"], ["Manifest No.", "Exporter", "BL Number", "Status"]),
    "air-import": ("Air Import", "Cargo · Air Import", ["AWB No.", "Flight No.", "Importer Code or Name", "Status"], ["AWB No.", "Flight", "Importer", "Status"]),
    "road-manifest": ("Road Manifest", "Cargo · Road Manifest", ["Manifest No.", "Truck No.", "Transporter", "Status"], ["Manifest No.", "Truck No.", "Transporter", "Status"]),
    "transportation": ("Transportation", "Cargo · Transportation", ["Request No.", "Transporter", "Vehicle No.", "Status"], ["Request No.", "Transporter", "Vehicle", "Status"]),
    "customs-area": ("Customs Area", "Cargo · Customs Area", ["Reference No.", "Importer Code or Name", "Location", "Status"], ["Reference No.", "Importer", "Location", "Status"]),
}

for _key, _title, _section in (
    ("export-sea-manifest-boe-matching", "Export Sea Manifest BOE Matching", "Sea Export · Manifest"),
    ("air-service-request", "Service Request", "Air Import · Service Request"),
    ("road-consignment-list", "Road Consignment List", "Road Manifest · Manifest"),
    ("road-consignment-amend-list", "Road Consignment Amend List", "Road Manifest · Manifest"),
    ("vehicle-list", "Vehicle List", "Road Manifest · Manifest"),
    ("vehicle-amend", "Vehicle Amend", "Road Manifest · Manifest"),
    ("bt-declaration", "BT Declaration", "Transportation · Bonded Transportation"),
    ("bt-amendment-declaration", "BT Amendment Declaration", "Transportation · Bonded Transportation"),
    ("holding-area-transfer", "Holding Area Transfer", "Transportation"),
    ("non-exited-bt-report", "List of non-exited BT", "Transportation · Non Exited BT"),
    ("sigmat-route-amend", "SIGMAT Route Amend", "Transportation"),
    ("weighbridge-list", "WeighBridge List", "Transportation · WeighBridge Report"),
    ("dummy-bl-list", "Dummy BL List", "Customs Area · Dummy BL"),
    ("dummy-bl-restoration-list", "Dummy BL Restoration List", "Customs Area · Dummy BL"),
    ("merge-bl-restoration-list", "Merge BL Restoration List", "Customs Area · Merge BL"),
    ("merge-bl-list", "Merge BL List", "Customs Area · Merge BL"),
    ("ucl-release", "UCL Release", "Customs Area · UCL"),
    ("temporary-importation", "Temporary Importation", "Customs Area · Temporary Importation"),
    ("temporary-importation-closure", "Temporary Importation Closure", "Customs Area · Temporary Importation"),
    ("release-of-blocking", "Release of Blocking", "Customs Area"),
):
    CARGO_REFERENCE_PAGES[_key] = (_title, f"Cargo · {_section}", ["Reference No.", "Status", "Register Date"], ["No.", "Reference No.", "Status", "Register Date"])


@simulator_access_required
def cargo_reference_page(request, page_key):
    page = CARGO_REFERENCE_PAGES.get(page_key)
    if page is None:
        raise PermissionDenied("Unknown Cargo reference page.")
    title, section, fields, columns = page
    return render_student_page(request, "scenarios/cargo_reference_page.html", {"title": title, "section": section, "fields": fields, "columns": columns})


@simulator_access_required
def clearance_workspace(request):
    """Clearance entry point: the Create BOE Declaration selector."""
    regimes = list(CustomsRegime.objects.filter(is_active=True).values_list("code", "name"))
    return render_student_page(request, "scenarios/clearance_workspace.html", {"boe_regimes": regimes, "boe_zones": CUSTOMS_ZONES})


@simulator_access_required
@require_GET
def clearance_cpc_search(request):
    """Return active CPCs belonging to the selected customs regime."""
    regime = request.GET.get("regime", "").strip().upper()[:2]
    query = request.GET.get("q", "").strip()[:240]
    code = request.GET.get("code", "").strip().upper()[:12]
    description = request.GET.get("description", "").strip()[:240]
    records = CustomsProcedureCode.objects.filter(is_active=True, regime__is_active=True, regime__code=regime)
    if query:
        records = records.filter(Q(code__icontains=query) | Q(description__icontains=query))
    if code:
        records = records.filter(code__icontains=code)
    if description:
        records = records.filter(description__icontains=description)
    page = Paginator(records, 100).get_page(request.GET.get("page", 1))
    return JsonResponse({
        "results": [{"code": record.code, "description": record.description} for record in page.object_list],
        "total": page.paginator.count,
        "page": page.number,
        "page_count": page.paginator.num_pages,
    })


@simulator_access_required
def clearance_reference_page(request, page_key):
    if page_key == "search-cancellation-request":
        return _search_cancellation_request(request)
    title = page_key.replace("-", " ").title()
    return render_student_page(request, "scenarios/clearance_reference_page.html", {
        "title": title,
        "clearance_fields": ["Reference No.", "Status", "Importer Code or Name", "Register Date"],
        "clearance_statuses": ["Draft", "Submitted", "Approved"],
        "clearance_columns": ["No.", "Reference No.", "Importer", "Status", "Register Date"],
    })


#: ICUMS's lists on Search Cancellation Request (searchStatusCd, searchClearancePlanCd), from Bernard 2026-12-19.
CANCEL_REQUEST_STATUSES = [("RQ", "RQ, Cancel Request"), ("AP", "AP, Cancel Request Approved"),
                           ("RJ", "RJ, Cancel Request Rejected"), ("CP", "CP, Cancel Pending")]
#: ICUMS's Status list on Search Simple Amendment and Search Post Entry (searchStatusCd), from Bernard 2026-12-19.
DECLARATION_SEARCH_STATUSES = [("AP", "AP, Accepted"), ("CA", "CA, Cancelled"), ("DE", "DE, Deactivated"), ("DR", "DR, Draft"),
                               ("RJ", "RJ, Rejected"), ("SU", "SU, Submitted"), ("OH", "OH, OnHold"), ("ER", "ER, Error"),
                               ("PR", "PR, Post Entry Received"), ("SR", "SR, Simple Amendment Received")]
CANCEL_SEARCH_CL_PLANS = [("PMD", "PMD, Pre-Arrival Declaration"), ("DPM", "DPM, Declaration Post-Arrival"),
                          ("EWD", "EWD, Ex Warehouse Declaration"), ("EXD", "EXD, Export Declaration"),
                          ("NBD", "NBD, Non BL(AWB) Declaration"), ("CGD", "CGD, Courier Goods Declaration"),
                          ("EFD", "EFD, Ex FZ/SS/DFS Declaration")]


def _search_cancellation_request(request):
    """Search Cancellation Request (2026-12-19): every cancellation request, as in ICUMS.

    While a request waits (RQ) its BOE is off Search BOE; once Customs approves (AP)
    or rejects (RJ) it the BOE is back there, and the request stays listed here.
    Nothing in the simulator puts a request in CP, Cancel Pending, yet.
    """
    from .models import BoeCancellationRequest, CustomsRegime

    today = timezone.localdate()
    searched = bool(request.GET)
    keys = ("job", "boe", "regime", "status", "cl_plan", "date_from", "date_to")
    filters = {key: request.GET.get(key, "").strip() for key in keys}
    if not searched:
        filters["date_from"] = (today - timedelta(days=30)).isoformat()
        filters["date_to"] = today.isoformat()
    rows = (BoeCancellationRequest.objects
            .filter(declaration__owner=_effective_owner(request))
            .select_related("declaration").order_by("-requested_at", "-pk"))
    if filters["job"]:
        rows = rows.filter(declaration__job_no__icontains=filters["job"])
    if filters["boe"]:
        rows = rows.filter(declaration__declaration_no__icontains=filters["boe"])
    if filters["regime"]:
        rows = rows.filter(declaration__regime__iexact=filters["regime"])
    status_filter = {"RQ": {"approved__isnull": True}, "AP": {"approved": True}, "RJ": {"approved": False}}
    if filters["status"] == "CP":
        rows = rows.none()
    elif filters["status"] in status_filter:
        rows = rows.filter(**status_filter[filters["status"]])
    if filters["cl_plan"]:
        plan = Q(declaration__form_data__clearance_plan=filters["cl_plan"])
        if filters["cl_plan"] == "DPM":  # BOEs made before CL. Plan was saved count as DPM.
            plan |= Q(declaration__form_data__clearance_plan__isnull=True)
        rows = rows.filter(plan)
    if filters["date_from"]:
        rows = rows.filter(requested_at__date__gte=filters["date_from"])
    if filters["date_to"]:
        rows = rows.filter(requested_at__date__lte=filters["date_to"])
    rows = list(rows)
    statuses = dict(CANCEL_REQUEST_STATUSES)
    for row in rows:
        row.status_display = statuses["RQ" if row.approved is None else "AP" if row.approved else "RJ"]
        row.cl_plan = str((row.declaration.form_data or {}).get("clearance_plan") or "DPM")
    regime_name = ""
    if filters["regime"]:
        regime_name = CustomsRegime.objects.filter(code=filters["regime"]).values_list("name", flat=True).first() or ""
    return render_student_page(request, "scenarios/boe_cancellation_search.html", {
        "rows": rows,
        "filters": filters,
        "regime_name": regime_name,
        "status_options": CANCEL_REQUEST_STATUSES,
        "cl_plan_options": CANCEL_SEARCH_CL_PLANS,
        "boe_regimes": list(CustomsRegime.objects.filter(is_active=True).values_list("code", "name")),
    })


#: Search fields Search BOE, Create/Search Simple Amendment and Post Entry share (2026-12-19).
BOE_SEARCH_KEYS = ("job", "boe", "bl_awb", "ucr", "regime", "importer", "exporter", "user_reference", "cl_plan", "status", "date_from", "date_to")


def boe_search_filters(request):
    return {key: request.GET.get(key, "").strip() for key in BOE_SEARCH_KEYS}


def filter_boes(records, filters, prefix=""):
    """Apply the shared BOE search fields; ``prefix`` reaches the BOE from a related row ("declaration__")."""
    p = prefix
    if filters.get("job"):
        records = records.filter(**{f"{p}job_no__icontains": filters["job"]})
    if filters.get("boe"):
        records = records.filter(**{f"{p}declaration_no__icontains": filters["boe"]})
    if filters.get("bl_awb"):
        records = records.filter(**{f"{p}form_data__bl_awb_no__icontains": filters["bl_awb"]})
    if filters.get("ucr"):
        records = records.filter(**{f"{p}ucr__ucr_no__icontains": filters["ucr"]})
    if filters.get("regime"):
        records = records.filter(**{f"{p}regime__iexact": filters["regime"]})
    if filters.get("importer"):
        records = records.filter(**{f"{p}form_data__importer__code__icontains": filters["importer"]})
    if filters.get("exporter"):
        records = records.filter(**{f"{p}form_data__exporter__name__icontains": filters["exporter"]})
    if filters.get("user_reference"):
        records = records.filter(
            Q(**{f"{p}form_data__user_reference__iexact": filters["user_reference"]})
            | Q(**{f"{p}ucr__user_reference__iexact": filters["user_reference"]}))
    if filters.get("cl_plan"):
        plan = Q(**{f"{p}form_data__clearance_plan": filters["cl_plan"]})
        if filters["cl_plan"] == "DPM":  # BOEs made before CL. Plan was saved count as DPM.
            plan |= Q(**{f"{p}form_data__clearance_plan__isnull": True})
        records = records.filter(plan)
    return records


@simulator_access_required
def declaration_search(request, search_kind):
    titles = {
        "boe": "Search BOE Declaration",
        "simple-amendment": "Search Simple Amendment",
        "post-entry": "Search Post Entry Declaration",
    }
    context = {"page_title": titles[search_kind], "cl_plan_options": CANCEL_SEARCH_CL_PLANS,
               "boe_regimes": list(CustomsRegime.objects.filter(is_active=True).values_list("code", "name"))}
    if search_kind == "simple-amendment":
        from .amendment_views import simple_amendment_search_context

        context.update(simple_amendment_search_context(request))
    elif search_kind == "post-entry":
        context.update({"filters": boe_search_filters(request), "status_options": DECLARATION_SEARCH_STATUSES})
    if search_kind == "boe":
        filters = boe_search_filters(request)
        records = (BoeDeclaration.objects
                   .filter(owner=_effective_owner(request))
                   # While its cancellation request waits, a BOE is on Search Cancellation Request (2026-12-18).
                   .exclude(pk__in=BoeCancellationRequest.objects.filter(approved__isnull=True).values("declaration"))
                   .select_related("ucr")
                   .order_by("-created_at"))
        records = filter_boes(records, filters).prefetch_related("amendments")
        records = records.annotate(relevant_date=Coalesce("submitted_at", "created_at"))
        if filters["date_from"]:
            records = records.filter(relevant_date__date__gte=filters["date_from"])
        if filters["date_to"]:
            records = records.filter(relevant_date__date__lte=filters["date_to"])
        from .boe_amendment import search_status

        records = list(records)
        for record in records:
            record.status_code = search_status(record)
        if filters["status"]:
            records = [record for record in records if record.status_code == filters["status"]]
        context.update({
            "records": records,
            "filters": filters,
            "boe_search": True,
            "status_options": DECLARATION_SEARCH_STATUSES,
        })
    context["regime_name"] = CustomsRegime.objects.filter(code=(context.get("filters") or {}).get("regime", "")).values_list("name", flat=True).first() or ""
    return render_student_page(request, "scenarios/declaration_search.html", context)


@simulator_access_required
def single_window_workspace(request):
    """Send live playground users to the first actionable Single Window step."""
    return redirect("single-window-create-ucr")


@simulator_access_required
def single_window_overview(request):
    """Full navigation map used by pre-programmed lessons."""
    return render_student_page(request, "scenarios/single_window_workspace.html")


@simulator_access_required
def single_window_create_ucr(request):
    draft = None
    draft_id = request.GET.get("draft")
    from .demonstration_ucr import demonstration_create_draft, demonstration_save_applies
    from .practice_ucr import practice_create_draft, practice_ucr_applies

    if demonstration_save_applies(request):
        # A bound demonstration browser resolves this screen through its session
        # scope only — the ordinary manager can never see or confirm a row here,
        # and an ordinary draft is not loaded into a recording either (Stage 1B.1).
        draft = demonstration_create_draft(request, draft_id)
    elif practice_ucr_applies(request):
        # A practising browser resolves its own scratch draft through the bound
        # attempt's scope; a submitted scratch id redirects to its detail page,
        # which resolves practice records read-only for their owner.
        draft = practice_create_draft(request, draft_id)
        if draft is None and draft_id and draft_id.isdigit():
            submitted = UcrDeclaration.all_objects.filter(
                pk=int(draft_id), owner=_effective_owner(request), practice_attempt__isnull=False,
            ).first()
            if submitted:
                return redirect("ucr-detail", record_id=submitted.pk)
    elif draft_id and draft_id.isdigit():
        candidate = UcrDeclaration.objects.filter(pk=draft_id, owner=_effective_owner(request), status=UcrDeclaration.Status.DRAFT).first()
        if candidate:
            draft = candidate
        else:
            submitted = UcrDeclaration.objects.filter(pk=draft_id, owner=_effective_owner(request)).first()
            if submitted:
                return redirect("ucr-detail", record_id=submitted.pk)
    return render_student_page(request, "scenarios/ucr_create.html", {
        "initial_ucr": _ucr_record_payload(draft) if draft else None,
        "regime_options": UCR_REGIME_OPTIONS,
    })


@simulator_access_required
def training_service_providers(request):
    if not request.user.is_staff:
        raise PermissionDenied("Provider registration is an advanced administration feature.")
    return redirect("admin:scenarios_trainingserviceprovider_add")


@simulator_access_required
@require_GET
def ucr_service_provider_lookup(request):
    code = request.GET.get("code", "").strip().upper()
    # The account's own service providers first, then those shared with everyone (no accounts).
    mine = TrainingServiceProvider.accounts.through.objects.filter(trainingserviceprovider=OuterRef("pk"), user=request.user)
    anyone = TrainingServiceProvider.accounts.through.objects.filter(trainingserviceprovider=OuterRef("pk"))
    matches = (TrainingServiceProvider.objects.filter(is_active=True).annotate(mine=Exists(mine), shared=~Exists(anyone))
               .filter(Q(mine=True) | Q(shared=True)))
    if code:
        matches = matches.filter(declarant_code__iexact=code)
    provider = matches.annotate(assigned_first=Case(When(mine=True, then=Value(0)), default=Value(1), output_field=IntegerField())).order_by("assigned_first", "declarant_code").first()
    if not provider:
        return JsonResponse({"error": "No service provider is assigned to this simulator account."}, status=404)
    return JsonResponse({"declarant_code": provider.declarant_code, "tin_code": provider.code, "name": provider.name, "country_code": provider.country_code,
                         "address": provider.address, "contact_name": provider.contact_name, "contact_designation": provider.contact_designation,
                         "phone": provider.phone, "email": provider.email, "email_2": provider.email_2})


@simulator_access_required
@require_GET
def ucr_stakeholder_lookup(request):
    code = request.GET.get("code", "").strip().upper()
    if len(code) < 11:
        return JsonResponse({"error": "The code entered is an invalid code.( input at least 11 characters)"}, status=400)
    stakeholder = TrainingStakeholder.objects.select_related("merged_into").filter(code=code).first()
    if stakeholder and stakeholder.merged_into_id:
        stakeholder = stakeholder.merged_into
    results = []
    if stakeholder and stakeholder.is_active:
        labels = dict(TrainingStakeholder.ROLE_CHOICES)
        entries = [(stakeholder.name, stakeholder.address, stakeholder.roles)]
        entries.extend(stakeholder.additional_names.values_list("name", "address", "roles"))
        for name, address, roles in entries:
            role_label = ", ".join(labels.get(role, role) for role in roles)
            results.append({
                "code": stakeholder.code, "name": name,
                "description": f"{name} - ({role_label})" if role_label else name,
                "address": address,
            })
    if not results:
        return JsonResponse({"error": "There is no registered NID/TIN.\nNID/TIN not registered in the Stakeholder System cannot be used.\nPlease contact the system administrator."}, status=404)
    return JsonResponse({"results": results})


UCR_REGIMES = {"EX", "IM", "TN", "TR", "FI", "FO"}
# Mirrors the Create UCR form rules: which party is identified by TIN vs plain name, per regime.
UCR_PARTY_RULES = {
    "EX": ("tin", "name"), "FO": ("tin", "name"),
    "IM": ("name", "tin"), "FI": ("name", "tin"), "TR": ("name", "tin"),
    "TN": ("name", "name"),
}
UCR_PARTY_KIND_LABEL = {"exporter": "Exporter", "importer": "Importer"}
UCR_REGIME_LABELS = {"EX": "Export", "IM": "Import", "TN": "Transhipment", "TR": "Transit", "FI": "Free Zones - Inbound", "FO": "Free Zones - Outbound"}
UCR_REGIME_OPTIONS = [(code, UCR_REGIME_LABELS[code]) for code in ("EX", "IM", "TN", "TR", "FI", "FO")]
UCR_REGIME_FAMILIES = {"IM": ("IM", "FI"), "FI": ("IM", "FI"), "EX": ("EX", "FO"), "FO": ("EX", "FO"), "TN": ("TN",), "TR": ("TR",)}


def _ucr_text(payload, section, key):
    value = payload.get(section, {}).get(key, "")
    return str(value).strip() if value is not None else ""


def _ucr_country(payload, section, key, errors, label):
    code = _ucr_text(payload, section, key).upper()
    if code not in COUNTRY_CODE_SET:
        errors[f"{section}.{key}"] = f"{label}: enter a known two-letter country code, or use the search button to pick one."
    return code


def _parse_ucr_payload(request):
    """Validate the Create UCR form payload; returns (payload, errors) with errors keyed 'section.field'."""
    try:
        raw = request.POST.get("payload") if request.content_type and request.content_type.startswith("multipart/form-data") else request.body.decode("utf-8")
        payload = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError, TypeError):
        return None, {"__all__": "The request body is not valid JSON."}
    if not isinstance(payload, dict):
        return None, {"__all__": "The request body must be a JSON object."}

    errors = {}
    regime = str(payload.get("regime", "")).strip().upper()
    if regime not in UCR_REGIMES:
        errors["regime"] = "Select a regime type."

    provider = {}
    if payload.get("show_provider", True):
        provider = {
            "declarant_code": _ucr_text(payload, "provider", "declarant_code"),
            "code": _ucr_text(payload, "provider", "code"),
            "name": _ucr_text(payload, "provider", "name"),
            "country": _ucr_country(payload, "provider", "country", errors, "Service provider country"),
            "address": _ucr_text(payload, "provider", "address"),
            "contact": _ucr_text(payload, "provider", "contact"),
            "phone": _ucr_text(payload, "provider", "phone"),
            "email": _ucr_text(payload, "provider", "email"),
            "email_2": _ucr_text(payload, "provider", "email_2"),
        }
        if not provider["address"]:
            errors["provider.address"] = "Service provider address is required."
        if not provider["contact"]:
            errors["provider.contact"] = "Service provider contact name is required."
        if not provider["phone"]:
            errors["provider.phone"] = "Service provider telephone number is required."
        for key in ("email", "email_2"):
            if provider[key]:
                try:
                    validate_email(provider[key])
                except ValidationError:
                    errors[f"provider.{key}"] = "Enter a valid approved email address."
            elif key == "email":
                errors["provider.email"] = "Approved email address 1 is required."

    parties = {}
    for role in ("exporter", "importer"):
        kind = UCR_PARTY_RULES.get(regime, ("name", "name"))[0 if role == "exporter" else 1]
        label = UCR_PARTY_KIND_LABEL[role]
        party = {
            "identity": _ucr_text(payload, role, "identity"),
            "name": _ucr_text(payload, role, "name"),
            "country": _ucr_country(payload, role, "country", errors, f"{label} country"),
            "address": _ucr_text(payload, role, "address"),
            "phone": _ucr_text(payload, role, "phone"),
            "fax": _ucr_text(payload, role, "fax"),
            "contact": _ucr_text(payload, role, "contact"),
            "contact_no": _ucr_text(payload, role, "contact_no"),
            "designation": _ucr_text(payload, role, "designation"),
        }
        if kind == "tin":
            if len(party["identity"]) < 11:
                errors[f"{role}.identity"] = f"{label}: enter the TIN / NID (11 characters or more) and search it."
            if not party["name"]:
                errors[f"{role}.name"] = f"{label} name is required."
        elif not party["name"]:
            errors[f"{role}.name"] = f"{label} name is required."
        for key, text in (("address", "address"), ("phone", "telephone number"), ("contact", "contact person"), ("contact_no", "contact number"), ("designation", "contact designation")):
            if not party[key]:
                errors[f"{role}.{key}"] = f"{label} {text} is required."
        parties[role] = party

    mode = _ucr_text(payload, "consignment", "mode")
    if not mode or mode.split(",")[0].strip() not in {"10", "30", "40"}:
        errors["consignment.mode"] = "Select a transport mode."
    goods = _ucr_text(payload, "consignment", "goods")
    if not goods:
        errors["consignment.goods"] = "General goods description is required."
    origin = _ucr_country(payload, "consignment", "origin", errors, "Country of origin")
    destination = _ucr_country(payload, "consignment", "destination", errors, "Country of destination")

    documents = []
    if isinstance(payload.get("documents"), list):
        for entry in payload["documents"][:50]:
            if not isinstance(entry, dict):
                continue
            documents.append({
                "code": str(entry.get("code", "")).strip()[:24],
                "name": str(entry.get("name", "")).strip()[:180],
                "reference": str(entry.get("reference", "")).strip()[:100],
            })
    documents = [entry for entry in documents if entry["code"] or entry["reference"]]
    # An eDocument row with a document code must also carry its Reference No.
    if any(entry["code"] and not entry["reference"] for entry in documents):
        errors["documents"] = "Each eDocument needs a Reference No."

    if errors:
        return None, errors
    raw_draft_id = payload.get("draft_id")
    return {
        "draft_id": int(raw_draft_id) if isinstance(raw_draft_id, (int, str)) and str(raw_draft_id).isdigit() else None,
        "regime": regime,
        "show_provider": bool(payload.get("show_provider", True)),
        "provider": provider,
        "exporter": parties["exporter"],
        "importer": parties["importer"],
        "goods": goods,
        "origin": origin,
        "destination": destination,
        "mode": mode,
        "user_reference": _ucr_text(payload, "consignment", "reference")[:100],
        "ucr_email": _ucr_text(payload, "consignment", "email"),
        "documents": documents,
    }, {}


def _apply_ucr_payload(record, payload):
    record.regime = payload["regime"]
    record.show_provider = payload["show_provider"]
    provider = payload["provider"]
    record.declarant_code = provider["declarant_code"]
    record.provider_code = provider["code"]
    record.provider_name = provider["name"]
    record.provider_country = provider["country"]
    record.provider_address = provider["address"]
    record.provider_contact = provider["contact"]
    record.provider_phone = provider["phone"]
    record.provider_email = provider["email"]
    record.provider_email_2 = provider["email_2"]
    for role in ("exporter", "importer"):
        party = payload[role]
        for key in ("identity", "name", "country", "address", "phone", "fax", "contact", "contact_no", "designation"):
            setattr(record, f"{role}_{key}", party[key])
    record.goods_description = payload["goods"]
    record.origin_country = payload["origin"]
    record.destination_country = payload["destination"]
    record.transport_mode = payload["mode"]
    record.user_reference = payload["user_reference"]
    record.ucr_email = payload["ucr_email"]
    record.documents = payload["documents"]


def _open_ucr_draft(user):
    return UcrDeclaration.objects.filter(owner=user, status=UcrDeclaration.Status.DRAFT).order_by("-updated_at").first()


#: Magic bytes expected for each accepted attachment extension, so a file
#: renamed to .png cannot carry script or HTML content into the simulator
#: (audit SEC-07). .doc is the OLE2 compound-document header, .docx a zip.
UPLOAD_CONTENT_SIGNATURES = {
    ".pdf": (b"%PDF-",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".doc": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",),
    ".docx": (b"PK\x03\x04",),
}


def _content_matches_extension(uploaded):
    """True when the uploaded file's leading bytes fit its own extension."""
    signatures = UPLOAD_CONTENT_SIGNATURES.get(os.path.splitext(uploaded.name.lower())[1])
    if signatures is None:
        return False
    head = uploaded.read(len(max(signatures, key=len)))
    uploaded.seek(0)
    return any(head.startswith(signature) for signature in signatures)


def upload_is_allowed(uploaded):
    """A PDF, image or Word file under 10 MB whose content fits its name."""
    allowed = (".pdf", ".png", ".jpg", ".jpeg", ".doc", ".docx")
    return uploaded.size <= 10 * 1024 * 1024 and uploaded.name.lower().endswith(allowed) and _content_matches_extension(uploaded)


def _validate_ucr_attachments(documents, request):
    for key, uploaded in request.FILES.items():
        if not key.startswith("file_") or not key[5:].isdigit():
            continue
        index = int(key[5:])
        if index >= len(documents) or not upload_is_allowed(uploaded):
            raise ValidationError("Each attachment needs a document row and must be a PDF, image, or Word file under 10 MB.")


def _save_ucr_attachments(record, request):
    for key, uploaded in request.FILES.items():
        if not key.startswith("file_") or not key[5:].isdigit():
            continue
        index = int(key[5:])
        UcrDocumentAttachment.objects.create(ucr=record, row_index=index, file=uploaded, original_name=uploaded.name[:255])


def _requested_ucr_draft(request, payload):
    """Resolve the draft a save/submit applies to; a learner may hold several drafts at once."""
    draft_id = payload.get("draft_id") if payload else None
    if draft_id is None or not str(draft_id).isdigit():
        return None, None
    record = UcrDeclaration.objects.filter(pk=draft_id, owner=request.user).first()
    if record is None and _addressed_demonstration_draft(request, draft_id):
        # The address names a record the ordinary surface must never write. Refused
        # rather than ignored: falling through would answer a demonstration id by
        # creating an ordinary draft, which is exactly the substitution the
        # demonstration scope exists to prevent.
        return None, JsonResponse(
            {"error": "This declaration is not available for this operation.", "code": "record_out_of_scope"},
            status=403,
        )
    if record and record.reference_state in UcrDeclaration.IMMUTABLE_REFERENCE_STATES:
        # Stage R4-A: an approved or retired instructor reference is frozen for
        # every supported write, including its own owner's.
        return None, JsonResponse(
            {"error": "This UCR is an approved or retired instructor reference and cannot be modified.", "code": "reference_immutable"},
            status=403,
        )
    if record and record.status != UcrDeclaration.Status.DRAFT:
        return None, JsonResponse({"error": "This UCR has already been submitted."}, status=400)
    return record, None


def _addressed_demonstration_draft(request, draft_id):
    """Whether ``draft_id`` names a demonstration record this request owns.

    Ownership is part of the question: a demonstration record belonging to someone
    else is answered exactly like an unknown id, so the refusal can never confirm
    that another user's row exists.
    """
    return UcrDeclaration.all_objects.filter(
        pk=draft_id, owner=request.user, demonstration_session__isnull=False
    ).exists()


@simulator_access_required
@require_POST
def ucr_save_declaration(request):
    """Save creates or updates the addressed draft and shows its TEMPUCR reference.

    A browser holding a server-side demonstration binding saves into that
    demonstration instead — the scoped service re-derives every authorization
    itself and never falls back to an ordinary write (Stage 1B)."""
    blocked = _review_json_guard(request)
    if blocked:
        return blocked
    from .demonstration_ucr import demonstration_save_applies, save_demonstration_ucr

    if demonstration_save_applies(request):
        return save_demonstration_ucr(request)
    from .practice_ucr import practice_ucr_applies, save_practice_ucr

    if practice_ucr_applies(request):
        # A practising browser saves into its lesson's scratch scope — the
        # record is verified against the practice attempt and discarded when
        # the run completes; it never becomes an ordinary learner record.
        return save_practice_ucr(request)
    payload, errors = _parse_ucr_payload(request)
    if errors:
        return JsonResponse({"errors": errors}, status=400)
    try:
        _validate_ucr_attachments(payload["documents"], request)
    except ValidationError as error:
        return JsonResponse({"error": error.messages[0]}, status=400)
    record, error_response = _requested_ucr_draft(request, payload)
    if error_response:
        return error_response
    record = record or UcrDeclaration(owner=request.user)
    _apply_ucr_payload(record, payload)
    if not record.temp_no:
        record.temp_no = allocate_ucr_number(UcrDeclaration.TEMP_PREFIX)
    record.save()
    _save_ucr_attachments(record, request)
    return JsonResponse({"id": record.pk, "temp_no": record.temp_no, "status": record.status,
                         "attachments": _ucr_attachment_payload(record)})


@simulator_access_required
@require_POST
def ucr_submit_declaration(request):
    """Submit closes the addressed draft and issues the final KGHTESTUCR… number.

    A browser holding a server-side demonstration binding submits into that
    demonstration instead — the scoped service re-derives every authorization
    itself and never falls back to an ordinary write (Import-UCR foundation)."""
    blocked = _review_json_guard(request)
    if blocked:
        return blocked
    from .demonstration_ucr import demonstration_submit_applies, submit_demonstration_ucr

    if demonstration_submit_applies(request):
        return submit_demonstration_ucr(request)
    from .practice_ucr import practice_ucr_applies, submit_practice_ucr

    if practice_ucr_applies(request):
        return submit_practice_ucr(request)
    payload, errors = _parse_ucr_payload(request)
    if errors:
        return JsonResponse({"errors": errors}, status=400)
    try:
        _validate_ucr_attachments(payload["documents"], request)
    except ValidationError as error:
        return JsonResponse({"error": error.messages[0]}, status=400)
    record, error_response = _requested_ucr_draft(request, payload)
    if error_response:
        return error_response
    if record is None:
        return JsonResponse({"error": "Save the UCR as a draft before submitting it."}, status=400)
    _apply_ucr_payload(record, payload)
    record.ucr_no = allocate_ucr_number(UcrDeclaration.UCR_PREFIX)
    record.status = UcrDeclaration.Status.SUBMITTED
    record.submitted_at = timezone.now()
    record.save()
    _save_ucr_attachments(record, request)
    return JsonResponse({"id": record.pk, "temp_no": record.temp_no, "ucr_no": record.ucr_no, "status": record.status,
                         "detail_url": reverse("ucr-detail", args=(record.pk,)),
                         "attachments": _ucr_attachment_payload(record)})


def _ucr_search_queryset(request, demonstration_session=None):
    """Owner's UCRs filtered by the Search UCR criteria; text fields match exactly, not partially.

    A recording's UCRs are invisible to the ordinary manager. In the
    demonstration studio (``demonstration_session`` given) every UCR from the
    instructor's recordings joins the pool, so Search UCR and the application
    pickers reach them and earlier work can be continued; outside the studio
    no recording UCR is ever listed.
    """
    purge_expired_ucr_drafts()
    query = request.GET
    owner = _effective_owner(request)
    records = UcrDeclaration.objects.filter(owner=owner)
    if demonstration_session is not None:
        records = records | UcrDeclaration.all_objects.filter(
            owner=owner, demonstration_session__isnull=False,
        )
    records = records.order_by("-created_at")
    searched = False
    if query.get("number", "").strip():
        number = query["number"].strip()
        records = records.filter(Q(temp_no__iexact=number) | Q(ucr_no__iexact=number))
        searched = True
    if query.get("regime"):
        records = records.filter(regime=query["regime"])
        searched = True
    if query.get("exporter", "").strip():
        term = query["exporter"].strip()
        records = records.filter(Q(exporter_identity__iexact=term) | Q(exporter_name__iexact=term))
        searched = True
    if query.get("importer", "").strip():
        term = query["importer"].strip()
        records = records.filter(Q(importer_identity__iexact=term) | Q(importer_name__iexact=term))
        searched = True
    if query.get("reference", "").strip():
        records = records.filter(user_reference__iexact=query["reference"].strip())
        searched = True
    if query.get("status") in (UcrDeclaration.Status.DRAFT, UcrDeclaration.Status.SUBMITTED):
        records = records.filter(status=query["status"])
        searched = True
    for key, lookup in (("date_from", "created_at__date__gte"), ("date_to", "created_at__date__lte")):
        try:
            if query.get(key):
                records = records.filter(**{lookup: date.fromisoformat(query[key])})
                searched = True
        except ValueError:
            pass
    return records, searched


@simulator_access_required
def single_window_transfer_ucr(request):
    """Transfer UCR: search form and list (no transfers exist between practice accounts yet)."""
    return render_student_page(request, "scenarios/single_window_transfer_ucr.html", {
        "status_options": SINGLE_WINDOW_REFERENCE_PAGES["transfer-ucr"]["status_options"],
    })


@simulator_access_required
def single_window_received_ucr(request):
    """Received UCR: search form and list (no transfers exist between practice accounts yet)."""
    return render_student_page(request, "scenarios/single_window_received_ucr.html")


@simulator_access_required
def single_window_search_ucr(request):
    # In the demonstration studio, the UCRs from the instructor's recordings are
    # listed too, so earlier work can be picked up; outside they stay hidden.
    records, searched = _ucr_search_queryset(request, demonstration_session=_studio_session(request))
    # Nothing is listed until the learner enters at least one search criterion.
    return render_student_page(request, "scenarios/single_window_search_ucr.html", {
        "records": records[:200] if searched else UcrDeclaration.objects.none(),
        "searched": searched,
        "filters": request.GET,
        "review_mode": _review_target(request) is not None,
        # Clone and Amend act on a recording's own UCRs in the studio, and on ordinary ones outside it.
        "in_studio": _studio_session(request) is not None,
    })


def _studio_session(request):
    """The live recording this browser is bound to, or ``None``."""
    from hybrid import demonstrations

    if _review_target(request) is not None or not demonstrations.recording_enabled():
        return None
    return demonstrations.resolve_bound_session(request)


@simulator_access_required
@require_GET
def ucr_reference_search(request):
    """JSON picker for forms that reference an issued UCR (e.g. Preparation Application)."""
    query = request.GET.copy()
    for key in ("status", "date_from", "date_to", "reference"):
        query.pop(key, None)
    request.GET = query
    # Like Search UCR: recording UCRs in the studio, none outside (2026-12-09).
    records, searched = _ucr_search_queryset(request, demonstration_session=_studio_session(request))

    def party_display(identity, name):
        if identity and name and identity != name:
            return f"{identity}, {name}"
        return name or identity

    # Consistent with Search UCR: nothing is returned until a criterion is entered.
    paginator = Paginator(records, 10)
    page_obj = paginator.get_page(request.GET.get("page") or 1)
    results = [
        {
            "ucr_no": record.ucr_no or record.temp_no,
            "regime": UCR_REGIME_LABELS.get(record.regime, record.regime),
            "exporter": party_display(record.exporter_identity, record.exporter_name),
            "importer": party_display(record.importer_identity, record.importer_name),
        }
        for record in (page_obj.object_list if searched else [])
        if record.ucr_no
    ]
    return JsonResponse({
        "results": results,
        "total": paginator.count if searched else 0,
        "page": page_obj.number,
        "page_count": paginator.num_pages,
    })


def _ucr_attachment_payload(record):
    """First saved attachment per document row so the form can show file names as links."""
    first_by_row = {}
    for attachment in record.attachments.all():
        first_by_row.setdefault(attachment.row_index, attachment)
    return [
        {"row_index": row_index, "name": attachment.original_name, "url": reverse("ucr-attachment", args=(attachment.pk,))}
        for row_index, attachment in sorted(first_by_row.items())
    ]


def _ucr_record_payload(record):
    if record is None:
        return None
    def party(role):
        return {key: getattr(record, f"{role}_{key}") for key in
                ("identity", "name", "country", "address", "phone", "fax", "contact", "contact_no", "designation")}
    return {
        "temp_no": record.temp_no, "regime": record.regime, "show_provider": record.show_provider,
        "provider": {"declarant_code": record.declarant_code, "code": record.provider_code, "name": record.provider_name,
                     "country": record.provider_country, "address": record.provider_address, "contact": record.provider_contact,
                     "phone": record.provider_phone, "email": record.provider_email, "email_2": record.provider_email_2},
        "exporter": party("exporter"), "importer": party("importer"),
        "consignment": {"goods": record.goods_description, "origin": record.origin_country,
                        "destination": record.destination_country, "mode": record.transport_mode,
                        "reference": record.user_reference, "email": record.ucr_email},
        "documents": record.documents,
        "attachments": _ucr_attachment_payload(record),
    }


COUNTRY_DISPLAY_NAMES = dict(COUNTRY_CODES)


def _country_display(code):
    code = (code or "").strip().upper()
    return f"{code}, {COUNTRY_DISPLAY_NAMES.get(code, '')}" if code else ""


def _party_value(identity, name):
    identity, name = (identity or "").strip(), (name or "").strip()
    if identity and name and identity != name:
        return f"{identity}, {name}"
    return name or identity


def _country_parts(code):
    """Raw code plus display name so the shared form partial can prefill both country inputs."""
    code = (code or "").strip().upper()
    return {"code": code, "name": COUNTRY_DISPLAY_NAMES.get(code, "")}


def _party_form_values(record, role):
    """Create-form field values for a party: TIN regimes fill identity + name, name regimes only the name input."""
    kind = UCR_PARTY_RULES.get(record.regime, ("name", "name"))[0 if role == "exporter" else 1]
    identity, name = getattr(record, f"{role}_identity") or "", getattr(record, f"{role}_name") or ""
    if kind == "tin":
        return {"tin": True, "identity": identity, "name": name}
    return {"tin": False, "identity": name or identity, "name": ""}


def _ucr_form_context(record):
    """Shared context for the create-form-shaped View and Amend pages."""
    from .country_codes import COUNTRY_CODES

    attachments_by_row = {}
    for attachment in record.attachments.all():
        attachments_by_row.setdefault(attachment.row_index, []).append(attachment)
    document_rows = [
        {"number": index + 1, "document": document, "attachments": attachments_by_row.get(index, [])}
        for index, document in enumerate(record.documents)
    ]
    submitted_mda_rows = []
    if record.status == UcrDeclaration.Status.SUBMITTED:
        submitted_mdas = (MdaConsignmentRequest.objects
                          .filter(consignment_application__ucr=record)
                          .exclude(status=MdaStatus.DRAFT)
                          .select_related("mda", "application")
                          .order_by("created_at"))
        attached_references = {str(doc.get("reference", "")) for doc in (record.documents or [])}
        for mda_request in submitted_mdas:
            if mda_request.application_no in attached_references:
                continue  # already attached as a generated document row
            submitted_mda_rows.append({
                "type": f"{mda_request.mda.code}, {mda_request.application.name}",
                "reference": mda_request.application_no,
                "registered": timezone.localtime(mda_request.submitted_at or mda_request.created_at).strftime("%d/%m/%Y %H:%M"),
            })
    values = {
        "ucr_no": record.ucr_no or record.temp_no,
        "regime": f"{record.regime}, {UCR_REGIME_LABELS.get(record.regime, record.regime)}",
        "declarant_code": record.declarant_code,
        "provider_code": _party_value(record.provider_code, record.provider_name),
        "provider_country": _country_display(record.provider_country),
        "exporter_party": _party_value(record.exporter_identity, record.exporter_name),
        "exporter_country": _country_display(record.exporter_country),
        "importer_party": _party_value(record.importer_identity, record.importer_name),
        "importer_country": _country_display(record.importer_country),
        "origin_country": _country_display(record.origin_country),
        "destination_country": _country_display(record.destination_country),
    }
    return {
        "record": record,
        "values": values,
        "form": {
            "provider_country": _country_parts(record.provider_country),
            "exporter_country": _country_parts(record.exporter_country),
            "importer_country": _country_parts(record.importer_country),
            "exporter": _party_form_values(record, "exporter"),
            "importer": _party_form_values(record, "importer"),
            "origin": _country_parts(record.origin_country),
            "destination": _country_parts(record.destination_country),
        },
        "country_names": dict(COUNTRY_CODES),
        "regime_labels": UCR_REGIME_LABELS,
        "regime_family_choices": [(code, UCR_REGIME_LABELS.get(code, code)) for code in UCR_REGIME_FAMILIES.get(record.regime, (record.regime,))],
        "document_rows": document_rows,
        "mda_rows": submitted_mda_rows,
    }


@simulator_access_required
@require_GET
def ucr_detail(request, record_id):
    owner = _effective_owner(request)
    record = UcrDeclaration.objects.select_related("source_ucr").filter(pk=record_id, owner=owner).first()
    if record is None:
        # Read-only fallbacks: an instructor's own demonstration record — including
        # a submitted one, which is where a demonstration submit redirects — is
        # invisible to the ordinary manager. The same is true of a learner's own
        # practice-run scratch record, which is where a practice submit redirects.
        # Both scopes are owner-checked and never writable from here; another
        # user's or an unknown id still 404s exactly as before.
        record = UcrDeclaration.all_objects.select_related("source_ucr").filter(
            pk=record_id, owner=owner, demonstration_session__isnull=False
        ).first()
    if record is None:
        record = UcrDeclaration.all_objects.select_related("source_ucr").filter(
            pk=record_id, owner=owner, practice_attempt__isnull=False
        ).first()
    if record is None:
        raise Http404("No UCR declaration found.")
    context = _ucr_form_context(record)
    context["regime_options"] = UCR_REGIME_OPTIONS
    context["review_mode"] = _review_target(request) is not None
    return render_student_page(request, "scenarios/ucr_detail.html", context)


@simulator_access_required
@require_GET
def ucr_attachment(request, attachment_id):
    # The join to ``ucr`` is where an ordinary surface would otherwise reach a
    # demonstration record's file: the manager filters the starting model, not a
    # related path, so the scope is named here.
    attachment = get_object_or_404(
        UcrDocumentAttachment.objects.select_related("ucr"),
        pk=attachment_id,
        ucr__owner=_effective_owner(request),
        ucr__demonstration_session__isnull=True,
    )
    return FileResponse(attachment.file.open("rb"), filename=attachment.original_name)


def _copy_ucr_fields(draft, source):
    """Copy every detail except the eDocuments, as an ICUMS clone does (2026-12-11)."""
    excluded = {"id", "owner", "temp_no", "ucr_no", "status", "created_at", "updated_at", "submitted_at", "source_ucr", "derivation", "documents",
                # Whose record it is stays with the source: a copy is not a reference or a scratch record.
                "demonstration_session", "practice_attempt", "reference_state", "reference_source_session"}
    for field in UcrDeclaration._meta.concrete_fields:
        if field.name not in excluded:
            setattr(draft, field.attname, getattr(source, field.attname))
    draft.documents = []


@simulator_access_required
@require_POST
@recorded_action("ucr-clone", back="single-window-search-ucr")
def ucr_clone(request, record_id):
    """Clone copies every detail of the source except its eDocuments into a fresh TEMPUCR draft; cloning is unlimited."""
    blocked = _review_form_guard(request)
    if blocked:
        return blocked
    source = get_object_or_404(own_records(request, UcrDeclaration), pk=record_id)
    session = recording_session(request)
    draft = UcrDeclaration(owner=request.user, demonstration_session=session)
    _copy_ucr_fields(draft, source)
    draft.temp_no = allocate_ucr_number(UcrDeclaration.DEMO_TEMP_PREFIX if session else UcrDeclaration.TEMP_PREFIX)
    draft.source_ucr = source
    draft.derivation = "clone"
    draft.save()
    record_action(request, "ucr", draft, "ucr.cloned", created=True, result_status="saved", regime_code=draft.regime)
    messages.success(request, f"Cloned as draft {draft.temp_no}. Finish and submit it whenever you are ready.")
    return redirect(f"{reverse('single-window-create-ucr')}?draft={draft.pk}")


@simulator_access_required
@recorded_action("ucr-amend", back="single-window-search-ucr")
def ucr_amend(request, record_id):
    """Amend keeps the UCR read-only except for the regime and eDocuments; submitting issues a new linked number."""
    blocked = _review_form_guard(request)
    if blocked:
        return blocked
    source = get_object_or_404(own_records(request, UcrDeclaration).select_related("source_ucr"), pk=record_id)
    if source.reference_state in UcrDeclaration.IMMUTABLE_REFERENCE_STATES:
        # Stage R4-A: an amendment back-writes the source's regime and
        # documents, which an approved or retired reference forbids.
        messages.error(request, "This UCR is an approved or retired instructor reference and cannot be amended.")
        return redirect("ucr-detail", record_id=record_id)
    if source.status != UcrDeclaration.Status.SUBMITTED:
        messages.error(request, "Submit the original UCR before creating an amendment.")
        return redirect("ucr-detail", record_id=record_id)

    if request.method == "GET":
        context = _ucr_form_context(source)
        # Amendments may only move the regime within its own family, so only offer those options.
        context["regime_options"] = context["regime_family_choices"]
        context["review_mode"] = _review_target(request) is not None
        return render_student_page(request, "scenarios/ucr_amend.html", context)

    regime = request.POST.get("regime", "").strip().upper()
    family = UCR_REGIME_FAMILIES.get(source.regime, (source.regime,))
    if regime not in family:
        messages.error(request, "The regime can only move within its own family (e.g. IM with FI, or EX with FO).")
        return redirect("ucr-amend", record_id=record_id)
    new_documents = []
    try:
        posted = json.loads(request.POST.get("new_documents", "[]"))
        if isinstance(posted, list):
            new_documents = [
                {"code": str(entry.get("code", ""))[:24].strip(), "name": str(entry.get("name", ""))[:180].strip(),
                 "reference": str(entry.get("reference", ""))[:100].strip()}
                for entry in posted[:50] if isinstance(entry, dict)
            ]
    except json.JSONDecodeError:
        pass
    new_documents = [entry for entry in new_documents if entry["code"] or entry["reference"]]
    # Amendment eDocuments follow the same rule: a code always needs its Reference No.
    if any(entry["code"] and not entry["reference"] for entry in new_documents):
        messages.error(request, "Each eDocument needs a Reference No.")
        return redirect("ucr-amend", record_id=record_id)

    allowed_extensions = {".pdf", ".png", ".jpg", ".jpeg", ".doc", ".docx"}
    uploads = [(key, file) for key, file in request.FILES.items() if key.startswith("file_") and key[5:].isdigit()]
    for key, uploaded in uploads:
        if (
            uploaded.size > 10 * 1024 * 1024
            or not any(uploaded.name.lower().endswith(ext) for ext in allowed_extensions)
            or not _content_matches_extension(uploaded)
        ):
            messages.error(request, "Attachments must be PDF, image, or Word files under 10 MB.")
            return redirect("ucr-amend", record_id=record_id)

    source.regime = regime
    source.documents = source.documents + new_documents
    source.save()
    base_index = len(source.documents) - len(new_documents)
    for key, uploaded in uploads:
        UcrDocumentAttachment.objects.create(ucr=source, row_index=base_index + int(key[5:]), file=uploaded, original_name=uploaded.name[:255])
    record_action(request, "ucr", source, "ucr.amended", regime_code=source.regime)
    messages.success(request, f"Amendment submitted. {source.ucr_no} has been updated.")
    return redirect("ucr-detail", record_id=source.pk)


APPLICATION_PARTY_FIELDS = ("name", "physical_country", "physical_address", "postal_country", "tel", "fax", "email", "postal_address", "mda_ref", "sector", "warehouse")
APPLICATION_DECIMAL_FIELDS = ("exchange_rate", "fob_fcy", "fob_ncy", "freight_fcy", "freight_ncy", "insurance_fcy", "insurance_ncy",
                             "other_costs_fcy", "other_costs_ncy", "customs_value_fcy", "customs_value_ncy")
MODE_OF_PAYMENT_OPTIONS = [
    ("01", "01, Cash Payment"), ("02", "02, Telegraphic Transfer"),
    ("03", "03, Money Orders"), ("04", "04, Bill of Exchange"),
    ("05", "05, Promissory Notes"), ("06", "06, Cheque"),
    ("07", "07, Bank Draft"), ("08", "08, Letter of Credit"),
]
APPLICATION_DELIVERY_TERMS = {"CFR", "CIF", "CIP", "CPT", "DAF", "DAP", "DDP", "DAT", "DDU", "DEQ", "DES", "EXW", "FAS", "FCA", "FOB", "ZZZ"}


def _application_initial_from_ucr(ucr):
    """Prefill a new Consignment Document from its issued UCR (dotted party keys match the form fields)."""
    exporter_name = ucr.exporter_identity and ucr.exporter_name and ucr.exporter_identity != ucr.exporter_name and f"{ucr.exporter_identity}, {ucr.exporter_name}" or (ucr.exporter_name or ucr.exporter_identity or "")
    importer_code = ucr.importer_identity and ucr.importer_name and ucr.importer_identity != ucr.importer_name and f"{ucr.importer_identity}, {ucr.importer_name}" or (ucr.importer_name or ucr.importer_identity or "")
    return {
        "reference_info": ucr.user_reference,
        "exporter.name": exporter_name, "exporter.physical_country": ucr.exporter_country,
        "exporter.physical_address": ucr.exporter_address, "exporter.postal_country": ucr.exporter_country,
        "exporter.tel": ucr.exporter_phone, "exporter.fax": ucr.exporter_fax,
        "exporter.postal_address": ucr.exporter_address,
        "consignor_same": False,
        "importer.code": importer_code,
        "importer.physical_country": ucr.importer_country, "importer.physical_address": ucr.importer_address,
        "importer.postal_country": ucr.importer_country, "importer.tel": ucr.importer_phone,
        "importer.fax": ucr.importer_fax, "importer.postal_address": ucr.importer_address,
        "consignee_same": False,
        "goods_description": ucr.goods_description,
        "means_of_transport": ucr.transport_mode, "items": [],
    }


def _initial_to_model_fields(initial):
    """Map the dotted prefill keys (exporter.name, importer.code, ...) to the
    ConsignmentApplication model columns so a draft can be created from the UCR data."""
    mapped = {}
    for key, value in (initial or {}).items():
        if key in ("consignor_same", "consignee_same"):
            mapped[key] = bool(value)
        elif "." in key:
            role, field = key.split(".", 1)
            if field == "name" and role in ("importer", "consignee"):
                mapped[f"{role}_code"] = value
            elif hasattr(ConsignmentApplication, f"{role}_{field}"):
                mapped[f"{role}_{field}"] = value
        elif hasattr(ConsignmentApplication, key):
            mapped[key] = value
    return mapped


def _application_record_payload(record):
    payload = {}
    for role in ("exporter", "consignor", "importer", "consignee"):
        if role in ("consignor", "consignee"):
            payload[f"{role}_same"] = getattr(record, f"{role}_same")
        for key in APPLICATION_PARTY_FIELDS:
            if key == "name" and role in ("importer", "consignee"):
                payload[f"{role}.code"] = getattr(record, f"{role}_code")
            else:
                payload[f"{role}.{key}"] = getattr(record, f"{role}_{key}")
    for field in ("reference_info", "means_of_transport", "vessel_name", "voyage_no", "shipment_date", "carrier", "manifest_no", "bl_awb_no", "marks_numbers",
                  "port_arrival", "port_departure", "customs_office", "freight_station", "inland_transport_co", "inland_transport_ref",
                  "cargo_type", "containers_up_to_20", "containers_30_plus", "delivery_term", "currency", "exchange_rate",
                  "fob_fcy", "fob_ncy", "freight_fcy", "freight_ncy", "insurance_fcy", "insurance_ncy",
                  "other_costs_fcy", "other_costs_ncy", "customs_value_fcy", "customs_value_ncy", "items"):
        payload[field] = getattr(record, field)
    ucr = record.ucr
    payload["exporter.name"] = ucr.exporter_identity and ucr.exporter_name and ucr.exporter_identity != ucr.exporter_name and f"{ucr.exporter_identity}, {ucr.exporter_name}" or (ucr.exporter_name or ucr.exporter_identity or payload["exporter.name"])
    payload["importer.code"] = ucr.importer_identity and ucr.importer_name and ucr.importer_identity != ucr.importer_name and f"{ucr.importer_identity}, {ucr.importer_name}" or (ucr.importer_name or ucr.importer_identity or payload["importer.code"])
    return payload


@simulator_access_required
def consignment_application_create(request):
    """Create or resume the Consignment Document application built on an issued UCR."""
    refresh_if_due()
    owner = _effective_owner(request)
    application = None
    app_id = request.GET.get("app", "")
    if app_id.isdigit():
        application = ConsignmentApplication.objects.filter(pk=app_id, owner=owner).first()
        if application is None:
            # Read-only fallback: an instructor's own demonstration-scoped
            # application is invisible to the ordinary manager, and a recording
            # resumes it by id after a save. Owner-checked, so nobody else's
            # demonstration record can be reached here.
            application = ConsignmentApplication.all_objects.filter(
                pk=app_id, owner=owner, demonstration_session__isnull=False,
            ).first()
    ucr = application.ucr if application else None
    if ucr is None:
        ucr_no = request.GET.get("ucr", "").strip()
        ucr = UcrDeclaration.objects.filter(owner=owner, ucr_no__iexact=ucr_no, status=UcrDeclaration.Status.SUBMITTED).first() if ucr_no else None
        if ucr is None and ucr_no:
            # Demonstration scope: the UCR a recording submitted carries a
            # demonstration_session, so the ordinary manager cannot see it.
            ucr = UcrDeclaration.all_objects.filter(
                owner=owner, ucr_no__iexact=ucr_no,
                status=UcrDeclaration.Status.SUBMITTED, demonstration_session__isnull=False,
            ).first()
        if ucr is None:
            messages.error(request, "Choose an issued UCR number before creating an application form.")
            return redirect("single-window-create-preparation-application")
        if application is None:
            application = ConsignmentApplication.objects.filter(owner=owner, ucr=ucr, status=ConsignmentApplication.Status.DRAFT).first()
            if application is None:
                application = ConsignmentApplication.all_objects.filter(
                    owner=owner, ucr=ucr, status=ConsignmentApplication.Status.DRAFT,
                    demonstration_session__isnull=False,
                ).first()
    initial = _application_record_payload(application) if application else _application_initial_from_ucr(ucr)
    if initial.get("shipment_date"):
        initial["shipment_date"] = initial["shipment_date"].isoformat()
    for field in APPLICATION_DECIMAL_FIELDS:
        if initial.get(field) is not None:
            initial[field] = str(initial[field])
    mda_requests = [{
        "id": record.pk,
        "mda": record.mda.code,
        "application": f"{record.application.code}, {record.application.name}",
        "process": f"{record.process.code}, {record.process.name}",
        "application_no": record.application_no,
        "created_at": timezone.localtime(record.created_at).strftime("%d/%m/%Y %H:%M:%S"),
        "status": record.get_status_display(),
        "url": reverse("mda-consignment-application", args=(record.pk,)),
    } for record in application.mda_requests.select_related("mda", "application", "process") ] if application else []
    return render_student_page(request, "scenarios/consignment_application.html", {
        "vehicle_fields": vehicle.layout(),
        "currency_items": [[code, CURRENCY_NAMES[code], rate] for code, rate in rates_for(initial.get("currency"), initial.get("exchange_rate")).items()],
        "application": application,
        "ucr": ucr,
        "initial": initial,
        "mda_requests": mda_requests,
        "hs_mda_rules": [{"prefix": prefix, "mda": mda} for prefix, mda, _ in HS_ANNEXED_REQUIREMENTS],
        "approval_parties": [],
        "mda_mode": False,
        "display_application_no": application.application_no if application else "Generated after save",
        "application_type_text": "CD, Consignment Document",
        "read_only": bool(application and application.status == ConsignmentApplication.Status.SUBMITTED) or _review_target(request) is not None,
        "exporter_party_label": "Code" if UCR_PARTY_RULES.get(ucr.regime, ("name", "name"))[0] == "tin" else "Name",
        "importer_party_label": "Code" if UCR_PARTY_RULES.get(ucr.regime, ("name", "name"))[1] == "tin" else "Name",
    })


def _flatten_mda_form_data(initial):
    """Party fields save as nested role dicts; the form prefill expects dotted keys.

    collectPayload() sends {"exporter": {name: ...}, "consignor": {same: true, ...}},
    while _application_record_payload() and the [data-app-field] prefill both use
    "exporter.name" / "consignor_same". Normalize the nested shape on display so a
    saved MDA request repopulates the General tab after submission.
    """
    if not isinstance(initial, dict):
        return initial
    flattened = {}
    for key, value in initial.items():
        if key in ("exporter", "consignor", "importer", "consignee") and isinstance(value, dict):
            for sub_key, sub_value in value.items():
                flattened[f"{key}_same" if sub_key == "same" else f"{key}.{sub_key}"] = sub_value
        else:
            flattened[key] = value
    return flattened


def _missing_ucr_documents(record):
    """Required UCR eDocuments for an MDA application; empty list when satisfied."""
    ucr = record.consignment_application.ucr
    document_codes = {str(doc.get("code", "")).strip() for doc in (ucr.documents or [])}
    application_code = (record.application.code or "").upper()
    if application_code.startswith("IDF"):
        if not document_codes & {"003", "104"}:
            return ["Invoice (003) or Proforma Invoice (104)"]
        return []
    required = {"003": "Invoice (003)", "005": "BL/Air Waybill (005)", "021": "Packing List (021)"}
    return [label for code, label in required.items() if code not in document_codes]


@simulator_access_required
def mda_consignment_application(request, request_id):
    record = get_object_or_404(
        MdaConsignmentRequest.objects.select_related(
            "consignment_application__ucr", "mda", "application", "process"
        ),
        pk=request_id,
    )
    is_owner = record.consignment_application.owner_id == request.user.pk
    if not is_owner and not _is_simulator_author(request.user):
        raise PermissionDenied("This MDA application belongs to another learner.")
    amend_mode = request.GET.get("amend") == "1" and is_owner
    parent = record.consignment_application
    initial = _flatten_mda_form_data(record.form_data or _application_record_payload(parent))
    attachments = {attachment.row_index: attachment for attachment in parent.ucr.attachments.all()}
    documents = []
    for index, document in enumerate(parent.ucr.documents or []):
        attachment = attachments.get(index)
        documents.append({
            "code": document.get("code", ""),
            "name": document.get("name", ""),
            "reference": document.get("reference", ""),
            "file_name": attachment.original_name if attachment else "",
            "file_url": reverse("ucr-attachment", args=(attachment.pk,)) if attachment else "",
        })
    return render_student_page(request, "scenarios/consignment_application.html", {
        "vehicle_fields": vehicle.layout(),
        "application": parent,
        "ucr": parent.ucr,
        "initial": initial,
        "currency_items": [[code, CURRENCY_NAMES[code], rate] for code, rate in rates_for(initial.get("currency"), initial.get("exchange_rate")).items()],
        "mda_requests": [],
        "approval_parties": record.additional_parties,
        "mda_mode": True,
        "mda_request": record,
        "is_idf_form": (record.application.code or "").upper().startswith("IDF"),
        "mode_of_payment_options": MODE_OF_PAYMENT_OPTIONS,
        "mda_documents": documents,
        "display_application_no": record.application_no,
        "application_type_text": f"{record.application.code}, {record.application.name}",
        "read_only": not is_owner or (record.status != MdaStatus.DRAFT and not amend_mode),
        "exporter_party_label": "Name",
        "importer_party_label": "Code",
    })


@simulator_access_required
@require_POST
def mda_consignment_application_save(request, request_id):
    blocked = _review_json_guard(request)
    if blocked:
        return blocked
    from .demonstration_mda_boe import demonstration_mda_boe_applies, save_demonstration_mda

    if demonstration_mda_boe_applies(request):
        return save_demonstration_mda(request)
    record = get_object_or_404(MdaConsignmentRequest.objects.select_related("mda", "consignment_application__ucr"),
                               pk=request_id, consignment_application__owner=_effective_owner(request))
    warning = _gsa_warning(record.consignment_application.owner, record.mda, record.consignment_application.ucr)
    if warning:
        return warning
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"error": "The request body is not valid JSON."}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({"error": "The request body must be a JSON object."}, status=400)
    approval_save = bool(payload.pop("approval_save", False))
    if approval_save:
        missing = _missing_ucr_documents(record)
        if missing:
            # Shown in the Warning pop-up (Bernard, 2026-12-18).
            return JsonResponse({"error": "Attach " + ", ".join(missing) + " to the UCR before requesting approval.", "warning": True}, status=400)
    record.approval_terms = bool(payload.pop("approval_terms", False))
    record.approval_purpose = str(payload.pop("approval_purpose", "")).strip()[:2000]
    record.approval_remarks = str(payload.pop("approval_remarks", "")).strip()[:5000]
    parties = payload.pop("additional_parties", [])
    record.additional_parties = parties if isinstance(parties, list) else []
    record.form_data = payload
    record.save(update_fields=("approval_terms", "approval_purpose", "approval_remarks", "additional_parties", "form_data", "updated_at"))
    return JsonResponse({"id": record.pk, "application_no": record.application_no, "status": record.get_status_display()})


def boe_document_codes():
    """The eDocument type codes of the UCR form's Common Code list
    (scenarios/_document_code_dialog.html), as [code, NAME] pairs."""
    import re
    from django.template.loader import get_template

    source = get_template("scenarios/_document_code_dialog.html").template.source
    return [[code, name.upper()] for code, name in re.findall(r'data-code="([^"]+)" data-name="([^"]+)"', source)]


def boe_mda_document_codes():
    """Document codes issued by an MDA (admin: MDAs > document codes)."""
    codes = {code for code, _name in MDA_DOCUMENT_CODES.values()}
    for value in MdaAgency.objects.filter(is_active=True).exclude(document_codes="").values_list("document_codes", flat=True):
        codes.update(part.strip().upper() for part in value.split(",") if part.strip())
    return sorted(codes)


BOE_SYSTEM_DOCUMENT_CODES = ("003", "005", "017", "021", "025", "UCR")


def boe_user_documents_from_ucr(ucr):
    """User Defined Attached Documents a BOE starts with: every eDocument
    attached to the UCR that isn't one of the system documents."""
    names = dict(boe_document_codes())
    rows = []
    for doc in ucr.documents or []:
        code = str(doc.get("code", "") if isinstance(doc, dict) else "").strip().upper()
        if code and code not in BOE_SYSTEM_DOCUMENT_CODES:
            rows.append({"code": code, "description": names.get(code, str(doc.get("name", "")).upper()),
                         "requirement": "Y", "reference": str(doc.get("reference", "") or "")})
    return rows


MDA_DOCUMENT_CODES = {
    "IDF": ("017", "Import Declaration Form"),
    "GSA": ("027", "Ghana Standards Authority Permit"),
}


def _attach_generated_mda_document(record):
    """Generate the approved MDA application's document and attach it to the UCR
    eDocuments list, so the submitted view can serve and display it."""
    # IDF by its application code; the GSA by its MDA, whose applications are GS01-GS22.
    document_code, document_name = (MDA_DOCUMENT_CODES.get(record.application.code.upper())
                                    or MDA_DOCUMENT_CODES.get(record.mda.code.upper())
                                    or ("017", "Import Declaration Form"))
    ucr = record.consignment_application.ucr
    documents = [dict(item) for item in (ucr.documents or [])]
    if any(str(doc.get("reference", "")) == record.application_no for doc in documents):
        return  # already attached on an earlier submission
    documents.append({"code": document_code, "name": document_name.upper(), "reference": record.application_no})
    row_index = len(documents) - 1
    ucr.documents = documents
    ucr.save(update_fields=("documents", "updated_at"))
    pdf_bytes = build_mda_application_pdf(record)
    attachment = UcrDocumentAttachment(ucr=ucr, row_index=row_index, original_name=f"{record.application_no}.pdf")
    attachment.file.save(f"{record.application_no}.pdf", ContentFile(pdf_bytes), save=False)
    attachment.save()


@simulator_access_required
@require_POST
def mda_consignment_application_submit(request, request_id):
    """Submit (or resubmit) the MDA application: status SU with a real submitted date.

    The required-eDocument check happens on the Approval tab's save, not here.
    """
    blocked = _review_json_guard(request)
    if blocked:
        return blocked
    from .demonstration_mda_boe import demonstration_mda_boe_applies, submit_demonstration_mda

    if demonstration_mda_boe_applies(request):
        return submit_demonstration_mda(request)
    record = get_object_or_404(MdaConsignmentRequest.objects.select_related("mda", "application", "consignment_application__ucr"),
                               pk=request_id, consignment_application__owner=request.user)
    warning = _gsa_warning(record.consignment_application.owner, record.mda, record.consignment_application.ucr)
    if warning:
        return warning
    application_code = (record.application.code or "").upper()
    mda_code = (record.mda.code or "").upper()
    record.status = MdaStatus.SUBMITTED
    record.submitted_at = timezone.now()
    # IDF applications and the GSA are approved automatically on submission; the
    # system then generates their document and attaches it to the UCR's eDocuments.
    if application_code.startswith("IDF") or mda_code == "GSA":
        record.status = MdaStatus.APPROVED
    record.save(update_fields=("status", "submitted_at", "updated_at"))
    if record.status == MdaStatus.APPROVED:
        _attach_generated_mda_document(record)
    return JsonResponse({
        "id": record.pk,
        "application_no": record.application_no,
        "status": record.get_status_display(),
        "submitted_at": timezone.localtime(record.submitted_at).strftime("%d/%m/%Y %H:%M:%S"),
    })


@simulator_access_required
@require_GET
def application_hs_code_search(request):
    """Search the extracted Ghana tariff using partial code and description matches."""
    code = "".join(character for character in request.GET.get("code", "") if character.isdigit())[:10]
    description = request.GET.get("description", "").strip()[:200]
    length = request.GET.get("length", "10")
    if length not in {"2", "4", "10"}:
        length = "10"
    records = GhanaHSCode.objects.all()
    if code:
        records = records.filter(code__startswith=code)
    if description:
        records = records.filter(description__icontains=description)
    if length in {"2", "4"}:
        prefix_length = int(length)
        seen = set()
        grouped = []
        for record in records.iterator(chunk_size=500):
            prefix = record.code[:prefix_length]
            if prefix in seen:
                continue
            seen.add(prefix)
            grouped.append(record)
        page = Paginator(grouped, 10).get_page(request.GET.get("page", 1))
    else:
        page = Paginator(records, 10).get_page(request.GET.get("page", 1))
    results = []
    for record in page.object_list:
        shown_code = record.code[:int(length)]
        results.append({
            "code": shown_code,
            "full_code": record.code,
            "description": record.description,
            "prohibited": "N",
            "quantity_unit": record.quantity_unit,
            "import_duty": record.import_duty,
            "import_vat": record.import_vat,
            "nhil_rate": record.nhil_rate,
            "supplementary_unit": "",
        })
    return JsonResponse({"results": results, "total": page.paginator.count, "page": page.number, "page_count": page.paginator.num_pages})


@simulator_access_required
@require_GET
def application_customs_office_search(request):
    """Search active admin-managed customs offices using partial matching."""
    code = request.GET.get("code", "").strip().upper()[:12]
    name = request.GET.get("name", "").strip()[:180]
    records = CustomsOfficeCodeModel.objects.filter(is_active=True)
    if code:
        records = records.filter(code__icontains=code)
    if name:
        records = records.filter(name__icontains=name)
    page = Paginator(records, 10).get_page(request.GET.get("page", 1))
    results = [
        {"code": record.code, "name": record.name}
        for record in page.object_list
    ]
    return JsonResponse({"results": results, "total": page.paginator.count, "page": page.number, "page_count": page.paginator.num_pages})


def customs_area_code_search(request, kind):
    """Search ICUMS's Customs Area or Location of Goods company list."""
    if kind not in CustomsAreaCode.Kind.values:
        raise Http404
    code = request.GET.get("code", "").strip().upper()[:20]
    name = request.GET.get("name", "").strip()[:200]
    records = CustomsAreaCode.objects.filter(kind=kind, is_active=True)
    if code:
        records = records.filter(code__icontains=code)
    if name:
        records = records.filter(name__icontains=name)
    page = Paginator(records, 10).get_page(request.GET.get("page", 1))
    results = [{"code": r.code, "name": r.name, "address": r.address} for r in page.object_list]
    return JsonResponse({"results": results, "total": page.paginator.count, "page": page.number, "page_count": page.paginator.num_pages})


def application_port_code_search(request):
    """Search active admin-managed port codes using partial matching."""
    code = request.GET.get("code", "").strip().upper()[:12]
    name = request.GET.get("name", "").strip()[:180]
    country = request.GET.get("country", "").strip()[:100]
    records = PortCode.objects.filter(is_active=True)
    if code:
        records = records.filter(code__icontains=code)
    if name:
        # The Code Name shown is "Name - Country", so either part matches.
        records = records.filter(Q(name__icontains=name) | Q(country_name__icontains=name))
    if country:
        records = records.filter(Q(country_code__icontains=country) | Q(country_name__icontains=country))
    page = Paginator(records, 10).get_page(request.GET.get("page", 1))
    results = [
        {
            "code": record.code,
            "name": record.name,
            "country_code": record.country_code,
            "country_name": record.country_name,
        }
        for record in page.object_list
    ]
    return JsonResponse({"results": results, "total": page.paginator.count, "page": page.number, "page_count": page.paginator.num_pages})


@simulator_access_required
@require_GET
def application_mda_options(request):
    """Return the admin-configured MDA → application → process hierarchy."""
    agencies = MdaAgency.objects.filter(is_active=True).prefetch_related("applications__processes")
    results = []
    for agency in agencies:
        applications = []
        for application in agency.applications.all():
            if not application.is_active:
                continue
            applications.append({
                "id": application.pk,
                "code": application.code,
                "name": application.name,
                "processes": [
                    {"id": process.pk, "code": process.code, "name": process.name}
                    for process in application.processes.all()
                    if process.is_active
                ],
            })
        results.append({"id": agency.pk, "code": agency.code, "name": agency.name, "applications": applications})
    return JsonResponse({"results": results, "location_mdas": LOCATION_MDAS, "boe_info_mdas": BOE_INFO_MDAS,
                         "locations": [{"code": code, "name": name} for code, name in MDA_LOCATIONS]})


#: A concurrent creation can read the same highest month sequence before either
#: insert lands; the unique constraint refuses the loser, and re-running the
#: whole allocation picks up the winner's row.
MDA_SEQUENCE_RETRY_ATTEMPTS = 3


def _is_monthly_sequence_collision(exc):
    """Did this insert lose the per-month allocation race, and nothing else?

    PostgreSQL names the violated constraint on the driver exception (which
    Django keeps on ``__cause__``); SQLite reports the table and columns in the
    message. Any other integrity failure must propagate.
    """
    diag = getattr(getattr(exc, "__cause__", None), "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)
    if constraint_name:
        return constraint_name in {
            "unique_mda_monthly_sequence",
            "scenarios_mdaconsignmentrequest_application_no_key",
        }
    message = str(exc).lower()
    return "unique constraint failed" in message and (
        "mdaconsignmentrequest.sequence_month" in message
        or "mdaconsignmentrequest.application_no" in message
    )


def _allocate_mda_application_number(mda_code, application_code):
    """Generate a fictional 21-character number using one sequence per month."""
    cleaned_mda = "".join(character for character in mda_code.upper() if character.isalnum())
    prefix = "PCD" if cleaned_mda == "MOTI" else "CD"
    application_part = "IDF" if cleaned_mda == "MOTI" else "".join(
        character for character in application_code.upper() if character.isalnum()
    )
    sequence_month = timezone.localtime().strftime("%Y%m")
    stem_without_application = f"{prefix}{sequence_month}{cleaned_mda}"
    application_part = application_part[:max(1, 21 - len(stem_without_application) - 4)]
    stem = f"{stem_without_application}{application_part}"
    monthly_sequence = (MdaConsignmentRequest.objects.filter(sequence_month=sequence_month)
                        .aggregate(highest=Max("monthly_sequence"))["highest"] or 0) + 1
    suffix_width = 21 - len(stem)
    if len(str(monthly_sequence)) > suffix_width:
        raise ValidationError("The monthly MDA application sequence is exhausted.")
    return f"{stem}{monthly_sequence:0{suffix_width}d}", sequence_month, monthly_sequence


@simulator_access_required
@require_POST
def application_mda_request_create(request):
    from .demonstration_mda_boe import create_demonstration_mda, demonstration_mda_boe_applies
    if demonstration_mda_boe_applies(request):
        return create_demonstration_mda(request)
    try:
        payload = json.loads(request.body.decode("utf-8"))
        consignment_application = get_object_or_404(ConsignmentApplication, pk=payload.get("consignment_application_id"))
        if consignment_application.owner_id != request.user.id and not _is_simulator_author(request.user):
            raise PermissionDenied
        mda = get_object_or_404(MdaAgency, pk=payload.get("mda_id"), is_active=True)
        application = get_object_or_404(MdaApplication, pk=payload.get("application_id"), mda=mda, is_active=True)
        process = get_object_or_404(MdaProcess, pk=payload.get("process_id"), application=application, is_active=True)
        location, error = _mda_location(mda, payload)
        if error:
            return error
        warning = _gsa_warning(consignment_application.owner, mda, consignment_application.ucr)
        if warning:
            return warning
        if payload.get("job_no"):
            if (mda.code or "").upper() not in BOE_INFO_MDAS:
                return JsonResponse({"error": "Create Application By BOE Info is for " + ", ".join(BOE_INFO_MDAS) + " only."}, status=400)
            declaration, error = _assessed_boe(request, payload.get("job_no"), consignment_application.ucr)
            if error:
                return error
            snapshot = _form_data_from_boe(declaration)
        else:
            snapshot = _application_record_payload(consignment_application)
        snapshot["ucr_no"] = consignment_application.ucr.ucr_no
        snapshot = json.loads(json.dumps(snapshot, cls=DjangoJSONEncoder))
        with transaction.atomic():
            for allocation_attempt in range(MDA_SEQUENCE_RETRY_ATTEMPTS):
                number, sequence_month, monthly_sequence = _allocate_mda_application_number(
                    mda.code, application.code,
                )
                record = MdaConsignmentRequest(
                    consignment_application=consignment_application,
                    owner=consignment_application.owner,
                    mda=mda,
                    application=application,
                    process=process,
                    consignment_type=payload.get("consignment_type", ""),
                    master_no=str(payload.get("master_no", "")).strip(),
                    location=location,
                    application_no=number,
                    sequence_month=sequence_month,
                    monthly_sequence=monthly_sequence,
                    form_data=snapshot,
                )
                # The three generated numbers are checked by the database: a
                # duplicate here is a lost allocation race to retry, not user
                # input to reject.
                record.full_clean(exclude=("application_no", "sequence_month", "monthly_sequence"))
                try:
                    with transaction.atomic():
                        record.save()
                except IntegrityError as exc:
                    if not _is_monthly_sequence_collision(exc) or allocation_attempt + 1 == MDA_SEQUENCE_RETRY_ATTEMPTS:
                        raise
                    continue
                break
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"error": "The request body is not valid JSON."}, status=400)
    except ValidationError as exc:
        message = next(iter(exc.message_dict.values()))[0] if hasattr(exc, "message_dict") else exc.messages[0]
        return JsonResponse({"error": message}, status=400)
    return JsonResponse({
        "id": record.pk,
        "mda": mda.code,
        "application": f"{application.code}, {application.name}",
        "process": f"{process.code}, {process.name}",
        "application_no": record.application_no,
        "url": reverse("mda-consignment-application", args=(record.pk,)),
        "status": record.get_status_display(),
        "created_at": timezone.localtime(record.created_at).strftime("%d/%m/%Y %H:%M:%S"),
    }, status=201)


def _parse_application_payload(request, find_ucr=None):
    """Validate the application form payload; returns (data, error_response).

    ``find_ucr`` resolves the issued UCR number to a record; a demonstration
    save passes its own, scoped to the recording, so it shares every other
    rule of the ordinary save."""
    from datetime import date as date_type
    from decimal import Decimal, InvalidOperation, ROUND_DOWN

    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None, JsonResponse({"error": "The request body is not valid JSON."}, status=400)
    if not isinstance(payload, dict):
        return None, JsonResponse({"error": "The request body must be a JSON object."}, status=400)

    ucr_no = str(payload.get("ucr_no", "")).strip()
    if find_ucr is not None:
        ucr = find_ucr(ucr_no) if ucr_no else None
    else:
        ucr = UcrDeclaration.objects.filter(owner=request.user, ucr_no__iexact=ucr_no, status=UcrDeclaration.Status.SUBMITTED).first()
    if ucr is None:
        return None, JsonResponse({"error": "Link the application to one of your issued UCR numbers."}, status=400)

    data = {"ucr": ucr, "app_id": payload.get("app_id")}
    for role in ("exporter", "consignor", "importer", "consignee"):
        section = payload.get(role, {})
        if not isinstance(section, dict):
            section = {}
        data[f"{role}_same"] = bool(section.get("same", False))
        for key in APPLICATION_PARTY_FIELDS:
            source_key = "code" if key == "name" and role in ("importer", "consignee") else key
            data[f"{role}_{key}"] = str(section.get(source_key, "") or "").strip()[:2000]
    # Same as Exporter/Importer copies the details on the page and they stay
    # editable (2026-12-18): what the learner typed is kept, and only a blank
    # field is filled from the exporter or importer.
    for role, source in (("consignor", "exporter"), ("consignee", "importer")):
        if data[f"{role}_same"]:
            for key in APPLICATION_PARTY_FIELDS:
                if not data[f"{role}_{key}"]:
                    data[f"{role}_{key}"] = data[f"{source}_{key}"]
    # The importer and consignee have a Code, stored as {role}_code (2026-12-18:
    # it was kept under {role}_name, which the record does not have, so it was lost).
    for role in ("importer", "consignee"):
        data[f"{role}_code"] = data.pop(f"{role}_name")
    required_general = {
        "Exporter name": data["exporter_name"], "Exporter physical country": data["exporter_physical_country"],
        "Exporter physical address": data["exporter_physical_address"], "Exporter telephone": data["exporter_tel"],
        "Consignor name": data["consignor_name"], "Consignor physical country": data["consignor_physical_country"],
        "Consignor physical address": data["consignor_physical_address"], "Consignor telephone": data["consignor_tel"],
        "Importer code": data["importer_code"], "Importer physical country": data["importer_physical_country"],
        "Importer physical address": data["importer_physical_address"], "Importer telephone": data["importer_tel"],
        "Consignee code": data["consignee_code"], "Consignee physical country": data["consignee_physical_country"],
        "Consignee physical address": data["consignee_physical_address"], "Consignee telephone": data["consignee_tel"],
    }
    missing_general = [label for label, value in required_general.items() if not value]
    if missing_general:
        return None, JsonResponse({"error": "Complete all required General fields before saving.", "fields": missing_general}, status=400)
    for field in ("reference_info", "means_of_transport", "vessel_name", "voyage_no", "carrier", "manifest_no", "bl_awb_no", "marks_numbers",
                  "port_arrival", "port_departure", "customs_office", "freight_station", "inland_transport_co", "inland_transport_ref",
                  "cargo_type", "delivery_term", "currency"):
        data[field] = str(payload.get(field, "") or "").strip()[:200]
    # Delivery Terms close the amounts they don't cover (as on the BOE).
    open_amounts = {"FOB": ("fob_fcy",), "CFR": ("fob_fcy", "freight_fcy"), "CIF": ("fob_fcy", "freight_fcy", "insurance_fcy")}.get(
        data["delivery_term"].split(",", 1)[0].strip().upper(), ("fob_fcy", "freight_fcy", "insurance_fcy", "other_costs_fcy"))
    payload = {**payload, **{key: "0" for key in ("fob_fcy", "freight_fcy", "insurance_fcy", "other_costs_fcy") if key not in open_amounts}}
    for field in APPLICATION_DECIMAL_FIELDS:
        raw = str(payload.get(field, "") or "").strip().replace(",", "")
        try:
            data[field] = Decimal(raw) if raw else None
        except InvalidOperation:
            return None, JsonResponse({"error": f"{field.replace('_', ' ').title()} must be a number."}, status=400)
    data["delivery_term"] = data["delivery_term"].split(",", 1)[0].upper()
    data["currency"] = data["currency"].split(",", 1)[0].upper()
    if data["delivery_term"] and data["delivery_term"] not in APPLICATION_DELIVERY_TERMS:
        return None, JsonResponse({"error": "Choose a recognised delivery term."}, status=400)
    # A saved application keeps the rate it was made with.
    app_id = str(payload.get("app_id") or "")
    saved = (ConsignmentApplication.all_objects.filter(pk=app_id, owner=_effective_owner(request)).values_list("currency", "exchange_rate").first()
             if app_id.isdigit() else None)
    rates = rates_for(*(saved or ()))
    if data["currency"] and data["currency"] not in rates:
        return None, JsonResponse({"error": "Choose a currency from the Common Code search."}, status=400)
    if data["currency"]:
        rate = Decimal(rates[data["currency"]])
        data["exchange_rate"] = rate
        component_fields = ("fob_fcy", "freight_fcy", "insurance_fcy", "other_costs_fcy")
        for field in component_fields:
            data[field] = data[field] or Decimal("0")
            data[field.replace("_fcy", "_ncy")] = (data[field] * rate).quantize(Decimal("0.01"))
        data["customs_value_fcy"] = sum((data[field] for field in component_fields), Decimal("0")).quantize(Decimal("0.01"))
        data["customs_value_ncy"] = (data["customs_value_fcy"] * rate).quantize(Decimal("0.01"))
    for field in ("containers_up_to_20", "containers_30_plus"):
        raw = str(payload.get(field, "") or "0").strip()
        data[field] = int(raw) if raw.isdigit() else 0
    raw_date = str(payload.get("shipment_date", "") or "").strip()
    try:
        data["shipment_date"] = date_type.fromisoformat(raw_date) if raw_date else None
    except ValueError:
        return None, JsonResponse({"error": "Shipment Date must be a valid date."}, status=400)
    raw_items = payload.get("items", [])
    items = []
    remaining_fob = data.get("fob_fcy") or Decimal("0")
    if isinstance(raw_items, list):
        for entry in raw_items[:200]:
            if not isinstance(entry, dict):
                continue
            try:
                quantity = Decimal(str(entry.get("quantity", "") or "0").replace(",", ""))
                unit_fob = Decimal(str(entry.get("unit_fob_fcy", "") or "0").replace(",", ""))
            except InvalidOperation:
                return None, JsonResponse({"error": "Item quantity and Unit FOB FCY must be numbers."}, status=400)
            if quantity < 0 or unit_fob < 0:
                return None, JsonResponse({"error": "Item quantity and Unit FOB FCY cannot be negative."}, status=400)
            calculated_fob = (quantity * unit_fob).quantize(Decimal("0.01"))
            if calculated_fob > remaining_fob and quantity:
                unit_fob = (remaining_fob / quantity).quantize(Decimal("0.000001"), rounding=ROUND_DOWN)
                calculated_fob = min(remaining_fob, (quantity * unit_fob).quantize(Decimal("0.01")))
            calculated_ncy = (calculated_fob * (data.get("exchange_rate") or Decimal("0"))).quantize(Decimal("0.01"))
            unit_ncy = (unit_fob * (data.get("exchange_rate") or Decimal("0"))).quantize(Decimal("0.000001"))
            item = {
                "hs_code": str(entry.get("hs_code", "")).strip()[:24],
                "hs_name": str(entry.get("hs_name", "")).strip()[:300],
                "description": str(entry.get("description", "")).strip()[:500],
                "state_of_goods": str(entry.get("state_of_goods", "")).strip()[:12],
                "quantity_unit": str(entry.get("quantity_unit", "")).strip()[:12],
                "quantity": str(entry.get("quantity", "")).strip()[:20],
                "supplementary_unit": str(entry.get("supplementary_unit", "")).strip()[:12],
                "supplementary_quantity": str(entry.get("supplementary_quantity", "")).strip()[:20],
                "package_unit": str(entry.get("package_unit", "")).strip()[:12],
                "package_quantity": str(entry.get("package_quantity", "")).strip()[:20],
                "origin_country": str(entry.get("origin_country", "")).strip()[:2],
                "net_weight": str(entry.get("net_weight", "")).strip()[:20],
                "gross_weight": str(entry.get("gross_weight", "")).strip()[:20],
                "currency": str(entry.get("currency", "")).strip()[:8],
                "exchange_rate": str(entry.get("exchange_rate", "")).strip()[:20],
                "price_fcy": str(calculated_fob.quantize(Decimal("0.01"))),
                "price_ncy": str(calculated_ncy.quantize(Decimal("0.01"))),
                "unit_fob_fcy": str(unit_fob),
                "unit_fob_ncy": str(unit_ncy),
                "fob_fcy": str(calculated_fob.quantize(Decimal("0.01"))),
                "fob_ncy": str(calculated_ncy.quantize(Decimal("0.01"))),
                "remarks": str(entry.get("remarks", "")).strip()[:500],
                **(vehicle.clean_vehicle(entry) if vehicle.is_vehicle_hs(entry.get("hs_code")) else {}),
            }
            items.append(item)
            remaining_fob = max(Decimal("0"), remaining_fob - calculated_fob)
    data["items"] = [item for item in items if any(item.values())]
    return data, None


def _apply_application_payload(record, data):
    for key, value in data.items():
        if key in ("ucr", "app_id"):
            continue
        setattr(record, key, value)


@simulator_access_required
@require_POST
def application_save_declaration(request):
    """Save issues the sequential CD number on first save and keeps the draft editable."""
    blocked = _review_json_guard(request)
    if blocked:
        return blocked
    from .demonstration_consignment import demonstration_consignment_applies, save_demonstration_consignment

    if demonstration_consignment_applies(request):
        return save_demonstration_consignment(request)
    data, error_response = _parse_application_payload(request)
    if error_response:
        return error_response
    record = None
    app_id = str(data.get("app_id") or "")
    if app_id.isdigit():
        record = ConsignmentApplication.objects.filter(pk=app_id, owner=_effective_owner(request), status=ConsignmentApplication.Status.DRAFT).first()
        if record is None:
            return JsonResponse({"error": "This application has already been submitted."}, status=400)
    record = record or ConsignmentApplication(owner=request.user, ucr=data["ucr"])
    _apply_application_payload(record, data)
    if not record.application_no:
        record.application_no = allocate_application_number()
    record.save()
    return JsonResponse({"id": record.pk, "application_no": record.application_no, "status": record.status})


@simulator_access_required
@require_POST
def application_submit_declaration(request):
    """Submit closes the draft; the CD number stays as the application's reference."""
    blocked = _review_json_guard(request)
    if blocked:
        return blocked
    from .demonstration_consignment import demonstration_consignment_applies, submit_demonstration_consignment

    if demonstration_consignment_applies(request):
        return submit_demonstration_consignment(request)
    data, error_response = _parse_application_payload(request)
    if error_response:
        return error_response
    app_id = str(data.get("app_id") or "")
    record = ConsignmentApplication.objects.filter(pk=app_id, owner=_effective_owner(request), status=ConsignmentApplication.Status.DRAFT).first() if app_id.isdigit() else None
    if record is None:
        return JsonResponse({"error": "Save the application before submitting it."}, status=400)
    _apply_application_payload(record, data)
    record.status = ConsignmentApplication.Status.SUBMITTED
    record.submitted_at = timezone.now()
    record.save()
    return JsonResponse({"id": record.pk, "application_no": record.application_no, "status": record.status})


@simulator_access_required
def single_window_exporter_registration(request, mode):
    return render_student_page(request, "scenarios/single_window_exporter_registration.html", {
        "mode": mode,
        "page_title": "Create Exporter Registration" if mode == "create" else "Search Exporter Registration",
    })


@simulator_access_required
def single_window_create_opt_in_out(request):
    return render_student_page(request, "scenarios/single_window_create_opt_in_out.html")


@simulator_access_required
@require_POST
def single_window_submit_opt_in_out(request):
    """Submit the Create Opt In/Out form (JSON); the reply names the submitted request's page."""
    if _review_target(request) is not None:
        return JsonResponse({"error": "Review access is view-only. Exit student review to make changes."}, status=403)
    from .demonstration_opt_in_out import demonstration_opt_in_out_applies, submit_demonstration_opt_in_out

    if demonstration_opt_in_out_applies(request):
        return submit_demonstration_opt_in_out(request)
    try:
        data = json.loads(request.body or b"{}")
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return JsonResponse({"error": "The request could not be read. Please try again."}, status=400)
    try:
        record = opt_in_out.submit(request.user, data)
    except opt_in_out.OptInOutError as error:
        return JsonResponse({"error": str(error)}, status=400)
    return JsonResponse({"opt_no": record.opt_no, "url": reverse("single-window-opt-in-out-detail", args=[record.pk])})


OPT_SEARCH_STATUSES = (("AP", "AP, Approval"), ("DR", "DR, Draft"), ("RJ", "RJ, Reject"), ("SU", "SU, Submit"), ("VF", "VF, First Verification"))


@simulator_access_required
def single_window_search_opt_in_out(request):
    """The student's Opt In/Out requests that match the search; nothing is listed before a search."""
    from .models import OptInOutRequest

    query = {name: request.GET.get(name, "").strip() for name in ("opt_no", "mda", "importer_code", "importer_name", "status", "from", "to")}
    rows = None
    if any(query.values()):
        rows = _opt_requests_for(request)
        for name, lookup in (("opt_no", "opt_no__icontains"), ("mda", "mda"), ("importer_code", "importer_code__icontains"),
                             ("importer_name", "importer_name__icontains"), ("status", "status")):
            if query[name]:
                rows = rows.filter(**{lookup: query[name].upper() if name in ("mda", "status") else query[name]})
        for name, lookup in (("from", "submitted_at__date__gte"), ("to", "submitted_at__date__lte")):
            try:
                rows = rows.filter(**{lookup: date.fromisoformat(query[name])}) if query[name] else rows
            except ValueError:
                pass
        rows = list(rows[:200])
    return render_student_page(request, "scenarios/single_window_search_opt_in_out.html", {
        "query": query, "rows": rows, "statuses": OPT_SEARCH_STATUSES, "mdas": opt_in_out.MDAS,
    })


def _opt_requests_for(request):
    """The requests this browser may see: while recording, every recording's of this instructor; else its own."""
    from .demonstration_opt_in_out import demonstration_opt_in_out_applies, demonstration_opt_requests
    from .models import OptInOutRequest

    if demonstration_opt_in_out_applies(request):
        return demonstration_opt_requests(request)
    return OptInOutRequest.objects.filter(owner=request.user)


def _opt_request(request, request_id):
    return get_object_or_404(_opt_requests_for(request).prefetch_related("items", "bills__payments"), pk=request_id)


@simulator_access_required
@require_GET
def single_window_opt_in_out_detail(request, request_id):
    from .demonstration_opt_in_out import demonstration_opt_in_out_applies

    record = _opt_request(request, request_id)
    bill = record.bills.first()
    return render_student_page(request, "scenarios/single_window_opt_in_out_detail.html", {
        "record": record, "bill": bill, "items": record.items.all(), "mda_name": opt_in_out.MDAS.get(record.mda, record.mda),
        "approved": record.status == record.Status.APPROVAL, "note": opt_in_out.PERSONAL_EFFECTS_NOTE,
        # A recording's own request can be paid here (2026-12-16); real bills are paid on the Payments page.
        "demo_pay": record.demonstration_session_id is not None and demonstration_opt_in_out_applies(request),
    })


@simulator_access_required
@require_POST
def single_window_opt_in_out_demo_pay(request, request_id):
    """Pay a demonstration request's bill (recordings only; real bills are paid on the Payments page)."""
    from .demonstration_opt_in_out import demonstration_opt_in_out_applies, pay_demonstration_opt_in_out

    if not demonstration_opt_in_out_applies(request):
        raise Http404("Only a demonstration recording can pay here.")
    return pay_demonstration_opt_in_out(request, request_id)


@simulator_access_required
@require_GET
def single_window_opt_in_out_pdf(request, request_id, document):
    """The Product Group Fee bill (PDF), or the payment receipt once the bill is paid."""
    if document not in ("bill", "receipt"):
        raise Http404("Unknown document.")
    record = _opt_request(request, request_id)
    receipt = document == "receipt"
    if receipt and record.status != record.Status.APPROVAL:
        raise Http404("This request is not paid yet.")
    name = "training-payment-receipt" if receipt else "training-product-group-fee-bill"
    return _private_pdf(build_opt_in_out_pdf(record, receipt=receipt), f"{name}-{record.opt_no}")


@simulator_access_required
def single_window_preparation_application(request, mode):
    filters = {key: request.GET.get(key, "").strip() for key in ("ucr", "number", "exporter", "importer", "date_from", "date_to")}
    records = ConsignmentApplication.objects.none()
    has_criteria = any(filters.values())
    search_attempted = request.GET.get("searched") == "1"
    if mode == "search" and has_criteria:
        records = ConsignmentApplication.objects.filter(owner=_effective_owner(request))
        if _studio_session(request) is not None:
            # In the studio, the instructor's recording applications too (2026-12-09).
            records = records | ConsignmentApplication.all_objects.filter(
                owner=_effective_owner(request), demonstration_session__isnull=False,
            )
        records = records.select_related("ucr")
        if filters["ucr"]:
            records = records.filter(ucr__ucr_no__icontains=filters["ucr"])
        if filters["number"]:
            records = records.filter(application_no__icontains=filters["number"])
        if filters["exporter"]:
            records = records.filter(Q(exporter_name__icontains=filters["exporter"]) | Q(ucr__exporter_identity__icontains=filters["exporter"]) | Q(ucr__exporter_name__icontains=filters["exporter"]))
        if filters["importer"]:
            records = records.filter(Q(importer_code__icontains=filters["importer"]) | Q(ucr__importer_identity__icontains=filters["importer"]) | Q(ucr__importer_name__icontains=filters["importer"]))
        if filters["date_from"]:
            records = records.filter(created_at__date__gte=filters["date_from"])
        if filters["date_to"]:
            records = records.filter(created_at__date__lte=filters["date_to"])
    return render_student_page(request, "scenarios/single_window_preparation_application.html", {
        "mode": mode,
        "page_title": "Create Application" if mode == "create" else "Search Application",
        "filters": filters,
        "records": records,
        "search_error": search_attempted and not has_criteria,
        "review_mode": _review_target(request) is not None,
        "breadcrumb_section": "Preparation Application",
        "breadcrumb_create_path": reverse("single-window-create-preparation-application"),
        "breadcrumb_search_path": reverse("single-window-search-preparation-application"),
    })


@simulator_access_required
def single_window_create_consignment_application(request):
    """Consignment Application entry screen: the New Consignment Request panel."""
    return render_student_page(request, "scenarios/single_window_create_consignment_application.html", {
        "page_title": "Create Application",
        "breadcrumb_section": "Consignment Application",
        "breadcrumb_create_path": reverse("single-window-create-consignment-application"),
        "breadcrumb_search_path": reverse("single-window-search-consignment-application"),
    })


def _consignment_application_for_ucr(request, ucr):
    """Find the UCR's draft Consignment Document application, creating it from the UCR data when missing."""
    application = ConsignmentApplication.objects.filter(
        owner=_effective_owner(request), ucr=ucr, status=ConsignmentApplication.Status.DRAFT
    ).first()
    if application is None:
        application = ConsignmentApplication.objects.create(
            owner=_effective_owner(request), ucr=ucr,
            status=ConsignmentApplication.Status.DRAFT,
            **_initial_to_model_fields(_application_initial_from_ucr(ucr)),
        )
    return application


def _copyable_applications(request):
    """The applications Copy Application may read: in the studio, those of the instructor's recordings."""
    return MdaConsignmentRequest.objects.filter(
        consignment_application__owner=_effective_owner(request),
        demonstration_session__isnull=_studio_session(request) is None,
    )


@simulator_access_required
@require_GET
def consignment_application_copy_search(request):
    """Find any of the learner's MDA applications by number so its data can be copied."""
    number = request.GET.get("application_no", "").strip()
    if not number:
        return JsonResponse({"error": "Enter an application number to search."}, status=400)
    record = (_copyable_applications(request)
              .filter(application_no__iexact=number)
              .select_related("consignment_application__ucr", "mda", "application", "process")
              .first())
    if record is None:
        return JsonResponse({"error": "No MDA application found with that number."}, status=404)
    ucr = record.consignment_application.ucr
    return JsonResponse({
        "application_no": record.application_no,
        "mda": f"{record.mda.code}, {record.mda.name}",
        "application": f"{record.application.code}, {record.application.name}",
        "process": f"{record.process.code}, {record.process.name}",
        "status": record.get_status_display(),
        "ucr_no": ucr.ucr_no,
        "consignment_type": record.consignment_type,
        "master_no": record.master_no,
    })


#: Location choices of the New Consignment Request, asked only for these MDAs (2026-12-16).
LOCATION_MDAS = ("CUST",)
MDA_LOCATIONS = [
    ("AFO1", "CEPS AFLAO"), ("BLG1", "GRA (CUSTOMS) BOLGATANGA COLLECTION"), ("DAM1", "DAMBAI COLLECTION"),
    ("DMG1", "GRA CUSTOMS DAMONGO COLLECTION"), ("ELU1", "CEPS ELUBO"), ("HOC1", "GRA (CUSTOMS) HO COLLECTION"),
    ("JMT1", "JAMES TOWN"), ("KFD1", "GRA CUSTOMS KOFORIDUA"), ("KIA1", "KIA"), ("KMS1", "KUMASI"), ("OKK1", "OSEIKOJOKROM"),
    ("SUN1", "SUNYANI CUSTOMS POST"), ("TKD1", "TAKORADI"), ("TMA1", "TEMA"), ("TML1", "GRA CUSTOMS TAMALE COLLECTION"),
    ("WAC1", "GRA CUSTOMS WA COLLECTION"),
]


def _mda_location(mda, payload):
    """The request's Location: required for the MDAs that ask for one, blank for the rest; returns (code, error)."""
    if (mda.code or "").upper() not in LOCATION_MDAS:
        return "", None
    code = str(payload.get("location", "")).strip().upper()
    if code not in dict(MDA_LOCATIONS):
        return "", JsonResponse({"error": "Select the Location."}, status=400)
    return code, None


def _resolve_mda_selection(payload):
    """Validate the page's MDA / Application / Process selection; returns (mda, application, process, error)."""
    mda = MdaAgency.objects.filter(pk=payload.get("mda_id"), is_active=True).first()
    application = MdaApplication.objects.filter(pk=payload.get("application_id"), mda=mda, is_active=True).first() if mda else None
    process = MdaProcess.objects.filter(pk=payload.get("process_id"), application=application, is_active=True).first() if application else None
    if not (mda and application and process):
        return None, None, None, JsonResponse({"error": "Select the MDA, Application, and Process."}, status=400)
    return mda, application, process, None


def _resolve_request_ucr(request, payload):
    """The issued UCR the consignment application is built on; returns (ucr, error)."""
    ucr_no = str(payload.get("ucr_no", "")).strip()
    ucr = UcrDeclaration.objects.filter(
        ucr_no__iexact=ucr_no, owner=_effective_owner(request), status=UcrDeclaration.Status.SUBMITTED
    ).first() if ucr_no else None
    if ucr is None:
        return None, JsonResponse({"error": "Search and choose an issued UCR number first."}, status=400)
    return ucr, None


def _gsa_warning(owner, mda, ucr, demonstration=False):
    """The Warning reply when a GSA application's importer has no current GSA Opt In/Out registration."""
    if (mda.code or "").upper() != "GSA" or opt_in_out.gsa_registered(owner, ucr.importer_identity, demonstration):
        return None
    return JsonResponse({"error": opt_in_out.GSA_WARNING, "warning": True}, status=400)


def _target_mda_request(request, payload, ucr, form_data, check_gsa=False):
    """Create the MdaConsignmentRequest for the page selection; returns (record, error)."""
    consignment_type = str(payload.get("consignment_type", "")).strip().upper()
    master_no = str(payload.get("master_no", "")).strip()
    mda, application, process, error = _resolve_mda_selection(payload)
    if error:
        return None, error
    location, error = _mda_location(mda, payload)
    if error:
        return None, error
    if check_gsa:
        warning = _gsa_warning(_effective_owner(request), mda, ucr)
        if warning:
            return None, warning
    application_record = ConsignmentApplication.objects.filter(
        owner=_effective_owner(request), ucr=ucr, status=ConsignmentApplication.Status.DRAFT
    ).first() or ConsignmentApplication.objects.create(
        owner=_effective_owner(request), ucr=ucr, status=ConsignmentApplication.Status.DRAFT,
        **_initial_to_model_fields(_application_initial_from_ucr(ucr)),
    )
    with transaction.atomic():
        number, sequence_month, monthly_sequence = _allocate_mda_application_number(mda.code, application.code)
        record = MdaConsignmentRequest(
            consignment_application=application_record, owner=application_record.owner, mda=mda, application=application, process=process,
            consignment_type=consignment_type, master_no=master_no, location=location,
            application_no=number, sequence_month=sequence_month, monthly_sequence=monthly_sequence,
            form_data=form_data,
        )
        record.full_clean(exclude=("form_data",))
        record.save()
    return record, None


@simulator_access_required
@require_POST
def consignment_application_mda_create(request):
    """Create Application Form: build the MDA request for the selected UCR and MDA
    with only the UCR's data."""
    blocked = _review_json_guard(request)
    if blocked:
        return blocked
    from .demonstration_consignment import create_demonstration_consignment_mda, demonstration_consignment_applies

    if demonstration_consignment_applies(request):
        return create_demonstration_consignment_mda(request)
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"error": "The request body is not valid JSON."}, status=400)
    ucr, error = _resolve_request_ucr(request, payload)
    if error:
        return error
    initial = json.loads(json.dumps(_application_initial_from_ucr(ucr), cls=DjangoJSONEncoder))
    record, error = _target_mda_request(request, payload, ucr, initial, check_gsa=True)
    if error:
        return error
    return JsonResponse({"url": reverse("mda-consignment-application", args=(record.pk,)), "application_no": record.application_no})


#: MDAs whose New Consignment Request has "Create Application By BOE Info" (2026-12-16). The DTRD's
#: application removes the upfront VAT of an unregistered VAT importer from the BOE, by a post entry once
#: approved; that step comes later.
BOE_INFO_MDAS = ("DTRD",)


def _application_fields():
    """The application form's own field names ([data-app-field] in consignment_application.html)."""
    import re
    from django.template.loader import get_template

    source = get_template("scenarios/consignment_application.html").template.source
    return set(re.findall(r'data-app-field="([^"]+)"', source))


def _assessed_boe(request, job_no, ucr=None):
    """The student's assessed (or accepted) BOE with this Job No.; returns (declaration, error).
    In the studio, one of the instructor's recordings."""
    job_no = str(job_no or "").strip()
    if not job_no:
        return None, JsonResponse({"error": "Enter the Job No."}, status=400)
    declaration = (BoeDeclaration.objects.select_related("ucr")
                   .filter(owner=_effective_owner(request), job_no__iexact=job_no,
                           demonstration_session__isnull=_studio_session(request) is None,
                           status__in=(BoeDeclaration.Status.ASSESSED, BoeDeclaration.Status.ACCEPTED))
                   .first())
    if declaration is None:
        return None, JsonResponse({"error": "No assessed BOE found with that Job No."}, status=400)
    if ucr is not None and declaration.ucr_id != ucr.pk:
        return None, JsonResponse({"error": f"This BOE is not for UCR {ucr.ucr_no}."}, status=400)
    return declaration, None


def _form_data_from_boe(declaration):
    """The application form filled from the BOE: the UCR's data, then the BOE's values for the same fields."""
    data = _application_initial_from_ucr(declaration.ucr)
    fields = _application_fields() | {"items", "consignor_same", "consignee_same"}
    data.update({key: value for key, value in (declaration.form_data or {}).items() if key in fields})
    data.update({"boe_no": declaration.declaration_no, "job_no": declaration.job_no})
    return json.loads(json.dumps(data, cls=DjangoJSONEncoder))


@simulator_access_required
@require_GET
def consignment_application_boe_search(request):
    """Find the student's assessed BOE by Job No. for Create Application By BOE Info."""
    declaration, error = _assessed_boe(request, request.GET.get("job_no"))
    if error:
        return error
    return JsonResponse({"job_no": declaration.job_no, "boe_no": declaration.declaration_no, "ucr_no": declaration.ucr.ucr_no,
                         "status": declaration.get_status_display()})


@simulator_access_required
@require_POST
def consignment_application_from_boe(request):
    """Create Application By BOE Info: the MDA request for the BOE's UCR, filled from the assessed BOE."""
    blocked = _review_json_guard(request)
    if blocked:
        return blocked
    from .demonstration_consignment import create_demonstration_consignment_mda, demonstration_consignment_applies

    if demonstration_consignment_applies(request):
        return create_demonstration_consignment_mda(request, "consignment-application-from-boe")
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"error": "The request body is not valid JSON."}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({"error": "The request body must be a JSON object."}, status=400)
    mda = MdaAgency.objects.filter(pk=payload.get("mda_id"), is_active=True).first()
    if mda is None or (mda.code or "").upper() not in BOE_INFO_MDAS:
        return JsonResponse({"error": "Create Application By BOE Info is for " + ", ".join(BOE_INFO_MDAS) + " only."}, status=400)
    declaration, error = _assessed_boe(request, payload.get("job_no"))
    if error:
        return error
    record, error = _target_mda_request(request, payload, declaration.ucr, _form_data_from_boe(declaration))
    if error:
        return error
    return JsonResponse({"url": reverse("mda-consignment-application", args=(record.pk,)), "application_no": record.application_no})


@simulator_access_required
@require_POST
def consignment_application_copy(request):
    """Copy Application: clone an existing MDA application's data onto the selected
    MDA / Application / Process for the page's UCR."""
    blocked = _review_json_guard(request)
    if blocked:
        return blocked
    from .demonstration_consignment import create_demonstration_consignment_mda, demonstration_consignment_applies

    if demonstration_consignment_applies(request):
        return create_demonstration_consignment_mda(request, "consignment-application-copy")
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"error": "The request body is not valid JSON."}, status=400)
    source = (_copyable_applications(request)
              .filter(application_no__iexact=str(payload.get("source_no", "")).strip())
              .select_related("consignment_application__ucr", "mda", "application", "process")
              .first())
    if source is None:
        return JsonResponse({"error": "No MDA application found with that number."}, status=400)
    ucr, error = _resolve_request_ucr(request, payload)
    if error:
        return error
    form_data = json.loads(json.dumps(source.form_data or {}, cls=DjangoJSONEncoder))
    record, error = _target_mda_request(request, payload, ucr, form_data)
    if error:
        return error
    return JsonResponse({"url": reverse("mda-consignment-application", args=(record.pk,)), "application_no": record.application_no})


@simulator_access_required
def single_window_search_consignment_application(request):
    """Consignment Application search; the records are the MDA applications created from consignment documents."""
    filters = {key: request.GET.get(key, "").strip() for key in
               ("ucr", "number", "exporter", "importer", "mda", "application", "date_from", "date_to", "status")}
    # MDA requests share one manager, so recording rows are left out here and
    # only added back in the studio.
    records = MdaConsignmentRequest.objects.filter(owner=_effective_owner(request), demonstration_session__isnull=True)
    if _studio_session(request) is not None:
        # In the studio, the instructor's recording applications too (2026-12-09).
        records = records | MdaConsignmentRequest.all_objects.filter(
            owner=_effective_owner(request), demonstration_session__isnull=False,
        )
    records = (records
               .select_related("consignment_application__ucr", "mda", "application", "process")
               .order_by("-created_at"))
    if filters["ucr"]:
        records = records.filter(consignment_application__ucr__ucr_no__icontains=filters["ucr"])
    if filters["number"]:
        records = records.filter(application_no__icontains=filters["number"])
    if filters["exporter"]:
        records = records.filter(
            Q(consignment_application__exporter_name__icontains=filters["exporter"])
            | Q(consignment_application__ucr__exporter_identity__icontains=filters["exporter"])
            | Q(consignment_application__ucr__exporter_name__icontains=filters["exporter"]))
    if filters["importer"]:
        records = records.filter(
            Q(consignment_application__importer_code__icontains=filters["importer"])
            | Q(consignment_application__ucr__importer_identity__icontains=filters["importer"])
            | Q(consignment_application__ucr__importer_name__icontains=filters["importer"]))
    if filters["mda"]:
        records = records.filter(mda__code__iexact=filters["mda"])
    if filters["application"]:
        records = records.filter(application__pk=filters["application"]) if filters["application"].isdigit() else records.none()
    if filters["status"]:
        records = records.filter(status__iexact=filters["status"])
    if filters["date_from"]:
        records = records.filter(created_at__date__gte=filters["date_from"])
    if filters["date_to"]:
        records = records.filter(created_at__date__lte=filters["date_to"])
    return render_student_page(request, "scenarios/single_window_search_consignment_application.html", {
        "filters": filters,
        "records": records,
        "review_mode": _review_target(request) is not None,
        "mdas": MdaAgency.objects.filter(is_active=True).order_by("code"),
        "mda_applications": MdaApplication.objects.filter(is_active=True).select_related("mda").order_by("mda__code", "code"),
        "status_options": MdaStatus.choices,
    })


@simulator_access_required
@require_POST
@recorded_action("mda-request-delete", back="single-window-search-consignment-application")
def mda_request_delete(request):
    """Only draft MDA applications can be deleted from the Consignment Application search."""
    blocked = _review_form_guard(request)
    if blocked:
        return blocked
    mda_id = str(request.POST.get("mda_request_id", "")).strip()
    record = (own_records(request, MdaConsignmentRequest).filter(pk=mda_id).first()
              if mda_id.isdigit() else None)
    if record is None:
        messages.error(request, "Select an MDA application record to delete.")
    elif record.status != MdaStatus.DRAFT:
        messages.error(request, "Only draft MDA applications can be deleted.")
    else:
        application_no = record.application_no
        record_action(request, "mda", record, "mda.deleted", application_no=application_no)
        record.delete()
        messages.success(request, f"Draft MDA application {application_no} was deleted.")
    return redirect("single-window-search-consignment-application")


@simulator_access_required
@require_POST
@recorded_action("application-delete", back="single-window-search-preparation-application")
def application_delete(request):
    blocked = _review_form_guard(request)
    if blocked:
        return blocked
    app_id = str(request.POST.get("application_id", "")).strip()
    record = own_records(request, ConsignmentApplication).filter(pk=app_id).first() if app_id.isdigit() else None
    if record is None:
        messages.error(request, "Select an application record to delete.")
    elif record.status != ConsignmentApplication.Status.DRAFT:
        messages.error(request, "Submitted applications cannot be deleted.")
    else:
        application_no = record.application_no
        try:
            with transaction.atomic():
                record_action(request, "consignment", record, "consignment.deleted", application_no=application_no)
                record.delete()
        except ProtectedError:
            # A BOE is built on one of its submitted applications.
            messages.error(request, "Submitted applications cannot be deleted.")
        else:
            messages.success(request, f"Draft application {application_no} was deleted.")
    return redirect("single-window-search-preparation-application")


@simulator_access_required
def single_window_create_master_application(request):
    return render_student_page(request, "scenarios/single_window_create_master_application.html")


@simulator_access_required
@require_GET
def boe_idf_lookup(request):
    """Validate an IDF number and return the UCR attached to it."""
    number = request.GET.get("number", "").strip()
    if not number:
        return JsonResponse({"valid": False, "error": "Enter an IDF number."})
    idf = (MdaConsignmentRequest.objects
           .filter(application_no__iexact=number, mda__code="MOTI")
           .select_related("consignment_application__ucr")
           .first())
    if idf is None:
        return JsonResponse({"valid": False, "error": "No IDF with that number exists in the system."})
    ucr = idf.consignment_application.ucr
    if BoeDeclaration.objects.filter(ucr=ucr).exists():
        return JsonResponse({"valid": False, "error": "This IDF's UCR has already been used in a BOE declaration."})
    return JsonResponse({"valid": True, "ucr_no": ucr.ucr_no, "idf_no": idf.application_no})


def _code_and_name(value, names):
    """(code, name) from a stored "[CODE] Name", "CODE, Name" or bare "CODE"; ``names`` gives a bare code's name."""
    value = str(value or "").strip()
    if value.startswith("[") and "]" in value:
        code, name = value[1:].split("]", 1)
        return code.strip(), name.strip()
    if ", " in value:
        code, name = value.split(", ", 1)
        return code.strip(), name.strip()
    return value, names(value) if value else ""


def _bl_lookup_row(bl):
    """One row of the BL/AWB tab's Transportation Information List, and the values it fills."""
    from .country_codes import COUNTRY_CODES
    from .models import CargoBl, CargoManifestEvent

    manifest = bl.manifest
    port = lambda code: getattr(PortCode.objects.filter(code__iexact=code).first(), "name", "")
    office = lambda code: getattr(CustomsOfficeCodeModel.objects.filter(code__iexact=code).first(), "name", "")
    country = lambda code: dict(COUNTRY_CODES).get(code.upper(), "")
    loading, discharge = _code_and_name(manifest.port_of_loading, port), _code_and_name(manifest.port_of_discharge, port)
    submitted = CargoManifestEvent.objects.filter(manifest=manifest, stage=1).first()
    manifest_date = timezone.localtime(submitted.at).strftime("%d/%m/%Y") if submitted else ""
    if bl.packing_type == CargoBl.PackingType.VEHICLE:
        containers = [{"packing": "V", "number": vin, "size": "", "seal": ""} for vin in bl.vins]
    else:
        containers = [{"packing": "C", "number": row.get("number", ""), "size": row.get("size", ""), "seal": row.get("seal", "")}
                      for row in bl.container_list]
    return {
        "bl_no": bl.number, "manifest_no": manifest.number, "manifest_date": manifest_date,
        "transport_mode": "10, Sea Transport", "vessel_name": manifest.vessel_name,
        "ports": f"{loading[0]} / {discharge[0]}",
        "warehouse": f"{bl.delivery_code}, {bl.delivery_name}" if bl.delivery_name else bl.delivery_code,
        "fill": {
            "manifest_no": manifest.number, "bl_awb_no": bl.number, "manifest_date": manifest_date,
            "office": _code_and_name(manifest.customs_office, office),
            "location": [bl.delivery_code, bl.delivery_name],
            "vessel_name": manifest.vessel_name, "voyage_no": manifest.voyage_no,
            "nationality": _code_and_name(manifest.vessel_nationality, country),
            "port_of_loading": loading, "place_of_landing": discharge,
            "gross_weight": str(bl.gross_weight), "net_weight": str(bl.net_weight or ""),
            "package_unit": bl.package_unit, "package_count": bl.packages,
            "containers": containers,
        },
    }


@simulator_access_required
@require_GET
def boe_bl_lookup(request):
    """The BL/AWB tab's Click to select list: submitted BLs by BL No. and Manifest No. (2026-12-17)."""
    from .cargo_tracking import visible_bls

    bl_no = request.GET.get("bl", "").strip().upper()[:40]
    manifest_no = request.GET.get("mn", "").strip().upper()[:24]
    if not bl_no:  # BL No. is always needed (Manifest No. too under DPM, checked on the page)
        return JsonResponse({"results": []})
    # A BL is listed once it is submitted (master or house).
    bls = visible_bls(request.user).filter(events__stage__in=(1, 3)).distinct().select_related("manifest")
    if bl_no:
        bls = bls.filter(number__icontains=bl_no)
    if manifest_no:
        bls = bls.filter(manifest__number__icontains=manifest_no)
    return JsonResponse({"results": [_bl_lookup_row(bl) for bl in bls.order_by("manifest__number", "sequence")[:50]]})


BOE_VALUATION_METHODS = (
    "1. Transaction Value",
    "2. Transaction Value of Identical Goods",
    "3. Transaction Value of Similar Goods",
    "4. Deductive Value",
    "5. Computed Value",
    "6. Fall-back Value",
)

# The HS code determines which MDA (Government agency) document an item needs.
# Once an item's HS prefix calls for an MDA, that agency's permit moves from the
# user defined annexed list (attached to the UCR but not related to the item)
# into the item's system defined annexed list.
HS_ANNEXED_REQUIREMENTS = (
    # (HS prefix, MDA code, document description)
    #
    # FDA — Food and Drugs Authority: processed food, beverages, drugs,
    # cosmetics/toiletries, household chemical products, medical devices.
    ("02", "FDA", "FDA PERMIT - PROCESSED MEAT PRODUCTS"),
    ("03", "FDA", "FDA PERMIT - FISH AND FISHERY PRODUCTS"),
    ("04", "FDA", "FDA PERMIT - DAIRY PRODUCTS"),
    ("09", "FDA", "FDA PERMIT - COFFEE, TEA AND SPICES"),
    ("15", "FDA", "FDA PERMIT - EDIBLE OILS AND FATS"),
    ("16", "FDA", "FDA PERMIT - PREPARED MEAT AND FISH"),
    ("17", "FDA", "FDA PERMIT - SUGARS AND CONFECTIONERY"),
    ("18", "FDA", "FDA PERMIT - COCOA PREPARATIONS"),
    ("19", "FDA", "FDA PERMIT - CEREAL AND INFANT FOOD"),
    ("20", "FDA", "FDA PERMIT - PREPARED FRUITS AND VEGETABLES"),
    ("21", "FDA", "FDA PERMIT - MISCELLANEOUS FOOD PREPARATIONS"),
    ("22", "FDA", "FDA PERMIT - BEVERAGES (INCL. ALCOHOLIC)"),
    ("30", "FDA", "FDA PERMIT - PHARMACEUTICALS"),
    ("33", "FDA", "FDA PERMIT - COSMETICS AND PERFUMERY"),
    ("34", "FDA", "FDA PERMIT - SOAPS AND DETERGENTS"),
    ("4014", "FDA", "FDA PERMIT - HYGIENIC RUBBER ARTICLES"),
    ("4015", "FDA", "FDA PERMIT - RUBBER / MEDICAL CONSUMABLES"),
    ("9018", "FDA", "FDA PERMIT - MEDICAL INSTRUMENTS"),
    ("9019", "FDA", "FDA PERMIT - THERAPEUTIC RESPIRATORY DEVICES"),
    ("9020", "FDA", "FDA PERMIT - BREATHING APPARATUS"),
    ("9021", "FDA", "FDA PERMIT - ORTHOPAEDIC IMPLANTS"),
    ("9022", "FDA", "FDA PERMIT - MEDICAL IMAGING EQUIPMENT"),
    #
    # GSA — Ghana Standards Authority: regulated industrial and consumer goods.
    ("1704", "GSA", "GSA CONFORMITY CERTIFICATE - SUGAR CONFECTIONERY"),
    ("2523", "GSA", "GSA CEMENT CERTIFICATION"),
    ("4011", "GSA", "GSA CONFORMITY CERTIFICATE - NEW PNEUMATIC TYRES"),
    ("6506", "GSA", "GSA CONFORMITY CERTIFICATE - SAFETY HEADGEAR"),
    ("7214", "GSA", "GSA CONFORMITY CERTIFICATE - REINFORCING STEEL BARS"),
    ("7311", "GSA", "GSA CONFORMITY CERTIFICATE - GAS CYLINDERS"),
    ("8507", "GSA", "GSA CONFORMITY CERTIFICATE - ELECTRIC ACCUMULATORS"),
    ("8516", "GSA", "GSA CONFORMITY CERTIFICATE - HOUSEHOLD ELECTRICALS"),
    ("8536", "GSA", "GSA CONFORMITY CERTIFICATE - SWITCHGEAR"),
    ("8544", "GSA", "GSA CONFORMITY CERTIFICATE - ELECTRICAL CABLES"),
    ("9405", "GSA", "GSA CONFORMITY CERTIFICATE - LUMINAIRES"),
    ("9503", "GSA", "GSA CONFORMITY CERTIFICATE - TOYS"),
    #
    # EPA — Environmental Protection Agency: industrial chemicals,
    # fertilizers, pesticides, energy / e-waste regulated equipment.
    ("28", "EPA", "EPA PERMIT - INORGANIC CHEMICALS"),
    ("29", "EPA", "EPA PERMIT - ORGANIC CHEMICALS"),
    ("31", "EPA", "EPA PERMIT - FERTILIZERS"),
    ("3808", "EPA", "EPA PERMIT - PESTICIDES AND FUMIGANTS"),
    ("8418", "EPA", "EPA PERMIT - REFRIGERATION EQUIPMENT"),
    ("8471", "EPA", "EPA PERMIT - E-WASTE (COMPUTING MACHINES)"),
    ("8517", "EPA", "EPA PERMIT - E-WASTE (COMMUNICATION DEVICES)"),
    ("8528", "EPA", "EPA PERMIT - E-WASTE (DISPLAY MONITORS)"),
    #
    # DVLA — vehicle-specific approvals.
    ("8703", "DVLA", "DVLA VEHICLE APPROVAL"),
)

# Item tab field caps: (whitelisted key, max stored length).
BOE_ITEM_FIELD_LIMITS = {
    "regime": 12, "hs_code": 24, "description": 500, "cpc": 12, "state_of_goods": 24,
    "zone": 8, "country_of_origin": 2, "volume": 20, "package_unit": 12, "package_quantity": 20,
    "gross_weight": 20, "net_weight": 20, "item_quantity": 20, "item_quantity_unit": 12,
    "sup_unit_1": 20, "sup_unit_2": 20, "unit_fob_fcy": 20, "unit_fob_ncy": 20,
    "fob_fcy": 20, "fob_ncy": 20, "freight_fcy": 20, "freight_ncy": 20,
    "insurance_fcy": 20, "insurance_ncy": 20, "other_costs_fcy": 20, "other_costs_ncy": 20,
    "customs_value_fcy": 20, "customs_value_ncy": 20,
    "valuation_method": 60, "vehicle_indicator": 1,
    # Vehicle Information (2026-12-19, scenarios/vehicle.py).
    **{key: 500 if key == "special_features" else 120 for key in vehicle.VEHICLE_KEYS},
}
BOE_ITEM_NUMERIC_FIELDS = ("volume", "package_quantity", "gross_weight", "net_weight", "item_quantity",
                           "unit_fob_fcy", "unit_fob_ncy", "fob_fcy", "fob_ncy", "freight_fcy", "freight_ncy",
                           "insurance_fcy", "insurance_ncy", "other_costs_fcy", "other_costs_ncy",
                           "customs_value_fcy", "customs_value_ncy")
BOE_MAX_ITEMS = 200


def _boe_number(value):
    """Tolerant numeric parse for BOE item fields (accepts thousands separators); None when blank/invalid."""
    if value is None:
        return None
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    try:
        return Decimal(text)
    except Exception:
        return None


def _boe_fmt_money(value):
    number = _boe_number(value)
    if number is None:
        return ""
    return f"{number.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,.2f}"


def _boe_fmt_weight(value):
    number = _boe_number(value)
    if number is None:
        return ""
    return f"{number.quantize(Decimal('0.001'), rounding=ROUND_HALF_UP):,.3f}".rstrip("0").rstrip(".")


def _boe_item_no(item, index):
    return str((item or {}).get("item_no") or f"{index + 1:04d}").strip() or f"{index + 1:04d}"


def _boe_short_valuation(method):
    """List/summary display drops the leading choice number ("1. Transaction Value" -> "Transaction Value")."""
    text = str(method or "").strip()
    return text.split(". ", 1)[1] if ". " in text[:3] else text


def _boe_renumber_items(items):
    for index, item in enumerate(items):
        if isinstance(item, dict):
            item["item_no"] = f"{index + 1:04d}"


def _boe_annexed_documents(declaration):
    """System vs user defined annexed (MDA) documents for every BOE item.

    The HS code calls the shot: an item whose HS prefix matches an entry in
    HS_ANNEXED_REQUIREMENTS gets that MDA as a system defined annexed document
    (reference = the matching non-draft MDA application number under the UCR,
    blank until the applicant files it). The UCR's remaining non-draft, non-MOTI
    MDA requests stay user defined, together with the item's manual rows.
    """
    items = (declaration.form_data or {}).get("items") or []
    mda_requests = list(
        MdaConsignmentRequest.objects
        .filter(consignment_application__ucr=declaration.ucr)
        .exclude(mda__code="MOTI")
        .exclude(status=MdaStatus.DRAFT)
        .select_related("mda", "application")
        .order_by("created_at")
    )
    references = {}
    for request in mda_requests:
        references.setdefault((request.mda.code or "").strip().upper(), []).append(request.application_no)
    called_for = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        hs_code = str(item.get("hs_code", "") or "").strip().upper()
        for prefix, mda_code, _description in HS_ANNEXED_REQUIREMENTS:
            if hs_code.startswith(prefix.upper()):
                called_for.add(mda_code.upper())
    annexed = {}
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            annexed[index] = {"system": [], "user": []}
            continue
        hs_code = str(item.get("hs_code", "") or "").strip().upper()
        system = [
            {"code": mda_code, "description": description, "requirement": "Y",
             "reference": ", ".join(references.get(mda_code.upper(), []))}
            for prefix, mda_code, description in HS_ANNEXED_REQUIREMENTS
            if hs_code.startswith(prefix.upper())
        ]
        user = [
            {"code": request.mda.code, "description": request.application.name, "requirement": "Y",
             "reference": request.application_no, "manual": False}
            for request in mda_requests
            if (request.mda.code or "").strip().upper() not in called_for
        ]
        for row in (item.get("annexed_manual") or [])[:50]:
            if not isinstance(row, dict):
                continue
            user.append({
                "code": str(row.get("code", "") or "").strip()[:24],
                "description": str(row.get("description", "") or "").strip()[:240],
                "requirement": str(row.get("requirement", "") or "Y").strip()[:8] or "Y",
                "reference": str(row.get("reference", "") or "").strip()[:100],
                "manual": True,
            })
        annexed[index] = {"system": system, "user": user}
    return annexed


@simulator_access_required
@require_POST
def boe_create(request):
    """Create a BOE declaration from a reuse document; a UCR can only be declared once."""
    from .demonstration_mda_boe import create_demonstration_boe, demonstration_mda_boe_applies

    if demonstration_mda_boe_applies(request):
        return create_demonstration_boe(request)
    payload = json.loads(request.body.decode("utf-8") or "{}") if request.body else {}
    reuse = str(payload.get("reuse", "")).strip().upper()
    if reuse != "IDF":
        return JsonResponse({"error": "Only the IDF reuse document is available in this training step."}, status=400)
    idf_number = str(payload.get("idf_number", "")).strip()
    idf = (MdaConsignmentRequest.objects
           .filter(application_no__iexact=idf_number, mda__code="MOTI")
           .select_related("consignment_application__ucr")
           .first())
    if idf is None:
        return JsonResponse({"error": "The IDF number is not valid. Check it and try again."}, status=400)
    regime = str(payload.get("regime", "")).strip().upper()[:2]
    cpc = str(payload.get("cpc", "")).strip().upper()[:12]
    zone = str(payload.get("zone", "")).strip().upper()[:3]
    if not CustomsRegime.objects.filter(code=regime, is_active=True).exists():
        return JsonResponse({"error": "Select a valid regime before creating the declaration."}, status=400)
    if not cpc:
        return JsonResponse({"error": "Select the CPC code before creating the declaration."}, status=400)
    if not CustomsProcedureCode.objects.filter(code=cpc, is_active=True, regime__code=regime, regime__is_active=True).exists():
        return JsonResponse({"error": "The CPC code is not valid for the selected regime. Check it and try again."}, status=400)
    if not zone:
        return JsonResponse({"error": "Select the zone before creating the declaration."}, status=400)
    if zone not in dict(CUSTOMS_ZONES):
        return JsonResponse({"error": "The zone is not valid. Check it and try again."}, status=400)
    clearance_plan = str(payload.get("clearance_plan", "")).strip().upper()
    if clearance_plan not in CL_PLANS:
        return JsonResponse({"error": "Select the CL. Plan before creating the declaration."}, status=400)
    ucr = idf.consignment_application.ucr
    if BoeDeclaration.objects.filter(ucr=ucr).exists():
        return JsonResponse({"error": "This UCR has already been used in a BOE declaration."}, status=400)
    declaration = BoeDeclaration.objects.create(
        owner=request.user,
        idf=idf,
        ucr=ucr,
        regime=regime,
        cpc=cpc,
        zone=zone,
        form_data=json.loads(json.dumps(_application_record_payload(idf.consignment_application), cls=DjangoJSONEncoder)),
        job_no=allocate_job_number(ucr.declarant_code),
    )
    declaration.form_data["clearance_plan"] = clearance_plan
    idf_payment = str((idf.form_data or {}).get("mode_of_payment_cd", "") or "")
    if idf_payment in dict(MODE_OF_PAYMENT_OPTIONS):
        declaration.form_data["mode_of_payment_cd"] = idf_payment
    # The USD rate of the day prices USD charges on a BOE in another currency.
    declaration.form_data["usd_rate"] = current_rates()["USD"]
    # eDocuments already attached to the UCR start as user-defined documents.
    declaration.form_data["user_documents_manual"] = boe_user_documents_from_ucr(ucr)
    declaration.save(update_fields=("form_data",))
    return JsonResponse({"url": reverse("boe-declaration", args=(declaration.pk,)), "job_no": declaration.job_no})


@simulator_access_required
def boe_declaration(request, declaration_id):
    """The tabbed BOE declaration; tab visibility follows the declaration status."""
    refresh_if_due()
    declaration = get_object_or_404(
        BoeDeclaration.objects.select_related("ucr", "idf__consignment_application"),
        pk=declaration_id, owner=request.user,
    )
    update_bills(declaration)
    return render_student_page(request, "scenarios/boe_declaration.html", _boe_declaration_context(declaration))


@simulator_access_required
@require_GET
def boe_print(request, declaration_id):
    """The training Bill of Entry (PDF): a draft copy, or the BOE in its current state."""
    declaration = get_object_or_404(
        BoeDeclaration.objects.select_related("ucr", "idf__consignment_application"),
        pk=declaration_id, owner=request.user,
    )
    pdf = build_training_boe_pdf(_boe_declaration_context(declaration), _boe_assessed_figures(declaration), declaration.current_state)
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="training-boe-{declaration.declaration_no or declaration.job_no}.pdf"'
    response["Cache-Control"] = "private, no-store"
    return response


def _boe_declaration_context(declaration):
    """Everything the declaration page and its printout show."""
    data = declaration.form_data or {}
    items = data.get("items") or []
    hs_codes = [str(item.get("hs_code", "")).strip() for item in items]
    status = declaration.status

    regime_name = CustomsRegime.objects.filter(code=declaration.regime).values_list("name", flat=True).first() or ""
    country = lambda code: f"{code}, {COUNTRY_DISPLAY_NAMES.get((code or '').strip().upper(), '')}" if code else ""

    def split_party(value):
        value = (value or "").strip()
        if ", " in value:
            code, name = value.split(", ", 1)
            return code, name
        return value, ""

    is_draft = declaration.status == BoeDeclaration.Status.DRAFT
    importer_code, importer_name = split_party(data.get("importer.code"))
    if consignee_same := bool(data.get("consignee_same")):
        consignee_code, consignee_name = importer_code, importer_name
    else:
        consignee_code, consignee_name = split_party(data.get("consignee.code"))
    taxpayer = data.get("taxpayer") or "importer"
    taxpayer_codes = {
        "importer": importer_code,
        "consignee": consignee_code,
        "declarant": declaration.ucr.provider_code,
    }
    doc_date = timezone.localtime(declaration.created_at)
    # The first payment falls due when the exchange rate in force runs out
    # (the Monday before the next Tuesday's rates). Until the BOE is paid the
    # date moves on each week; once paid it stays at the week it was paid in.
    paid_at = (declaration.bills.filter(kind=BoeBill.Kind.GENERAL, received_at__isnull=False)
               .order_by("received_at").values_list("received_at", flat=True).first())
    expiry_date = rate_valid_until(paid_at or timezone.now())
    general_values = {
        "job_no": declaration.job_no,
        "boe_no": declaration.declaration_no,
        "ucr_no": declaration.ucr.ucr_no,
        "regime": declaration.regime + (f" — {regime_name}" if regime_name else ""),
        "customs_office": data.get("customs_office", ""),
        "customs_office_code": str(data.get("customs_office", "") or "").replace(",", " ").split(" ", 1)[0].strip(),
        "customs_office_name": (str(data.get("customs_office", "") or "").replace(",", " ").split(" ", 1)[1:] or [""])[0].strip(),
        "form_type": data.get("declaration_form_type", "G"),
        "user_reference": data.get("user_reference") or declaration.ucr.user_reference or "",
        "doc_date": doc_date.strftime("%d/%m/%Y"),
        "cl_plan": boe_cl_plan(data) or "DPM",
        "cl_plan_name": CL_PLANS[boe_cl_plan(data) or "DPM"],
        "expiry_date": expiry_date.strftime("%d/%m/%Y"),
        "dec_date": timezone.localtime(declaration.submitted_at).strftime("%d/%m/%Y") if declaration.submitted_at else "",
        "exporter_name": data.get("exporter.name", ""),
        "exporter_country": country(data.get("exporter.physical_country")),
        "exporter_address": data.get("exporter.physical_address", ""),
        "importer_country": country(data.get("importer.physical_country")),
        "importer_address": data.get("importer.physical_address", ""),
        "consignee_address": data.get("consignee.physical_address", ""),
        "taxpayer_code": taxpayer_codes.get(taxpayer, ""),
        "declarant_tin": declaration.ucr.provider_code,
        "declarant_code": declaration.ucr.declarant_code,
        "declarant_name": declaration.ucr.provider_name,
        "declarant_address": declaration.ucr.provider_address,
    }

    def _dec(value):
        try:
            return Decimal(str(value or "0"))
        except Exception:
            return Decimal("0")

    fob_fcy = _dec(data.get("fob_fcy"))
    freight_fcy = _dec(data.get("freight_fcy"))
    insurance_fcy = _dec(data.get("insurance_fcy"))
    other_fcy = _dec(data.get("other_costs_fcy"))
    fob_ncy = _dec(data.get("fob_ncy"))
    freight_ncy = _dec(data.get("freight_ncy"))
    insurance_ncy = _dec(data.get("insurance_ncy"))
    other_ncy = _dec(data.get("other_costs_ncy"))
    invoice_fcy = _q2(fob_fcy + freight_fcy + insurance_fcy + other_fcy)
    invoice_ncy = _q2(fob_ncy + freight_ncy + insurance_ncy + other_ncy)
    if data.get("boe_invoice_fcy") not in (None, ""):
        invoice_fcy = _q2(_dec(data.get("boe_invoice_fcy")))
        invoice_ncy = _q2(_dec(data.get("boe_invoice_ncy")))
    invoice_values = {
        "delivery_term": data.get("delivery_term", ""),
        "country_of_delivery": data.get("invoice_country_of_delivery") or data.get("importer.physical_country", ""),
        "delivery_place": data.get("invoice_delivery_place", ""),
        "currency": data.get("currency", ""),
        "currency_code": str(data.get("currency", "") or "").split(",", 1)[0].strip().upper(),
        "currency_name": CURRENCY_NAMES.get(str(data.get("currency", "") or "").split(",", 1)[0].strip().upper(), ""),
        "exchange_rate": data.get("exchange_rate", ""),
        "fob_fcy": fob_fcy, "fob_ncy": fob_ncy,
        "freight_fcy": freight_fcy, "freight_ncy": freight_ncy,
        "insurance_fcy": insurance_fcy, "insurance_ncy": insurance_ncy,
        "other_fcy": other_fcy, "other_ncy": other_ncy,
        "invoice_fcy": invoice_fcy, "invoice_ncy": invoice_ncy,
        "mode_of_payment": data.get("mode_of_payment_cd", "01"),
    }
    bl = data.get("bl") or {}
    item_gross = sum((float(str(item.get("gross_weight", "") or 0) or 0) for item in items), 0.0)
    item_net = sum((float(str(item.get("net_weight", "") or 0) or 0) for item in items), 0.0)
    item_packages = sum((float(str(item.get("package_quantity", "") or 0) or 0) for item in items), 0.0)
    item_package_unit = (items[0].get("package_unit", "") if items else "") or "PK"
    bl_values = {
        "manifest_no": bl.get("manifest_no", data.get("manifest_no", "")),
        "bl_awb_no": bl.get("bl_awb_no", data.get("bl_awb_no", "")),
        "manifest_date": bl.get("manifest_date", ""),
        "customs_area": bl.get("customs_area", ""),
        "location_code": bl.get("location_code", ""),
        "location_name": bl.get("location_name", ""),
        "vessel_name": bl.get("vessel_name", data.get("vessel_name", "")),
        "voyage_no": bl.get("voyage_no", data.get("voyage_no", "")),
        "manifest_freight": bl.get("manifest_freight", ""),
        "nationality": bl.get("nationality", ""),
        "port_of_loading": bl.get("port_of_loading", data.get("port_departure", "")),
        "place_of_landing": bl.get("place_of_landing", ""),
        "etd": bl.get("etd", ""),
        "gross_weight": bl.get("gross_weight") or f"{item_gross:g}",
        "net_weight": bl.get("net_weight") or f"{item_net:g}",
        "package_unit": bl.get("package_unit", item_package_unit),
        "package_count": bl.get("package_count") or f"{item_packages:g}",
        "volume": bl.get("volume", ""),
        "consignment_country": bl.get("consignment_country", ""),
        "consignment_date": bl.get("consignment_date", ""),
        "container_indicator": bl.get("container_indicator", ""),
        "risk_level": bl.get("risk_level", ""),
        "marks_numbers": bl.get("marks_numbers", data.get("marks_numbers", "")),
        "container_category": bl.get("container_category", ""),
        "containers_20": bl.get("containers_20", data.get("containers_up_to_20", 0)),
        "containers_30": bl.get("containers_30", data.get("containers_30_plus", 0)),
        "containers_cars": bl.get("containers_cars", 0),
    }
    containers = data.get("containers") or []
    ports = list(PortCode.objects.filter(is_active=True).values_list("code", "name")[:200])

    ucr_documents = {str(doc.get("code", "")).strip(): doc for doc in (declaration.ucr.documents or [])}
    idf_numbers = list(MdaConsignmentRequest.objects
                       .filter(consignment_application__ucr=declaration.ucr, mda__code="MOTI")
                       .exclude(status=MdaStatus.DRAFT)
                       .values_list("application_no", flat=True))
    invoice_doc = ucr_documents.get("003", {})
    bl_doc = ucr_documents.get("005", {})
    packing_doc = ucr_documents.get("021", {})
    system_documents = [
        {"code": "003", "name": "INVOICE", "requirement": "Y",
         "reference": str(invoice_doc.get("reference", "") or ""), "manual": False},
        {"code": "005", "name": "BILL OF LADING /AIRWAYBILL", "requirement": "Y",
         "reference": str(bl_doc.get("reference", "") or ""), "manual": False},
        {"code": "017", "name": "IMPORT DECLARATION FORM", "requirement": "Y",
         "reference": ", ".join(idf_numbers), "manual": False},
        {"code": "021", "name": "PACKING LIST", "requirement": "Y",
         "reference": str(packing_doc.get("reference", "") or ""), "manual": False},
        {"code": "025", "name": "INCOME TAX CLEARANCE CERTIFICATE", "requirement": "Y",
         "reference": data.get("income_tax_reference", "NA"), "manual": True},
        {"code": "UCR", "name": "UCR(Unique Consgn. Ref')", "requirement": "Y",
         "reference": declaration.ucr.ucr_no, "manual": False},
    ]
    saved_refs = data.get("system_document_refs") or {}
    for doc in system_documents:
        if not doc["manual"] and doc["code"] in saved_refs:
            doc["reference"] = saved_refs[doc["code"]]
    # Both tables come from the UCR's eDocuments: the required ones fill the
    # system table, every other eDocument starts as a user-defined row until
    # the user saves their own list.
    document_names = dict(boe_document_codes())
    ucr_document_items = [
        [str(doc.get("code", "")).strip(),
         document_names.get(str(doc.get("code", "")).strip(), str(doc.get("name", "")).upper()),
         str(doc.get("reference", "") or "")]
        for doc in (declaration.ucr.documents or []) if isinstance(doc, dict) and str(doc.get("code", "")).strip()
    ]
    if "user_documents_manual" in data:
        user_rows = [row for row in (data.get("user_documents_manual") or []) if isinstance(row, dict)]
    else:
        user_rows = boe_user_documents_from_ucr(declaration.ucr)
    user_documents = [
        {"code": row.get("code", ""), "name": row.get("description", ""), "requirement": row.get("requirement", "Y"),
         "reference": row.get("reference", ""), "manual": True}
        for row in user_rows
    ]
    delivery_term_options = [
        ("CFR", "CFR, COST & FREIGHT"), ("CIF", "CIF, COST, INSURANCE & FREIGHT"),
        ("CIP", "CIP, CARRIAGE AND INSURANCE PAID TO"), ("CPT", "CPT, CARRIAGE PAID TO"),
        ("DAF", "DAF, DELIVERED AT FRONTIER"), ("DAP", "DAP, DELIVERED AT PLACE"),
        ("DDP", "DDP, DELIVERED DUTY PAID"), ("DAT", "DAT, DELIVERED AT TERMINAL"),
        ("DDU", "DDU, DELIVERED DUTY UNPAID"), ("DEQ", "DEQ, DELIVERED EX QUAYS"),
        ("DES", "DES, DELIVERED EX SHIP"), ("EXW", "EXW, EX WORKS"),
        ("FAS", "FAS, FREE ALONGSIDE SHIP"), ("FCA", "FCA, FREE CARRIER"),
        ("FOB", "FOB, FREE ON BOARD"), ("ZZZ", "ZZZ, OTHER"),
    ]
    mode_of_payment_options = MODE_OF_PAYMENT_OPTIONS
    invoice = [
        ("Delivery Term", data.get("delivery_term", "")),
        ("Currency", data.get("currency", "")),
        ("Exchange Rate", data.get("exchange_rate", "")),
        ("FOB FCY", data.get("fob_fcy", "")),
        ("FOB Ncy", data.get("fob_ncy", "")),
        ("Freight Ncy", data.get("freight_ncy", "")),
        ("Insurance Ncy", data.get("insurance_ncy", "")),
        ("Customs Value Ncy", data.get("customs_value_ncy", "")),
    ]

    # --- Item tab: list rows, totals, per-item detail forms, annexed documents ---
    # The Item List shows amounts as 0.00 and weights as 0.0000, as ICUMS.
    def _list_money(value):
        return _boe_fmt_money(value) or "0.00"

    def _list_weight(value):
        number = _boe_number(value)
        return f"{(number or Decimal('0')).quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP):,.4f}"

    def _sum_item_column(key, money=True):
        numbers = [number for number in (_boe_number(item.get(key)) for item in items if isinstance(item, dict)) if number is not None]
        total = sum(numbers, Decimal("0"))
        return _list_money(total) if money else _list_weight(total)

    item_rows = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        item_rows.append({
            "index": index,
            "item_no": _boe_item_no(item, index),
            "hs_code": str(item.get("hs_code", "") or ""),
            "cpc": str(item.get("cpc", "") or declaration.cpc or ""),
            "valuation_method": _boe_short_valuation(item.get("valuation_method")) or "Transaction Value",
            "gross_weight": _list_weight(item.get("gross_weight")),
            "net_weight": _list_weight(item.get("net_weight")),
            "fob_fcy": _list_money(item.get("fob_fcy")),
            "freight_fcy": _list_money(item.get("freight_fcy")),
            "insurance_fcy": _list_money(item.get("insurance_fcy")),
            "other_costs_fcy": _list_money(item.get("other_costs_fcy")),
            "customs_value_fcy": _list_money(item.get("customs_value_fcy")),
            "customs_value_ncy": _list_money(item.get("customs_value_ncy")),
        })
    item_totals = {
        "gross_weight": _sum_item_column("gross_weight", money=False),
        "net_weight": _sum_item_column("net_weight", money=False),
        "fob_fcy": _sum_item_column("fob_fcy"),
        "freight_fcy": _sum_item_column("freight_fcy"),
        "insurance_fcy": _sum_item_column("insurance_fcy"),
        "other_costs_fcy": _sum_item_column("other_costs_fcy"),
        "customs_value_fcy": _sum_item_column("customs_value_fcy"),
        "customs_value_ncy": _sum_item_column("customs_value_ncy"),
    }

    item_annexed = _boe_annexed_documents(declaration)
    item_details = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        cpc_code = str(item.get("cpc", "") or declaration.cpc or "").strip()
        cpc_description = ""
        if cpc_code:
            cpc_description = (CustomsProcedureCode.objects
                               .filter(code=cpc_code)
                               .values_list("description", flat=True).first() or "")
        state_of_goods = str(item.get("state_of_goods", "") or "").strip().upper()
        annexed = item_annexed.get(index, {"system": [], "user": []})
        item_details.append({
            "index": index,
            "is_vehicle": vehicle.is_vehicle_hs(item.get("hs_code")),
            "vehicle_json": json.dumps({key: str(item.get(key) or "") for key in vehicle.VEHICLE_KEYS}),
            "item_no": _boe_item_no(item, index),
            "regime": general_values["regime"],
            "hs_code": str(item.get("hs_code", "") or ""),
            "description": str(item.get("description", "") or ""),
            "cpc": cpc_code,
            "cpc_description": cpc_description,
            "hs_description": (GhanaHSCode.objects.filter(code=str(item.get("hs_code", "") or "").strip())
                               .values_list("description", flat=True).first() or "") if str(item.get("hs_code", "") or "").strip() else "",
            "zone_name": dict(CUSTOMS_ZONES).get(str(item.get("zone", "") or declaration.zone or "").upper(), ""),
            "currency_code": (str(item.get("currency", "") or data.get("currency", "") or "USD").split(",", 1)[0].strip().upper()),
            "currency_name": CURRENCY_NAMES.get(str(item.get("currency", "") or data.get("currency", "") or "USD").split(",", 1)[0].strip().upper(), ""),
            "state_is_old": state_of_goods.startswith(("02", "OLD", "USED")),
            "zone": str(item.get("zone", "") or declaration.zone or ""),
            "country_of_origin": str(item.get("country_of_origin", "") or item.get("origin_country", "") or ""),
            "volume": str(item.get("volume", "") or ""),
            "package_unit": str(item.get("package_unit", "") or "PK"),
            "package_quantity": str(item.get("package_quantity", "") or ""),
            "gross_weight": str(item.get("gross_weight", "") or ""),
            "net_weight": str(item.get("net_weight", "") or ""),
            "item_quantity": str(item.get("item_quantity", "") or item.get("quantity", "") or ""),
            "item_quantity_unit": str(item.get("item_quantity_unit", "") or item.get("quantity_unit", "") or "KGM"),
            "sup_unit_1": str(item.get("sup_unit_1", "") or ""),
            "sup_unit_2": str(item.get("sup_unit_2", "") or ""),
            "currency": str(item.get("currency", "") or data.get("currency", "") or "USD"),
            "exchange_rate": str(item.get("exchange_rate", "") or data.get("exchange_rate", "") or ""),
            "unit_fob_fcy": str(item.get("unit_fob_fcy", "") or ""),
            "unit_fob_ncy": str(item.get("unit_fob_ncy", "") or ""),
            "fob_fcy": str(item.get("fob_fcy", "") or ""),
            "fob_ncy": str(item.get("fob_ncy", "") or ""),
            "freight_fcy": str(item.get("freight_fcy", "") or ""),
            "freight_ncy": str(item.get("freight_ncy", "") or ""),
            "insurance_fcy": str(item.get("insurance_fcy", "") or ""),
            "insurance_ncy": str(item.get("insurance_ncy", "") or ""),
            "other_costs_fcy": str(item.get("other_costs_fcy", "") or ""),
            "other_costs_ncy": str(item.get("other_costs_ncy", "") or ""),
            "customs_value_fcy": str(item.get("customs_value_fcy", "") or ""),
            "customs_value_ncy": str(item.get("customs_value_ncy", "") or ""),
            "valuation_method": str(item.get("valuation_method", "") or BOE_VALUATION_METHODS[0]),
            "vehicle_indicator": str(item.get("vehicle_indicator", "") or "N"),
            "taxes": [tax for tax in (item.get("user_taxes") or []) if isinstance(tax, dict)],
            "annexed_system": annexed["system"],
            "annexed_user": annexed["user"],
        })

    # --- Summary tab context (shared contract with the summary panel) ---
    summary_header = {
        "job_no": declaration.job_no,
        "regime": general_values["regime"],
        "boe_no": declaration.declaration_no,
        "submission_date": timezone.localtime(declaration.submitted_at).strftime("%d/%m/%Y") if declaration.submitted_at else "",
        "status": declaration.status_code_display,
        "processing_status": "",
        "manifest_no": bl_values["manifest_no"],
        "bl_awb_no": bl_values["bl_awb_no"],
    }
    user_tax_rows = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        for tax in (item.get("user_taxes") or []):
            if not isinstance(tax, dict):
                continue
            raw_amount = str(tax.get("amount", "") or "")
            user_tax_rows.append({
                "item_no": _boe_item_no(item, index),
                "code": str(tax.get("code", "") or ""),
                "name": str(tax.get("name", "") or ""),
                "amount": _boe_fmt_money(raw_amount) if _boe_number(raw_amount) is not None else raw_amount,
            })
    summary_items = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        summary_items.append({
            "item_no": _boe_item_no(item, index),
            "hs_code": str(item.get("hs_code", "") or ""),
            "cpc": str(item.get("cpc", "") or ""),
            "valuation_method": _boe_short_valuation(item.get("valuation_method")) or "Transaction Value",
            "gross_weight": _list_weight(item.get("gross_weight")),
            "net_weight": _list_weight(item.get("net_weight")),
            "fob_fcy": _list_money(item.get("fob_fcy")),
            "freight_fcy": _list_money(item.get("freight_fcy")),
            "insurance_fcy": _list_money(item.get("insurance_fcy")),
            "other_costs_fcy": _list_money(item.get("other_costs_fcy")),
            "customs_value_fcy": _list_money(item.get("customs_value_fcy")),
            "customs_value_ncy": _list_money(item.get("customs_value_ncy")),
        })
    summary_item_totals = {"item_no": "", "hs_code": "", "cpc": "", "valuation_method": "", **item_totals}

    # Summary tab values written as ICUMS shows them: "CODE, Name" pairs,
    # amounts with commas, weights to two places.
    def _code_name(code, name):
        code, name = str(code or "").strip(), str(name or "").strip()
        return f"{code}, {name}" if code and name else code or name

    def _pair_from_stored(value, names):
        text = str(value or "").strip()
        if not text or "," in text:
            return text
        return _code_name(text, names.get(text.upper(), ""))

    office_code, _, office_name = str(data.get("customs_office", "") or "").replace(",", " ").strip().partition(" ")
    area_code = str(bl_values.get("customs_area", "") or "").strip()
    area_name = (CustomsAreaCode.objects.filter(kind="area", code=area_code).values_list("name", flat=True).first() or "") if area_code else ""
    packing_names = {"E": "Empty Container", "C": "Container", "L": "Loose", "O": "Other", "V": "Vehicle"}
    currency_code = invoice_values["currency_code"]
    summary_display = {
        "customs_office": _code_name(office_code, office_name.strip()),
        "form_type": "R, Release Prior to BOE" if general_values.get("form_type") == "R" else "G, General",
        "customs_area": _code_name(area_code, area_name),
        "location": _code_name(bl_values.get("location_code"), bl_values.get("location_name")),
        "nationality": _pair_from_stored(bl_values.get("nationality"), COUNTRY_DISPLAY_NAMES),
        "consignment_country": _pair_from_stored(bl_values.get("consignment_country"), COUNTRY_DISPLAY_NAMES),
        "gross_weight": _boe_fmt_money(bl_values.get("gross_weight")),
        "net_weight": _boe_fmt_money(bl_values.get("net_weight")),
        "package_count": str(bl_values.get("package_count") or ""),
        "package_unit": str(bl_values.get("package_unit") or "").split(",", 1)[0].strip(),
        "containers": [{**container, "packing_label": _code_name(container.get("packing"), packing_names.get(str(container.get("packing", "")).upper(), ""))}
                       for container in containers if isinstance(container, dict)],
        "delivery_term": dict(delivery_term_options).get(str(invoice_values.get("delivery_term") or "").split(",", 1)[0].strip().upper(), invoice_values.get("delivery_term") or ""),
        "currency": _code_name(currency_code, invoice_values["currency_name"]),
        "currency_code": currency_code,
        **{key: _boe_fmt_money(invoice_values.get(key)) for key in (
            "fob_fcy", "fob_ncy", "freight_fcy", "freight_ncy", "insurance_fcy", "insurance_ncy",
            "other_fcy", "other_ncy", "invoice_fcy", "invoice_ncy")},
    }

    return {
        "declaration": declaration,
        "is_draft": is_draft,
        # Cancellation Request on the Summary tab, once assessed (2026-12-18).
        "can_request_cancellation": boe_cancellation.can_request(declaration),
        "cancellation_codes": boe_cancellation.CANCELLATION_CODES,
        "general_values": general_values,
        "taxpayer": taxpayer,
        "consignee_same": consignee_same,
        "importer_code": importer_code,
        "importer_name": importer_name,
        "consignee_code": consignee_code,
        "consignee_name": consignee_name,
        "bl_values": bl_values,
        "containers": containers,
        "ports": ports,
        "currency_items": [[code, CURRENCY_NAMES.get(code, ""), rate] for code, rate in rates_for(data.get("currency"), data.get("exchange_rate")).items()],
        "container_indicators": [
            ("G, G Indicator", "G, G Indicator"),
            ("F, F Indicator", "F, F Indicator"),
            ("L, L Indicator", "L, L Indicator"),
        ],
        "country_display_items": list(COUNTRY_DISPLAY_NAMES.items()),
        "invoice_fields": invoice,
        "invoice_values": invoice_values,
        "mode_of_payment_options": mode_of_payment_options,
        "delivery_term_options": delivery_term_options,
        "mode_of_payment_display": dict(mode_of_payment_options).get(invoice_values["mode_of_payment"], invoice_values["mode_of_payment"]),
        "system_documents": system_documents,
        "document_code_items": json.dumps(boe_document_codes()),
        "ucr_document_items": json.dumps(ucr_document_items),
        "mda_document_code_items": json.dumps(boe_mda_document_codes()),
        "user_documents": user_documents,
        "income_tax_reference": data.get("income_tax_reference", "NA"),
        "items": items,
        "item_rows": item_rows,
        "item_totals": item_totals,
        "item_details": item_details,
        "vehicle_fields": vehicle.layout(),
        "item_annexed": item_annexed,
        "valuation_methods": BOE_VALUATION_METHODS,
        "zone_items": json.dumps([[code, name] for code, name in CUSTOMS_ZONES]),
        "tax_code_items": json.dumps(BOE_USER_DEFINED_TAXES),
        "package_units": ["PK", "PACKAGE", "PARCEL", "PACKET"],
        "item_quantity_units": ["KGM", "LTR", "MTR", "NO", "SET"],
        "summary_header": summary_header,
        "user_tax_rows": user_tax_rows,
        "summary_display": summary_display,
        "summary_items": summary_items,
        "summary_item_totals": summary_item_totals,
        **_boe_tax_panel_context(declaration),
        **_boe_assessment_context(declaration),
        "objections": list(declaration.objections.select_related("replied_by").prefetch_related("files")),
        "customs_history": [] if is_draft else processing_history(declaration),
        # Read by the guided practical, which explains it (hybrid.CommonError); nothing is shown here.
        "sim_notice": QUERY_ACTION if not is_draft and query_waits_for_declarant(declaration) else "",
    }


def _boe_target_item(data, payload):
    """Resolve payload["index"] against form_data["items"]; returns (items, index, error_response)."""
    items = data.get("items")
    if not isinstance(items, list):
        items = []
        data["items"] = items
    items = [item if isinstance(item, dict) else {} for item in items]
    data["items"] = items
    index = payload.get("index")
    if not isinstance(index, int) or index < 0 or index >= len(items):
        return items, None, JsonResponse({"error": "Select the item to save before saving."}, status=400)
    return items, index, None


#: The clearance plans a BOE can be created under, as the Create BOE screen names them (2026-12-17).
CL_PLANS = {
    "PMD": "PMD, Pre-Manifest Declaration",
    "DPM": "DPM, Declaration Post-Manifest",
    "NBD": "NBD, Non BL(AWB) Declaration",
    "CGD": "CGD, Courier Goods Declaration",
}


def boe_cl_plan(data):
    """The BOE's clearance plan code. BOEs created before it was stored show DPM and are not checked."""
    return str((data or {}).get("clearance_plan") or "")


def boe_manifest_problem(declaration, data=None):
    """Why the BL/AWB tab can't be saved (or the BOE submitted) under its CL. Plan, or "" (2026-12-17).

    A BL is manifested for the BOE once Cargo Tracking has Carry In Terminal
    (final destination WTTMA1MPS3) or Gate In Confirm (every other one). DPM needs
    a manifested BL; PMD goes ahead without one. Once the BL is manifested,
    either plan needs its Manifest No.: the Cargo Reference No.'s first part,
    e.g. 26MAE000001. A BL/AWB No. not on any manifest counts as not manifested.
    """
    from .cargo_tracking import is_manifested, visible_bls

    data = declaration.form_data if data is None else data
    plan = boe_cl_plan(data)
    if plan not in ("DPM", "PMD"):
        return ""
    bl_values = (data or {}).get("bl") or {}
    bl_no = str(bl_values.get("bl_awb_no", (data or {}).get("bl_awb_no", "")) or "").strip()
    manifest_no = str(bl_values.get("manifest_no", (data or {}).get("manifest_no", "")) or "").strip().upper()
    if not bl_no:
        return ""
    bl = visible_bls(declaration.owner).filter(number__iexact=bl_no).first()
    # Every message gives the BL's Cargo Reference No. when the BL is on a manifest (2026-12-17).
    reference = f" (Cargo Reference No. {bl.cargo_reference})" if bl else ""
    if bl is None or not is_manifested(bl):
        if plan == "DPM":
            return (f"BL/AWB {bl_no}{reference} has not been manifested, so this declaration can't use DPM. Use PMD instead: "
                    "delete this draft in Search BOE and create the declaration again with CL. Plan PMD, Pre-Manifest Declaration.")
        return ""
    if not manifest_no:
        return (f"The manifest for BL/AWB {bl_no} has been submitted. Its Cargo Reference No. is {bl.cargo_reference}: "
                f"enter {bl.manifest.number} as the Manifest No. on the BL/AWB tab.")
    if manifest_no != bl.manifest.number.upper():
        return (f"Manifest No. {manifest_no} is not the manifest of BL/AWB {bl_no}. Its Cargo Reference No. is "
                f"{bl.cargo_reference}: enter {bl.manifest.number} as the Manifest No.")
    return ""


def release_on_cargo_tracking(declaration):
    """BOE Declaration Release on the BL, once the BOE has its BOE number (2026-12-17).
    Only a BOE created with the BL's manifest (its Manifest No. given) releases it."""
    from .cargo_tracking import record_boe_release, visible_bls

    data = declaration.form_data or {}
    bl_values = data.get("bl") or {}
    bl_no = str(bl_values.get("bl_awb_no", data.get("bl_awb_no", "")) or "").strip()
    manifest_no = str(bl_values.get("manifest_no", data.get("manifest_no", "")) or "").strip().upper()
    if not bl_no or not manifest_no:
        return
    bl = visible_bls(declaration.owner).filter(number__iexact=bl_no, manifest__number__iexact=manifest_no).first()
    if bl is not None:
        record_boe_release(bl)


BOE_RATE_CHANGED = ("The exchange rate has changed. Click Save as Draft to update this declaration "
                    "to the current exchange rate, then submit again.")


def _boe_current_rate(data):
    """(stored, current) exchange rates for the BOE's currency, as Decimals; None when it has none."""
    code = str((data or {}).get("currency") or "").split(",", 1)[0].strip().upper()
    current = current_rates().get(code)
    if not code or current is None:
        return None
    return _boe_number((data or {}).get("exchange_rate")), Decimal(current)


def boe_rate_out_of_date(declaration):
    """True when the draft's exchange rate is no longer the rate in force."""
    refresh_if_due()
    rates = _boe_current_rate(declaration.form_data)
    return bool(rates) and rates[0] != rates[1]


def _boe_to_current_rate(data):
    """The draft's values at the exchange rate in force (General tab's Save as Draft, 2026-12-17)."""
    refresh_if_due()
    rates = _boe_current_rate(data)
    if not rates:
        return data
    current = rates[1]
    data = at_rates(data, {"exchange_rate": str(current), "usd_rate": current_rates()["USD"]})
    cent = Decimal("0.01")
    invoice_fcy = _boe_number(data.get("boe_invoice_fcy"))
    if invoice_fcy is not None:
        data["boe_invoice_ncy"] = str((invoice_fcy * current).quantize(cent, rounding=ROUND_HALF_UP))
    for item in data.get("items") or []:
        if not isinstance(item, dict):
            continue
        if item.get("exchange_rate"):
            item["exchange_rate"] = str(current)
        unit_fcy = _boe_number(item.get("unit_fob_fcy"))
        if unit_fcy is not None:
            item["unit_fob_ncy"] = str((unit_fcy * current).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP))
    return data


def _apply_boe_section(declaration, payload):
    """Apply one saved BOE tab (general, BL/AWB, invoice, documents, item)
    to the declaration's form data. Returns ``(section, None)`` on success
    or ``(None, error_response)`` on a refusal; the caller persists and
    answers. Shared by the ordinary draft save and the demonstration-scoped
    save so both flows behave identically.
    """
    data = declaration.form_data or {}
    section = str(payload.get("section", "general")).strip().lower()
    if section == "bl_awb":
        fields = payload.get("fields") or {}
        bl = data.get("bl") or {}
        for key in ("manifest_no", "bl_awb_no", "manifest_date", "customs_area", "location_code", "location_name",
                    "vessel_name", "voyage_no", "manifest_freight", "nationality", "port_of_loading",
                    "place_of_landing", "etd", "gross_weight", "net_weight", "package_unit", "package_count",
                    "volume", "consignment_country", "consignment_date", "container_indicator", "risk_level", "marks_numbers"):
            if key in fields:
                bl[key] = str(fields[key]).strip()[:240]
        data["bl"] = bl
        containers = payload.get("containers")
        if isinstance(containers, list):
            data["containers"] = [row for row in containers if isinstance(row, dict)][:100]
        problem = boe_manifest_problem(declaration, data)
        if problem:
            return None, JsonResponse({"error": problem}, status=400)
    elif section == "invoice":
        fields = payload.get("fields") or {}
        data["invoice_country_of_delivery"] = str(fields.get("country_of_delivery", "")).strip()[:80]
        data["invoice_delivery_place"] = str(fields.get("delivery_place", "")).strip()[:120]
        data["mode_of_payment_cd"] = str(fields.get("mode_of_payment_cd", "01")).strip()[:2]
        if "delivery_term" in fields:
            data["delivery_term"] = str(fields.get("delivery_term", "")).strip()[:3].upper()
        if "currency" in fields:
            currency = str(fields.get("currency") or "").strip().upper()[:3]
            # The BOE keeps its own rate until another currency is chosen.
            rates = rates_for(data.get("currency"), data.get("exchange_rate"))
            if currency not in rates:
                return None, JsonResponse({"error": "Choose a currency from the Common Code search."}, status=400)
            data["currency"] = currency
            data["exchange_rate"] = rates[currency]
        # Invoice amounts typed on the BOE (FCY); NCY follows the exchange rate.
        try:
            rate = Decimal(str(data.get("exchange_rate") or "0"))
        except Exception:
            rate = Decimal("0")
        # FOB opens FOB only, CFR FOB and Freight, CIF FOB, Freight and
        # Insurance, other terms all four; a closed amount is 0. The invoice
        # total is never typed: it is the sum of the open amounts.
        term = str(data.get("delivery_term", "") or "").upper()
        open_keys = {"FOB": ("fob_fcy",), "CFR": ("fob_fcy", "freight_fcy"), "CIF": ("fob_fcy", "freight_fcy", "insurance_fcy")}.get(
            term, ("fob_fcy", "freight_fcy", "insurance_fcy", "other_costs_fcy"))
        if any(key in fields for key in ("fob_fcy", "freight_fcy", "insurance_fcy", "other_costs_fcy", "invoice_fcy")):
            fields = dict(fields)
            for key in ("freight_fcy", "insurance_fcy", "other_costs_fcy"):
                if key not in open_keys:
                    fields[key] = "0"
            try:
                fields["invoice_fcy"] = str(sum(Decimal(str(fields.get(key) or "0").replace(",", "")) for key in open_keys))
            except Exception:
                return None, JsonResponse({"error": "Enter the invoice amounts as numbers."}, status=400)
        for key in ("fob_fcy", "freight_fcy", "insurance_fcy", "other_costs_fcy", "invoice_fcy"):
            if key not in fields:
                continue
            try:
                amount = Decimal(str(fields.get(key) or "0").replace(",", "")).quantize(Decimal("0.01"))
            except Exception:
                return None, JsonResponse({"error": "Enter the invoice amounts as numbers."}, status=400)
            if amount < 0 or amount >= Decimal("1e15"):
                return None, JsonResponse({"error": "Enter the invoice amounts as numbers."}, status=400)
            stored = "boe_invoice_fcy" if key == "invoice_fcy" else key
            data[stored] = str(amount)
            data[stored.replace("_fcy", "_ncy")] = str((amount * rate).quantize(Decimal("0.01")))
    elif section == "documents":
        fields = payload.get("fields") or {}
        data["income_tax_reference"] = str(fields.get("income_tax_reference", "NA")).strip()[:120]
        references = fields.get("references")
        if isinstance(references, list):
            data["system_document_refs"] = {
                str(row.get("code", "")).strip()[:10]: str(row.get("reference", "")).strip()[:240]
                for row in references if isinstance(row, dict) and str(row.get("code", "")).strip() not in ("", "025")
            }
        user_rows = payload.get("user_rows", fields.get("user_rows"))
        if isinstance(user_rows, list):
            data["user_documents_manual"] = [
                {
                    "code": str(row.get("code", "")).strip().upper()[:10],
                    "description": str(row.get("description", "")).strip()[:240],
                    "requirement": str(row.get("requirement", "Y")).strip()[:1].upper() or "Y",
                    "reference": str(row.get("reference", "")).strip()[:240],
                }
                for row in user_rows if isinstance(row, dict) and (str(row.get("description", "")).strip() or str(row.get("code", "")).strip())
            ][:100]
    elif section == "item":
        items, index, error = _boe_target_item(data, payload)
        if error:
            return None, error
        item = items[index]
        fields = payload.get("fields") or {}
        for key, limit in BOE_ITEM_FIELD_LIMITS.items():
            if key not in fields:
                continue
            if key in BOE_ITEM_NUMERIC_FIELDS:
                number = _boe_number(fields[key])
                item[key] = str(number) if number is not None else str(fields[key] or "").strip()[:limit]
            else:
                item[key] = str(fields[key] or "").strip()[:limit]
        # Customs value is the sum of the value components; recompute when the client did not send it.
        def _component_total(*keys):
            total = Decimal("0")
            for key in keys:
                number = _boe_number(item.get(key))
                if number is not None:
                    total += number
            return total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if _boe_number(item.get("customs_value_fcy")) is None:
            item["customs_value_fcy"] = str(_component_total("fob_fcy", "freight_fcy", "insurance_fcy", "other_costs_fcy"))
        if _boe_number(item.get("customs_value_ncy")) is None:
            item["customs_value_ncy"] = str(_component_total("fob_ncy", "freight_ncy", "insurance_ncy", "other_costs_ncy"))
        _boe_renumber_items(items)
    elif section == "item_taxes":
        items, index, error = _boe_target_item(data, payload)
        if error:
            return None, error
        raw_taxes = payload.get("taxes")
        taxes = []
        for row in (raw_taxes if isinstance(raw_taxes, list) else [])[:50]:
            if not isinstance(row, dict):
                continue
            taxes.append({
                "code": str(row.get("code", "") or "").strip()[:12],
                "name": str(row.get("name", "") or "").strip()[:120],
                "amount": str(row.get("amount", "") or "").strip()[:24],
            })
        items[index]["user_taxes"] = taxes
    elif section == "item_annexed":
        items, index, error = _boe_target_item(data, payload)
        if error:
            return None, error
        raw_rows = payload.get("rows")
        rows = []
        for row in (raw_rows if isinstance(raw_rows, list) else [])[:50]:
            if not isinstance(row, dict):
                continue
            cleaned = {
                "code": str(row.get("code", "") or "").strip()[:24],
                "description": str(row.get("description", "") or "").strip()[:240],
                "requirement": str(row.get("requirement", "") or "Y").strip()[:8] or "Y",
                "reference": str(row.get("reference", "") or "").strip()[:100],
            }
            if cleaned["description"] or cleaned["reference"]:
                rows.append(cleaned)
        items[index]["annexed_manual"] = rows
    elif section == "items_bulk":
        items = [item for item in (data.get("items") or []) if isinstance(item, dict)]
        action = str(payload.get("action", "")).strip().lower()

        def _valid_indices(raw):
            indices = []
            if isinstance(raw, list):
                for value in raw:
                    if isinstance(value, int) and 0 <= value < len(items) and value not in indices:
                        indices.append(value)
            return indices

        if action == "add":
            if len(items) >= BOE_MAX_ITEMS:
                return None, JsonResponse({"error": f"A declaration is limited to {BOE_MAX_ITEMS} items."}, status=400)
            items.append({"hs_code": "", "description": ""})
        elif action == "duplicate":
            index = payload.get("index")
            if not isinstance(index, int) or index < 0 or index >= len(items):
                return None, JsonResponse({"error": "Select the item row to duplicate."}, status=400)
            if len(items) >= BOE_MAX_ITEMS:
                return None, JsonResponse({"error": f"A declaration is limited to {BOE_MAX_ITEMS} items."}, status=400)
            items.append(json.loads(json.dumps(items[index])))
        elif action == "delete":
            indices = sorted(_valid_indices(payload.get("indices")), reverse=True)
            if not indices:
                return None, JsonResponse({"error": "Select at least one item row to delete."}, status=400)
            for index in indices:
                items.pop(index)
        elif action == "valuation":
            method = str(payload.get("valuation_method", "")).strip()[:60]
            indices = _valid_indices(payload.get("indices"))
            if not method or not indices:
                return None, JsonResponse({"error": "Select item rows and a valuation method."}, status=400)
            for index in indices:
                items[index]["valuation_method"] = method
        else:
            return None, JsonResponse({"error": "Unknown item action."}, status=400)
        _boe_renumber_items(items)
        data["items"] = items
    else:
        # Only the General tab's Save as Draft (it sends refresh_rate) brings the
        # draft to today's exchange rate; the Summary tab's save does not.
        if payload.get("refresh_rate"):
            before = data.get("exchange_rate")
            data = _boe_to_current_rate(data)
            declaration.rate_updated = str(before or "") != str(data.get("exchange_rate") or "")
        data["user_reference"] = str(payload.get("user_reference", "")).strip()[:200]
        taxpayer = str(payload.get("taxpayer", "importer")).strip().lower()
        data["taxpayer"] = taxpayer if taxpayer in ("importer", "consignee", "declarant") else "importer"
        data["consignee_same"] = bool(payload.get("consignee_same"))
        if "customs_office" in payload:
            code = str(payload.get("customs_office", "") or "").strip().upper()[:12]
            office = CustomsOfficeCodeModel.objects.filter(code=code, is_active=True).first() if code else None
            if office is None:
                return None, JsonResponse({"error": "Enter a valid Customs Office code."}, status=400)
            data["customs_office"] = f"{office.code} {office.name}"
        if "declaration_form_type" in payload:
            form_type = str(payload.get("declaration_form_type", "G") or "G").strip().upper()[:1]
            data["declaration_form_type"] = form_type if form_type in ("G", "R") else "G"
    if section in ("invoice", "item", "items_bulk"):
        _boe_share_invoice_costs(data)
    declaration.form_data = data
    return section, None


# Taxes an item can carry as a User Defined Tax Item, as ICUMS's
# User Defined Tax popup lists them (category BOE(Item)).
BOE_USER_DEFINED_TAXES = [
    ["17", "Auction Sales"],
    ["18", "Seized Forfeited Sales"],
    ["35", "Exploration Levy"],
    ["44", "Customs Inspection Fee"],
]


def _boe_share_invoice_costs(data):
    """Share the Invoice tab's Freight, Insurance and Other Costs across the
    items by gross weight: an item's share is its weight over the total
    weight; the last item takes the rounding remainder so the items add up
    to the invoice. Customs value is then the sum of the components."""
    items = [item for item in (data.get("items") or []) if isinstance(item, dict)]
    weights = [_boe_number(item.get("gross_weight")) or Decimal("0") for item in items]
    total_weight = sum(weights, Decimal("0"))
    if not items or total_weight <= 0:
        return
    rate = _boe_number(data.get("exchange_rate")) or Decimal("0")
    cent = Decimal("0.01")
    for key in ("freight", "insurance", "other_costs"):
        amount = _boe_number(data.get(f"{key}_fcy"))
        if amount is None:  # the Invoice tab has no amount yet: keep what the items have
            continue
        amount = amount.quantize(cent, rounding=ROUND_HALF_UP)
        given = Decimal("0")
        for position, (item, weight) in enumerate(zip(items, weights)):
            share = amount - given if position == len(items) - 1 else (amount * weight / total_weight).quantize(cent, rounding=ROUND_HALF_UP)
            given += share
            item[f"{key}_fcy"] = str(share)
            item[f"{key}_ncy"] = str((share * rate).quantize(cent, rounding=ROUND_HALF_UP))
    for item in items:
        for suffix in ("fcy", "ncy"):
            total = sum((_boe_number(item.get(f"{key}_{suffix}")) or Decimal("0")
                         for key in ("fob", "freight", "insurance", "other_costs")), Decimal("0"))
            item[f"customs_value_{suffix}"] = str(total.quantize(cent, rounding=ROUND_HALF_UP))


@simulator_access_required
@require_POST
def boe_save_general_draft(request, declaration_id):
    from .demonstration_mda_boe import demonstration_mda_boe_applies, save_demonstration_boe
    if demonstration_mda_boe_applies(request):
        return save_demonstration_boe(request)
    """Save the editable fields of a BOE draft tab (general, BL/AWB, invoice, documents, item)."""
    declaration = get_object_or_404(BoeDeclaration, pk=declaration_id, owner=request.user)
    if declaration.status != BoeDeclaration.Status.DRAFT:
        return JsonResponse({"error": "Only drafts can be saved."}, status=400)
    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "The request body is not valid JSON."}, status=400)
    section, error = _apply_boe_section(declaration, payload)
    if error:
        return error
    declaration.save(update_fields=("form_data", "updated_at"))
    return JsonResponse({"saved": True, "section": section, "rate_updated": getattr(declaration, "rate_updated", False)})


def required_mda_agencies(hs_codes):
    """Agency codes called for by the given HS codes, in catalog first-seen order."""
    found = []
    for prefix, mda, _ in HS_ANNEXED_REQUIREMENTS:
        if mda in found:
            continue
        if any(str(code or "").strip().startswith(prefix) for code in hs_codes):
            found.append(mda)
    return found


@simulator_access_required
@require_POST
def boe_submit(request, declaration_id):
    from .demonstration_mda_boe import demonstration_mda_boe_applies, submit_demonstration_boe
    if demonstration_mda_boe_applies(request):
        return submit_demonstration_boe(request)
    """Submit a draft BOE; the declaration enters the customs response stages.

    Blocked while an HS-called MDA has not been approved and attached to the UCR:
    creation stays possible (the IDF is enough), submission is not.
    """
    declaration = get_object_or_404(BoeDeclaration, pk=declaration_id, owner=request.user)
    if declaration.status != BoeDeclaration.Status.DRAFT:
        messages.info(request, f"Declaration {declaration.declaration_no} has already been submitted.")
        return redirect("boe-declaration", declaration_id=declaration.pk)
    hs_codes = [str(item.get("hs_code", "")).strip() for item in (declaration.form_data or {}).get("items") or []]
    active_agencies = set(MdaAgency.objects.filter(is_active=True).values_list("code", flat=True))
    pending = []
    for agency in required_mda_agencies(hs_codes):
        if agency not in active_agencies:
            continue  # e.g. DVLA has no application workflow in the simulator yet
        approved = MdaConsignmentRequest.objects.filter(
            consignment_application__ucr=declaration.ucr, mda__code=agency, status=MdaStatus.APPROVED,
        ).exists()
        if not approved:
            pending.append(agency)
    if pending:
        message = "Attach the approved " + " and ".join(pending) + " application(s) to the UCR before submitting this declaration."
        if request.headers.get("Accept", "").startswith("application/json"):
            return JsonResponse({"error": message}, status=400)
        messages.error(request, message)
        return redirect("boe-declaration", declaration_id=declaration.pk)
    for problem in (boe_manifest_problem(declaration), BOE_RATE_CHANGED if boe_rate_out_of_date(declaration) else ""):
        if problem:
            if request.headers.get("Accept", "").startswith("application/json"):
                return JsonResponse({"error": problem}, status=400)
            messages.error(request, problem)
            return redirect("boe-declaration", declaration_id=declaration.pk)
    with transaction.atomic():
        declaration.status = BoeDeclaration.Status.SUBMITTED
        declaration.submitted_at = timezone.now()
        if not declaration.declaration_no:
            declaration.declaration_no = allocate_boe_number(declaration.regime)
        declaration.save(update_fields=("status", "submitted_at", "declaration_no", "updated_at"))
        receive_boe(declaration, request.user)
        release_on_cargo_tracking(declaration)
    messages.success(request, f"Declaration {declaration.declaration_no} was submitted.")
    return redirect("boe-declaration", declaration_id=declaration.pk)


@simulator_access_required
@require_POST
@recorded_boe_action("boe-cancellation-request", "boe.cancellation_requested")
def boe_cancellation_request(request, declaration_id):
    """Register Cancellation: the declarant asks Customs to cancel an assessed BOE (2026-12-18)."""
    declaration = get_object_or_404(BoeDeclaration, pk=declaration_id, owner=request.user)
    try:
        payload = json.loads(request.body or b"{}")
    except ValueError:
        payload = {}
    try:
        boe_cancellation.request_cancellation(declaration, request.user, payload.get("code"), payload.get("reason"))
    except boe_cancellation.CancellationError as error:
        return JsonResponse({"error": str(error)}, status=400)
    return JsonResponse({"ok": True, "url": reverse("clearance-reference-page", args=("search-cancellation-request",))})


@simulator_access_required
@require_POST
@recorded_boe_action("boe-accept", "boe.accepted")
@transaction.atomic
def boe_accept(request, declaration_id):
    """The declarant accepts the customs assessment, which issues the bills."""
    declaration = get_object_or_404(BoeDeclaration.objects.select_for_update(), pk=declaration_id, owner=request.user)
    page = reverse("boe-declaration", args=(declaration.pk,))
    if open_objection(declaration):
        messages.error(request, "Customs has not answered your objection yet.")
    elif boe_cancellation.open_request(declaration):
        messages.error(request, "Customs has not answered your cancellation request yet.")
    elif declaration.status == BoeDeclaration.Status.ASSESSED:
        declaration.status = BoeDeclaration.Status.ACCEPTED
        declaration.save(update_fields=("status", "updated_at"))
        update_bills(declaration)
        messages.success(request, f"The assessment of declaration {declaration.declaration_no} was accepted.")
    elif declaration.status != BoeDeclaration.Status.ACCEPTED:
        messages.error(request, "Only an assessed declaration can be accepted.")
        return redirect(page)
    return redirect(f"{page}#assessment")


@simulator_access_required
@require_POST
@recorded_boe_action("boe-object", "boe.objected")
def boe_object(request, declaration_id):
    """The declarant objects to the customs assessment."""
    declaration = get_object_or_404(BoeDeclaration, pk=declaration_id, owner=request.user)
    try:
        submit_objection(declaration.pk, request.user, request.POST, request.FILES.getlist("files"))
    except ValidationError as error:
        messages.error(request, error.messages[0])
    else:
        messages.success(request, "Your objection was sent to customs.")
    return redirect(f"{reverse('boe-declaration', args=(declaration.pk,))}#assessment")


@simulator_access_required
@require_GET
def boe_objection_file(request, declaration_id, file_id):
    file = get_object_or_404(
        BoeObjectionFile, pk=file_id, objection__declaration_id=declaration_id, objection__declaration__owner=request.user,
    )
    return FileResponse(file.file.open("rb"), as_attachment=True, filename=file.original_name)


def _accepted_boe(request, declaration_id):
    """The student's own accepted BOE, with its bills up to date."""
    declaration = get_object_or_404(
        BoeDeclaration.objects.select_related("ucr", "idf__consignment_application"),
        pk=declaration_id, owner=request.user, status=BoeDeclaration.Status.ACCEPTED,
    )
    update_bills(declaration)
    return declaration


def _private_pdf(content, filename):
    response = HttpResponse(content, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{filename}.pdf"'
    response["Cache-Control"] = "private, no-store"
    return response


@simulator_access_required
@require_GET
def boe_assessment_notice(request, declaration_id):
    """The training Assessment Notice (PDF) of an accepted BOE."""
    declaration = _accepted_boe(request, declaration_id)
    return _private_pdf(build_assessment_notice_pdf(_boe_declaration_context(declaration)), f"training-assessment-notice-{declaration.declaration_no}")


@simulator_access_required
@require_GET
def boe_bill_print(request, declaration_id, bill_id):
    """A bill of an accepted BOE (PDF). A cancelled bill is not printed, as in ICUMS."""
    declaration = _accepted_boe(request, declaration_id)
    bill = get_object_or_404(declaration.bills, pk=bill_id, cancelled_at__isnull=True)
    return _private_pdf(build_bill_pdf(_boe_declaration_context(declaration), bill), f"training-tax-bill-{bill.number}")


@simulator_access_required
@require_POST
@recorded_action("boe-delete", back="search-boe-declaration")
def boe_delete(request):
    """Only draft BOE declarations can be deleted from the Search BOE list."""
    blocked = _review_form_guard(request)
    if blocked:
        return blocked
    declaration_id = str(request.POST.get("declaration_id", "")).strip()
    record = (own_records(request, BoeDeclaration).filter(pk=declaration_id).first()
              if declaration_id.isdigit() else None)
    if record is None:
        messages.error(request, "Select a declaration record to delete.")
    elif record.status != BoeDeclaration.Status.DRAFT:
        messages.error(request, "Only draft declarations can be deleted.")
    else:
        job_no = record.job_no
        record_action(request, "boe", record, "boe.deleted", job_no=job_no)
        record.delete()
        messages.success(request, f"Draft declaration {job_no} was deleted.")
    return redirect("search-boe-declaration")


SINGLE_WINDOW_REFERENCE_PAGES = {
    "transfer-ucr": {
        "title": "Transfer UCR", "section": "Registration · Unique Consignment Reference",
        "panel": "Search Transfer UCR",
        "fields": ["UCR No.", "Status", "Importer TIN/Name", "Exporter TIN/Name", "Agent Code", "Agent Company Name", "Submitted Date", "Approval Date"],
        "columns": ["No.", "UCR No.", "Importer", "Exporter", "Mandator Company", "Agent Company", "Date Submitted", "Date Approved", "Status"],
        "status_options": ["DR, Draft", "SU, Submit", "RJ, Reject", "RS, Re-submit", "AP, Approved"],
        "show_new": True,
    },
    "received-ucr": {
        "title": "Received UCR", "section": "Registration · Unique Consignment Reference",
        "panel": "Search Received UCR",
        "fields": ["UCR No.", "Importer TIN/Name", "Exporter TIN/Name", "Mandator Code", "Mandator Company Name", "Submitted Date", "Approval Date"],
        "columns": ["No.", "UCR No.", "Importer", "Exporter", "Mandator Code", "Mandator Company Name", "Date Submitted", "Date Approved", "Status"],
    },
    "fcie-create": {"title": "Create FCIE Registration", "section": "Registration · FCIE Registration", "panel": "New Registration", "fields": ["Application Ref. No.", "Importer Code", "Importer Name", "Registration Type", "Remarks"]},
    "fcie-search": {"title": "Search FCIE Registration", "section": "Registration · FCIE Registration", "panel": "Registration Search", "fields": ["Application No.", "Importer Code or Name", "Status", "Register Date"], "columns": ["No.", "Application No.", "Importer", "Status", "Register Date"]},
    "master-search": {"title": "Search Master Application", "section": "Application · Master Application", "panel": "Application List", "fields": ["Application No.", "eMDA", "Applicant Code or Name", "Status", "Register Date"], "columns": ["No.", "Application No.", "eMDA", "Applicant", "Process", "Status", "Register Date"]},
    "bank-create": {"title": "Create Bank Pre-Registration", "section": "Letter of Commitment · Bank Pre-Registration", "panel": "New Bank Pre-Registration", "fields": ["Bank", "Branch", "Applicant TIN", "Applicant Name", "Reference No."]},
    "bank-search": {"title": "Search Bank Pre-Registration", "section": "Letter of Commitment · Bank Pre-Registration", "panel": "Bank Pre-Registration Search", "fields": ["Registration No.", "Bank", "Applicant Code or Name", "Register Date"], "columns": ["No.", "Registration No.", "Bank", "Applicant", "Status", "Register Date"]},
    "letter-create": {"title": "Create Letter of Commitment", "section": "Letter of Commitment", "panel": "New Letter of Commitment", "fields": ["Bank Registration No.", "Importer Code", "UCR No.", "Currency", "Amount", "Remarks"]},
    "letter-search": {"title": "Search Letter of Commitment", "section": "Letter of Commitment", "panel": "Letter of Commitment Search", "fields": ["Commitment No.", "Importer Code or Name", "Bank", "Status", "Register Date"], "columns": ["No.", "Commitment No.", "Importer", "Bank", "Amount", "Status", "Register Date"]},
    "application": {"title": "Previous Application Data", "section": "Previous Data", "panel": "Search Application", "fields": ["Application No.", "Applicant Code or Name", "eMDA", "Register Date"], "columns": ["No.", "Application No.", "eMDA", "Applicant", "Status", "Register Date"]},
    "exporter": {"title": "Previous Exporter Registration Data", "section": "Previous Data", "panel": "Search Exporter Registration", "fields": ["Application Ref. No.", "Exporter Code or Name", "Certificate", "Register Date"], "columns": ["No.", "Application No.", "Exporter", "Certificate", "Status", "Register Date"]},
    "letter": {"title": "Previous Letter of Commitment Data", "section": "Previous Data", "panel": "Search Letter of Commitment", "fields": ["Commitment No.", "Importer Code or Name", "Bank", "Register Date"], "columns": ["No.", "Commitment No.", "Importer", "Bank", "Status", "Register Date"]},
    "bank": {"title": "Previous Bank Registration Data", "section": "Previous Data", "panel": "Search Pre Bank Registration", "fields": ["Registration No.", "Bank", "Applicant Code or Name", "Register Date"], "columns": ["No.", "Registration No.", "Bank", "Applicant", "Status", "Register Date"]},
    "opt-in": {"title": "Previous Opt In Data", "section": "Previous Data", "panel": "Search Opt In", "fields": ["Opt No.", "MDA", "Importer Code or Name", "Register Date"], "columns": ["No.", "Opt No.", "MDA", "Importer", "Status", "Register Date"]},
}


@simulator_access_required
def single_window_reference_page(request, page_key):
    page = SINGLE_WINDOW_REFERENCE_PAGES.get(page_key)
    if page is None:
        raise PermissionDenied("Unknown Single Window reference page.")
    return render_student_page(request, "scenarios/single_window_reference_page.html", {
        "page": page,
        "page_key": page_key,
        "title": page["title"],
    })


def _enrolment_with_access(request, version=None):
    """The enrolment a practical page runs on, and whether it is allowed to.

    A scenario belongs to one programme version, so opening it uses that
    programme's enrolment rather than whichever one the request happens to
    resolve: a bookmarked or stale link has no programme parameter to lose, and
    an attempt must never land on the learner's other programme. The page then
    records the choice on the request so the navigation built around it agrees
    with what is actually rendering.
    """
    if needs_disclaimer_acceptance(request.user):
        return None, redirect("disclaimer")
    enrolment = _owning_enrolment(request, version) if version is not None else None
    if enrolment is None:
        enrolment = enrolment_for_request(request)
    if not practical_is_unlocked(enrolment):
        raise PermissionDenied("Complete simulator orientation before beginning practical training.")
    request.page_enrolment = enrolment
    return enrolment, None


def _owning_enrolment(request, version):
    """The learner's active enrolment on the programme that owns ``version``.

    Scenarios with no module belong to no programme, so they keep following the
    request.
    """
    if version.module_id is None:
        return None
    return active_enrolments(request.user).filter(programme_version_id=version.module.programme_version_id).first()


@login_required
@simulator_access_required
def scenario_list(request):
    enrolment, response = _enrolment_with_access(request)
    if response:
        return response
    versions = ScenarioVersion.objects.filter(status=ScenarioVersion.Status.PUBLISHED).filter(
        Q(module__programme_version=enrolment.programme_version) | Q(module__isnull=True)
    ).select_related("scenario", "module")
    attempts = {attempt.scenario_version_id: attempt for attempt in ScenarioAttempt.objects.filter(enrolment=enrolment, status=ScenarioAttempt.Status.IN_PROGRESS)}
    return render_student_page(request, "scenarios/list.html", {"scenario_versions": versions, "attempts": attempts, "programme_param": programme_param(enrolment)})


@login_required
@simulator_access_required
def scenario_detail(request, version_id):
    version = get_object_or_404(ScenarioVersion.objects.select_related("scenario", "module"), pk=version_id, status=ScenarioVersion.Status.PUBLISHED)
    enrolment, response = _enrolment_with_access(request, version)
    if response:
        return response
    active_attempt = ScenarioAttempt.objects.filter(enrolment=enrolment, scenario_version=version, status=ScenarioAttempt.Status.IN_PROGRESS).first()
    return render_student_page(request, "scenarios/detail.html", {"scenario_version": version, "active_attempt": active_attempt, "programme_param": programme_param(enrolment)})


@login_required
@simulator_access_required
@require_POST
def scenario_start(request, version_id):
    version = get_object_or_404(ScenarioVersion.objects.select_related("module"), pk=version_id, status=ScenarioVersion.Status.PUBLISHED)
    enrolment, response = _enrolment_with_access(request, version)
    if response:
        return response
    attempt, created = start_or_resume_attempt(enrolment, version)
    messages.success(request, "Scenario started." if created else "Your saved scenario has been resumed.")
    return redirect("scenario-workspace", attempt_id=attempt.pk)


@login_required
@simulator_access_required
def scenario_workspace(request, attempt_id):
    attempt = get_object_or_404(
        ScenarioAttempt.objects.select_related("enrolment__programme_version__programme", "scenario_version__scenario", "current_state").prefetch_related("scenario_version__documents", "scenario_version__bills_of_lading__cargo_items", "scenario_version__commercial_documents__line_items", "actions"),
        pk=attempt_id,
        enrolment__student=request.user,
    )
    # The attempt says which programme this learner is working through, and its
    # url carries no parameter of its own, so the navigation around the page has
    # to be told rather than guessed.
    request.page_enrolment = attempt.enrolment
    return render_student_page(request, "scenarios/workspace.html", {
        "attempt": attempt,
        "available_actions": available_actions(attempt),
        "state_binding": attempt.current_state.binding if isinstance(attempt.current_state.binding, dict) and attempt.current_state.binding.get("route") in SIMULATOR_BINDING_ROUTES else None,
    })


@login_required
@simulator_access_required
@require_POST
def scenario_open_step(request, attempt_id):
    """Open the current step's approved simulator page in a separate tab.

    The POST records the step-open moment (used to bound verification) and
    the response redirects to a registry-validated internal route, so the
    target can never be an arbitrary URL.
    """
    attempt = get_object_or_404(ScenarioAttempt.objects.select_related("current_state"), pk=attempt_id, enrolment__student=request.user)
    binding = attempt.current_state.binding if isinstance(attempt.current_state.binding, dict) else {}
    route = binding.get("route")
    if attempt.status != ScenarioAttempt.Status.IN_PROGRESS or route not in SIMULATOR_BINDING_ROUTES:
        messages.error(request, "This step has no simulator page to open.")
        return redirect("scenario-workspace", attempt_id=attempt.pk)
    record_step_open(attempt, attempt.current_state)
    return redirect(reverse(route))


@login_required
@simulator_access_required
@require_POST
def scenario_check_step(request, attempt_id):
    """Explicit "Check my work": server-side verification of the step's task."""
    attempt = get_object_or_404(ScenarioAttempt.objects.select_related("current_state", "enrolment"), pk=attempt_id, enrolment__student=request.user)
    if attempt.status != ScenarioAttempt.Status.IN_PROGRESS:
        messages.error(request, "This attempt is no longer in progress.")
        return redirect("scenario-workspace", attempt_id=attempt.pk)
    result = verify_step(attempt, attempt.current_state)
    if result.passed:
        # A pass is remembered against the step, and the step holds its actions
        # until this record says it was earned.
        mark_step_verified(attempt, attempt.current_state)
    notice = guides.GuideNotice(kind="check", message=result.message, passed=result.passed)
    if guides.wants_fragment(request):
        return guides.fragment_response(request, attempt, notice)
    if guides.came_from_panel(request):
        guides.store_notice(request, attempt, kind=notice.kind, message=notice.message, passed=notice.passed)
        return redirect(guides.return_url(attempt))
    if result.passed:
        messages.success(request, result.message)
    else:
        messages.error(request, result.message)
    return redirect("scenario-workspace", attempt_id=attempt.pk)


@login_required
@simulator_access_required
@require_POST
def scenario_action(request, attempt_id, action_id):
    attempt = get_object_or_404(ScenarioAttempt.objects.select_related("current_state"), pk=attempt_id, enrolment__student=request.user)
    action = get_object_or_404(ScenarioActionDefinition, pk=action_id)
    from_panel = guides.came_from_panel(request)
    if guides.verification_outstanding(attempt):
        # Asked of every request, not only the panel's: hiding a button is not
        # enforcement, and the workspace posts to this same endpoint.
        if from_panel:
            guides.store_notice(request, attempt, kind="locked", message=guides.VERIFICATION_PENDING, passed=False)
            return redirect(guides.return_url(attempt))
        messages.error(request, guides.VERIFICATION_PENDING)
        return redirect("scenario-workspace", attempt_id=attempt.pk)
    try:
        updated = perform_action(attempt, action)
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
        return redirect("scenario-workspace", attempt_id=attempt.pk)
    if action.success_feedback:
        messages.success(request, action.success_feedback)
    if updated.status == ScenarioAttempt.Status.COMPLETED and hasattr(updated, "evaluation"):
        return redirect("practical-evaluation", evaluation_id=updated.evaluation.pk)
    if from_panel:
        # Keep the student on the simulator: the step they have just completed
        # hands them the page for the next one, and the panel follows.
        return redirect(guides.return_url(updated))
    return redirect("scenario-workspace", attempt_id=updated.pk)


@login_required
@simulator_access_required
@require_POST
def scenario_hint(request, attempt_id):
    attempt = get_object_or_404(ScenarioAttempt.objects.select_related("current_state", "scenario_version"), pk=attempt_id, enrolment__student=request.user)
    hint = record_hint(attempt)
    if guides.wants_fragment(request):
        return guides.fragment_response(request, attempt, guides.GuideNotice(kind="hint", message=hint))
    if guides.came_from_panel(request):
        guides.store_notice(request, attempt, kind="hint", message=hint)
        return redirect(guides.return_url(attempt))
    messages.info(request, hint)
    return redirect("scenario-workspace", attempt_id=attempt.pk)


@login_required
@simulator_access_required
def scenario_document_pdf(request, document_id):
    document = get_object_or_404(ScenarioDocument.objects.select_related("scenario_version__scenario"), pk=document_id)
    is_author = request.user.is_staff or request.user.is_superuser or request.user.groups.filter(name__in=("Instructor", "Administrator")).exists()
    is_learner = document.scenario_version.attempts.filter(enrolment__student=request.user).exists()
    if not (is_author or is_learner):
        raise PermissionDenied("This training document is not available to your account.")
    response = HttpResponse(build_fictitious_document_pdf(document), content_type="application/pdf")
    disposition = "attachment" if request.GET.get("download") == "1" else "inline"
    filename = f"training-{document.pdf_layout}-{document.reference or document.pk}.pdf".replace(" ", "-")
    response["Content-Disposition"] = f'{disposition}; filename="{filename}"'
    return response


@login_required
@simulator_access_required
def bill_of_lading_pdf(request, bill_id):
    bill = get_object_or_404(BillOfLading.objects.select_related("scenario_version__scenario").prefetch_related("cargo_items"), pk=bill_id)
    is_author = request.user.is_staff or request.user.is_superuser or request.user.groups.filter(name__in=("Instructor", "Administrator")).exists()
    is_learner = bill.status == BillOfLading.Status.PUBLISHED and bill.scenario_version.attempts.filter(enrolment__student=request.user).exists()
    if not (is_author or is_learner):
        raise PermissionDenied("This training Bill of Lading is not available to your account.")
    response = HttpResponse(build_bill_of_lading_pdf(bill), content_type="application/pdf")
    disposition = "attachment" if request.GET.get("download") == "1" else "inline"
    response["Content-Disposition"] = f'{disposition}; filename="training-bl-{bill.reference}.pdf"'
    return response


@login_required
@simulator_access_required
def commercial_document_pdf(request, document_id):
    document = get_object_or_404(CommercialDocument.objects.select_related("scenario_version__scenario").prefetch_related("line_items"), pk=document_id)
    is_author = request.user.is_staff or request.user.is_superuser or request.user.groups.filter(name__in=("Instructor", "Administrator")).exists()
    is_learner = document.status == CommercialDocument.Status.PUBLISHED and document.scenario_version.attempts.filter(enrolment__student=request.user).exists()
    if not (is_author or is_learner):
        raise PermissionDenied("This training commercial document is not available to your account.")
    response = HttpResponse(build_commercial_document_pdf(document), content_type="application/pdf")
    disposition = "attachment" if request.GET.get("download") == "1" else "inline"
    response["Content-Disposition"] = f'{disposition}; filename="training-{document.document_type}-{document.reference}.pdf"'
    return response


# --- BOE Tax tab (draft duty estimation panel) -------------------------------

def _boe_tax_panel_context(declaration):
    """Initial Tax tab context: the full 18-row tax catalog with zero amounts.

    Spread into the boe_declaration render context (`**_boe_tax_panel_context(declaration)`).
    Nothing is computed here — the Compute Tax button fills the amounts on demand
    via boe_compute_tax, so the panel renders the catalog structure only.
    """
    data = declaration.form_data or {}
    # The zero phase renders the catalog structure only — even the flat fees
    # stay 0.00 until the Compute Tax button fills them on demand.
    tax_rows = [
        {"code": entry["code"], "name": entry["name"], "user_defined": "N", "exempted": "0.00", "suspended": "0.00", "payable": "0.00"}
        for entry in tax_catalog(data.get("items") or [])
    ]
    tax_items = []
    for index, item in enumerate(data.get("items") or []):
        if not isinstance(item, dict):
            continue
        tax_items.append({
            "index": index,
            "item_no": str(item.get("item_no") or f"{index + 1:04d}").strip() or f"{index + 1:04d}",
            "hs_code": str(item.get("hs_code", "") or ""),
            "cpc": str(item.get("cpc", "") or declaration.cpc or ""),
            "fob_ncy": _boe_fmt_money(item.get("fob_ncy")) or "0.00",
            "customs_value_ncy": _boe_fmt_money(item.get("customs_value_ncy")) or "0.00",
            "payable": "0.00",
        })
    return {
        "tax_rows": tax_rows,
        "tax_totals": {"tax": "0.00", "exempted": "0.00", "guarantee": "0.00", "payable": "0.00"},
        "tax_items": tax_items,
        "tax_cv": {
            "fcy": _boe_fmt_money(data.get("customs_value_fcy")) or "0.00",
            "ncy": _boe_fmt_money(data.get("customs_value_ncy")) or "0.00",
        },
    }


def _boe_assessed_figures(declaration):
    """The tax figures fixed at assessment, or worked out now before that."""
    from .boe_officer import assessed_form_data

    return declaration.assessment_figures or boe_tax_figures(assessed_form_data(declaration))


def _boe_assessment_context(declaration):
    """Assessment tab: declared and assessed values for the BOE and each item.

    Declared is the declarant's form; assessed is the officers' (Classification &
    Valuation on the Customs desk, 2026-12-19), the same as declared where they
    changed nothing.
    """
    from .boe_officer import assessed_form_data

    if declaration.status not in (BoeDeclaration.Status.ASSESSED, BoeDeclaration.Status.ACCEPTED):
        return {}
    figures = _boe_assessed_figures(declaration)
    sides = {"declared": at_rates(declaration.form_data, figures.get("rates")),
             "assessed": at_rates(assessed_form_data(declaration), figures.get("rates"))}
    columns = ("fob", "freight", "insurance", "other_costs", "customs_value")
    keys = [f"{column}_{side}" for column in columns for side in ("fcy", "ncy")]
    totals = {side: {key: Decimal("0") for key in keys} for side in sides}

    def first_number(*values):
        return next((number for number in map(_boe_number, values) if number is not None), Decimal("0"))

    rows = []
    for figure in figures["items"]:
        row = {**figure, "cpc": figure["cpc"] or declaration.cpc}
        for side, data in sides.items():
            item = (data.get("items") or [])[figure["index"]]
            # A lone item saved before it had its own values carries the invoice's.
            invoice = data if len(figures["items"]) == 1 else {}
            values = {key: first_number(item.get(key), invoice.get(key)) for key in keys}
            if side == "assessed":
                values["fob_ncy"] = first_number(figure["fob_ncy"])
                values["customs_value_ncy"] = first_number(figure["customs_value_ncy"])
            for key, value in values.items():
                totals[side][key] += value
            row[side] = {
                "hs_code": str(item.get("hs_code") or ""),
                "valuation": str(item.get("valuation_method") or BOE_VALUATION_METHODS[0]).strip()[:1],
                "values": {key: _boe_fmt_money(value) for key, value in values.items()},
            }
        row["values"] = row["assessed"]["values"]
        # Vehicle values the officer recorded (Customs desk, 2026-12-19); not yet part of the duty.
        vehicle = (sides["assessed"].get("items") or [])[figure["index"]]
        hdv, discount, depreciation = (_boe_number(vehicle.get(key)) or Decimal("0") for key in ("hdv", "vehicle_discount", "depreciation"))
        row["vehicle"] = {"hdv": _boe_fmt_money(hdv), "discount": f"{discount.normalize():f}", "depreciation": f"{depreciation.normalize():f}",
                          "discount_amount": _boe_fmt_money(hdv * discount / 100), "depreciation_amount": _boe_fmt_money(hdv * depreciation / 100)}
        row["valuation"] = row["assessed"]["valuation"]
        row["origin"] = str(item.get("country_of_origin") or item.get("origin_country") or "").split(",", 1)[0].strip().upper()
        rows.append(row)
    return {"assessment": {
        "figures": figures,
        "currency": str(sides["declared"].get("currency") or "").split(",", 1)[0].strip().upper(),
        "values": {key: _boe_fmt_money(value) for key, value in totals["assessed"].items()},
        "declared_values": {key: _boe_fmt_money(value) for key, value in totals["declared"].items()},
        "items": rows,
        "bills": [{"pk": bill.pk, "cancelled": bill.cancelled_at is not None, "number": bill.number, "amount": _boe_fmt_money(bill.amount), "type": bill.get_kind_display(), "issued_at": bill.issued_at,
                   "due_date": bill.due_date, "received_at": bill.received_at, "status": bill.status} for bill in declaration.bills.all()],
        "objected": open_objection(declaration) is not None,
    }}


@simulator_access_required
@require_POST
def boe_compute_tax(request, declaration_id):
    """Compute the estimated duty preview for a draft BOE (Tax tab's Compute Tax)."""
    declaration = get_object_or_404(BoeDeclaration, pk=declaration_id, owner=request.user)
    return JsonResponse({"tax": boe_tax_figures(declaration.form_data)})
