"""Demonstration-scoped consignment application save and submit.

Follows the same pattern as ``demonstration_ucr``: a browser bound to a live
recording session that saves or submits a consignment application writes a
demonstration-scoped record (``demonstration_session`` set), never an ordinary
learner record. The scoped service re-derives every authorization server-side
and appends the record event inside the same transaction.
"""
import logging

from django.core.serializers.json import DjangoJSONEncoder
from django.db import InterfaceError, OperationalError, transaction
from django.http import JsonResponse

from hybrid.demonstrations import DemonstrationError, retry_on_contention
from hybrid.models import DemonstrationEvent
from hybrid.verification import is_database_contention

from .models import ConsignmentApplication, MdaConsignmentRequest, UcrDeclaration, allocate_application_number


def _adopt(record, session):
    from .demonstration_ucr import adopt_into_session

    return adopt_into_session(record, session)

logger = logging.getLogger(__name__)

CONSIGNMENT_SAVE_ACTION_CODE = "consignment.saved"
CONSIGNMENT_SUBMIT_ACTION_CODE = "consignment.submitted"


def demonstration_consignment_applies(request):
    from hybrid.demonstrations import recording_enabled
    from .demonstration_ucr import demonstration_save_applies

    return demonstration_save_applies(request) and recording_enabled()


def _bound_session(request):
    from hybrid import demonstrations

    return demonstrations.require_bound_session(request, require_recording=True)


def _parse_payload(request, session):
    """Parse and validate the consignment application payload with the
    ordinary save's own rules, resolving the UCR through the demonstration
    scope (the ordinary manager can't see it). Returns (data, error_response)."""
    from .views import _parse_application_payload

    def _find_ucr(ucr_no):
        return UcrDeclaration.all_objects.filter(
            owner=request.user, ucr_no__iexact=ucr_no,
            status=UcrDeclaration.Status.SUBMITTED, demonstration_session__isnull=False,
        ).first()

    return _parse_application_payload(request, find_ucr=_find_ucr)


def _resolve_demo_ucr(request, session, ucr_no):
    """Resolve a submitted UCR through the demonstration scope."""
    from .demonstration_ucr import get_demonstration_ucr

    record = get_demonstration_ucr(session, ucr_no)
    if record is None:
        return None
    if record.status != "submitted":
        return None
    return record


def save_demonstration_consignment(request):
    """Scoped consignment save; controlled refusals never raise."""
    def _run():
        session = _bound_session(request)
        return _scoped_save(request, session)

    return _with_contention_retry(_run)


def submit_demonstration_consignment(request):
    """Scoped consignment submit; controlled refusals never raise."""
    def _run():
        session = _bound_session(request)
        return _scoped_submit(request, session)

    return _with_contention_retry(_run)


def _with_contention_retry(operation):
    try:
        return operation()
    except DemonstrationError as error:
        return JsonResponse(error.as_json(), status=error.status)
    except (OperationalError, InterfaceError) as error:
        if not is_database_contention(error):
            raise
        logger.warning("Demonstration consignment write met database contention: %s", error)
        busy = DemonstrationError("The simulator is busy. Try again in a moment.", "session_busy", 503)
        return JsonResponse(busy.as_json(), status=busy.status)


def _scoped_save(request, session):
    from hybrid import demonstrations

    demonstrations.assert_route_authorized("application-save", "POST")

    data, error_response = _parse_payload(request, session)
    if error_response is not None:
        return error_response
    ucr = data["ucr"]

    app_id = str(data.get("app_id") or "")
    target = None
    if app_id.isdigit():
        target = ConsignmentApplication.all_objects.filter(
            pk=int(app_id), owner=request.user, demonstration_session__isnull=False,
        ).first()
        if target and target.status != ConsignmentApplication.Status.DRAFT:
            raise DemonstrationError("This application has already been submitted.", "already_submitted", 400)
        _adopt(target, session)

    with transaction.atomic():
        if target is None:
            record = ConsignmentApplication(owner=request.user, demonstration_session=session, ucr=ucr)
        else:
            record = target
        _apply_data(record, data)
        if not record.application_no:
            record.application_no = allocate_application_number()
        record.save()

        event_type = (
            DemonstrationEvent.EventType.RECORD_UPDATED if target is not None
            else DemonstrationEvent.EventType.RECORD_CREATED
        )
        payload = {
            "application_no": record.application_no,
            "regime_code": ucr.regime,
            "result_status": "saved",
        }
        demonstrations.append_record_event(
            request,
            event_type=event_type,
            record_kind="consignment",
            record_id=record.pk,
            action_code=CONSIGNMENT_SAVE_ACTION_CODE,
            payload=payload,
        )

    return JsonResponse({
        "id": record.pk,
        "application_no": record.application_no,
        "status": record.status,
    })


def _scoped_submit(request, session):
    from hybrid import demonstrations

    demonstrations.assert_route_authorized("application-submit", "POST")

    data, error_response = _parse_payload(request, session)
    if error_response is not None:
        return error_response
    app_id = str(data.get("app_id") or "")
    target = ConsignmentApplication.all_objects.filter(
        pk=int(app_id), owner=request.user, demonstration_session__isnull=False,
    ).first() if app_id.isdigit() else None
    if target is None:
        raise DemonstrationError(
            "Save the application before submitting it.", "no_draft_to_submit", 400,
        )
    if target.status != ConsignmentApplication.Status.DRAFT:
        raise DemonstrationError("This application has already been submitted.", "already_submitted", 400)
    _adopt(target, session)

    from django.utils import timezone

    with transaction.atomic():
        _apply_data(target, data)
        target.status = ConsignmentApplication.Status.SUBMITTED
        target.submitted_at = timezone.now()
        target.save()
        payload = {
            "application_no": target.application_no,
            "regime_code": target.ucr.regime,
            "result_status": "submitted",
        }
        demonstrations.append_record_event(
            request,
            event_type=DemonstrationEvent.EventType.RECORD_UPDATED,
            record_kind="consignment",
            record_id=target.pk,
            action_code=CONSIGNMENT_SUBMIT_ACTION_CODE,
            payload=payload,
        )

    return JsonResponse({
        "id": target.pk,
        "application_no": target.application_no,
        "status": target.status,
    })


def _apply_data(record, data):
    from .views import _apply_application_payload

    _apply_application_payload(record, data)


def _requested_source(request, payload, route):
    """What the new MDA request is made from: ``(ucr, form_data, error)``.

    ``Create Application Form`` starts from the UCR alone, ``Copy Application``
    from another recorded application, and ``Create Application By BOE Info``
    from a recorded, assessed BOE (whose UCR it takes)."""
    from .views import (
        BOE_INFO_MDAS, _application_initial_from_ucr, _assessed_boe, _copyable_applications, _form_data_from_boe,
    )
    from .models import MdaAgency

    if route == "consignment-application-from-boe":
        mda = MdaAgency.objects.filter(pk=payload.get("mda_id"), is_active=True).first()
        if mda is None or (mda.code or "").upper() not in BOE_INFO_MDAS:
            raise DemonstrationError(
                "Create Application By BOE Info is for " + ", ".join(BOE_INFO_MDAS) + " only.", "mda_options_invalid", 400)
        declaration, error = _assessed_boe(request, payload.get("job_no"))
        return (None, None, error) if error else (declaration.ucr, _form_data_from_boe(declaration), None)

    source = None
    if route == "consignment-application-copy":
        source = _copyable_applications(request).filter(
            application_no__iexact=str(payload.get("source_no", "")).strip()).first()
        if source is None:
            raise DemonstrationError("No MDA application found with that number.", "mda_not_found", 400)
    ucr_no = str(payload.get("ucr_no", "")).strip()
    ucr = UcrDeclaration.all_objects.filter(
        owner=request.user, ucr_no__iexact=ucr_no,
        status=UcrDeclaration.Status.SUBMITTED, demonstration_session__isnull=False,
    ).first() if ucr_no else None
    if ucr is None:
        raise DemonstrationError("Search and choose an issued UCR number first.", "ucr_not_found", 400)
    return ucr, (source.form_data or {}) if source is not None else _application_initial_from_ucr(ucr), None


def create_demonstration_consignment_mda(request, route="consignment-application-mda-create"):
    """The New Consignment Request panel's three ways to make an application
    (``_requested_source``): create the demonstration-scoped consignment draft
    from the UCR's data and its MDA request, mirroring the ordinary views."""
    from django.urls import reverse
    from hybrid import demonstrations
    from .models import MdaAgency, MdaApplication, MdaProcess
    from .views import (
        _allocate_mda_application_number,
        _application_initial_from_ucr,
        _initial_to_model_fields,
    )

    def _run():
        session = _bound_session(request)
        demonstrations.assert_route_authorized(route, "POST")

        import json as _json

        try:
            payload = _json.loads(request.body.decode("utf-8"))
        except (_json.JSONDecodeError, UnicodeDecodeError):
            payload = None
        if not isinstance(payload, dict):
            raise DemonstrationError("The request body must be a JSON object.", "payload_invalid", 400)
        ucr, form_data, error = _requested_source(request, payload, route)
        if error:
            return error

        consignment_type = str(payload.get("consignment_type", "")).strip().upper()
        master_no = str(payload.get("master_no", "")).strip()
        mda = MdaAgency.objects.filter(pk=payload.get("mda_id"), is_active=True).first()
        application = MdaApplication.objects.filter(
            pk=payload.get("application_id"), mda=mda, is_active=True,
        ).first() if mda else None
        process = MdaProcess.objects.filter(
            pk=payload.get("process_id"), application=application, is_active=True,
        ).first() if application else None
        if mda is None or application is None or process is None:
            raise DemonstrationError("Select the MDA, Application, and Process.", "mda_options_invalid", 400)
        # The same rules as the ordinary create (2026-12-16): CUST's Location, then GSA's registration.
        from .views import _gsa_warning, _mda_location

        location, error = _mda_location(mda, payload)
        if error:
            return error
        if route == "consignment-application-mda-create":  # the ordinary copy and BOE Info don't ask
            warning = _gsa_warning(request.user, mda, ucr, demonstration=True)
            if warning:
                return warning

        initial = _initial_to_model_fields(_application_initial_from_ucr(ucr))
        with transaction.atomic():
            application_record = _adopt(ConsignmentApplication.all_objects.filter(
                owner=request.user, ucr=ucr, status=ConsignmentApplication.Status.DRAFT,
                demonstration_session__isnull=False,
            ).first(), session)
            if application_record is None:
                application_record = ConsignmentApplication(
                    owner=request.user, ucr=ucr, demonstration_session=session,
                    status=ConsignmentApplication.Status.DRAFT, **initial,
                )
                application_record.save()
                # The draft's sequential number is issued on its first explicit
                # save, so the creation event carries none — an empty code would
                # fail the codes-never-text payload rule.
                consignment_payload = {"regime_code": ucr.regime, "result_status": "saved"}
                if application_record.application_no:
                    consignment_payload["application_no"] = application_record.application_no
                demonstrations.append_record_event(
                    request,
                    event_type=DemonstrationEvent.EventType.RECORD_CREATED,
                    record_kind="consignment", record_id=application_record.pk,
                    action_code=CONSIGNMENT_SAVE_ACTION_CODE,
                    payload=consignment_payload,
                )

            record = MdaConsignmentRequest(
                consignment_application=application_record, owner=application_record.owner,
                demonstration_session=session,
                mda=mda, application=application, process=process,
                consignment_type=consignment_type, master_no=master_no, location=location,
                form_data=_json.loads(_json.dumps(form_data, cls=DjangoJSONEncoder)),
            )
            number, sequence_month, monthly_sequence = _allocate_mda_application_number(mda.code, application.code)
            record.application_no = number
            record.sequence_month = sequence_month
            record.monthly_sequence = monthly_sequence
            try:
                record.full_clean(exclude=("form_data",))
            except Exception as exc:
                raise DemonstrationError(str(getattr(exc, "messages", [str(exc)])[0]), "mda_invalid", 400)
            record.save()

            demonstrations.append_record_event(
                request,
                event_type=DemonstrationEvent.EventType.RECORD_CREATED,
                record_kind="mda", record_id=record.pk,
                action_code="mda.saved",
                payload={"application_no": record.application_no, "result_status": "saved"},
            )

        return JsonResponse({
            "url": reverse("mda-consignment-application", args=(record.pk,)),
            "application_no": record.application_no,
        })

    return _with_contention_retry(_run)
