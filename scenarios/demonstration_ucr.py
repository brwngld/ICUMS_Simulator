"""Exact-session access to demonstration UCR records.

``UcrDeclaration.objects`` already excludes demonstration rows, so an ordinary
simulator query is safe without knowing this module exists. What a filtered
manager *cannot* do is authorize a demonstration query: the scope has to be
named explicitly, and it has to be the session the server resolved — never a
value from the request. Every function here takes a resolved
``DemonstrationSession`` and nothing takes a session id.

Stage 1B adds the one approved write: ``save_demonstration_ucr`` creates or
updates a demonstration draft from the Create UCR form while the browser's
bound session is recording. It reuses the ordinary route's parser and field
application, allocates the ``DEMOUCR`` reference with a savepoint-per-attempt
retry against the unique column, and appends the record event inside the same
transaction, so a failed save can never leave a recorded success behind.
"""
import json
import logging
import time

from django.core.exceptions import ValidationError
from django.db import IntegrityError, InterfaceError, OperationalError, connection, transaction
from django.db.models import Q
from django.http import JsonResponse
from django.utils import timezone

from hybrid.models import DemonstrationEvent
from hybrid.verification import driver_sqlstate, is_database_contention

from .models import BoeDeclaration, ConsignmentApplication, MdaConsignmentRequest, UcrDeclaration, allocate_ucr_number

#: The temporary-reference namespace for demonstration drafts. Distinct from
#: ``TEMPUCR`` because the allocator's scan and the table-wide unique column
#: must never be able to hand the same number to a learner and a demonstration.
DEMONSTRATION_TEMP_PREFIX = UcrDeclaration.DEMO_TEMP_PREFIX


def demonstration_ucrs(session):
    """This session's UCR records, and only these.

    The unfiltered manager is the point of entry because demonstration rows are
    exactly what the ordinary manager hides; the session filter is what makes it
    safe. ``owner`` is re-checked against the session's instructor so a row that
    was somehow scoped to this session but owned by someone else stays invisible.
    """
    return (
        UcrDeclaration.all_objects.filter(demonstration_session=session, owner=session.instructor)
        .select_related("owner")
        .order_by("-updated_at")
    )


def instructor_demonstration_rows(model, user):
    """Every recording-made row of ``model`` this instructor owns, from any of
    their recordings. In the studio an instructor continues earlier work just
    as a learner would in the simulator (2026-12-09)."""
    return model.all_objects.filter(owner=user, demonstration_session__isnull=False)


def adopt_into_session(record, session):
    """An application, MDA request or BOE continued in this recording moves
    into it, so the recording's guide, checks and discard all see it
    (2026-12-09). A continued UCR is not moved: the reference flow keeps it
    on the recording that made it."""
    # Only work still in progress moves; a submitted record stays where it was
    # made and is simply used from here.
    if (record is not None and record.demonstration_session_id != session.pk
            and str(getattr(record, "status", "")).lower() in ("draft", "dr")):
        type(record).all_objects.filter(pk=record.pk).update(demonstration_session=session)
        record.demonstration_session = session
    return record


def count_demonstration_ucrs(session):
    return demonstration_ucrs(session).count()


def get_demonstration_ucr(session, record_id):
    """One demonstration record by id, inside the requesting instructor's scope.

    Stage 2F: the scope is the instructor's own demonstration records from any
    session, not only the resolved session — an instructor may continue a
    downstream demonstration from a reference UCR recorded earlier. The security
    essence is unchanged: the record must be a demonstration record **and**
    belong to this instructor, so another instructor's and every ordinary
    record still never resolve. A primary key alone never resolves: a guess, a
    replayed id, or a learner's record all come back as ``None``.
    """
    if isinstance(record_id, bool) or not isinstance(record_id, int) or record_id < 1:
        return None
    return (
        UcrDeclaration.all_objects.filter(
            demonstration_session__isnull=False, owner=session.instructor
        )
        .select_related("owner")
        .filter(pk=record_id)
        .first()
    )


def demonstration_record_in_session(session, *, record_kind, record_id):
    """Whether ``record_kind``/``record_id`` names a record in this instructor's demonstration scope."""
    if record_kind == "ucr":
        return get_demonstration_ucr(session, record_id) is not None
    if record_kind == "consignment":
        return ConsignmentApplication._base_manager.filter(
            owner=session.instructor, demonstration_session__isnull=False, pk=record_id,
        ).exists()
    if record_kind == "mda":
        return MdaConsignmentRequest._base_manager.filter(
            owner=session.instructor, demonstration_session__isnull=False, pk=record_id,
        ).exists()
    if record_kind == "boe":
        return BoeDeclaration._base_manager.filter(
            owner=session.instructor, demonstration_session__isnull=False, pk=record_id,
        ).exists()
    if record_kind == "opt":
        from .models import OptInOutRequest

        return OptInOutRequest.all_objects.filter(
            owner=session.instructor, demonstration_session__isnull=False, pk=record_id,
        ).exists()
    return False


def _move_records_in_use(session):
    """Give a recording the agency requests and applications of this one that its own records build on."""
    for model, below, link in (
        (MdaConsignmentRequest, BoeDeclaration, "idf"),
        (ConsignmentApplication, MdaConsignmentRequest, "consignment_application"),
    ):
        users = below._base_manager.filter(
            demonstration_session__isnull=False, **{f"{link}__demonstration_session": session},
        ).exclude(demonstration_session=session)
        for record_id, other in list(users.values_list(f"{link}_id", "demonstration_session_id")):
            model._base_manager.filter(pk=record_id, demonstration_session=session).update(demonstration_session_id=other)


def delete_demonstration_ucrs(session):
    """Remove this session's records. Ordinary rows cannot be reached.

    Attachment rows cascade with the record they belong to; their stored
    files are deleted once the discard commits, so none is orphaned.
    """
    from django.db import transaction as _transaction

    from .models import BoeObjectionFile, UcrDocumentAttachment

    # A UCR another recording still builds on (its application or BOE) moves
    # into that recording instead of being deleted, so discarding or expiring
    # this one never breaks the other (2026-12-09).
    # The applications and agency requests it builds on move with it (2026-12-22).
    _move_records_in_use(session)
    in_use = {}
    for model in (ConsignmentApplication, BoeDeclaration):
        for ucr_id, other in (
            model._base_manager.filter(ucr__in=demonstration_ucrs(session), demonstration_session__isnull=False)
            .exclude(demonstration_session=session).values_list("ucr_id", "demonstration_session_id")
        ):
            in_use.setdefault(ucr_id, other)
    for ucr_id, other in in_use.items():
        UcrDeclaration.all_objects.filter(pk=ucr_id).update(demonstration_session_id=other)
    doomed = demonstration_ucrs(session).exclude(pk__in=in_use)
    boes = BoeDeclaration._base_manager.filter(demonstration_session=session, owner=session.instructor)
    files = [
        (attachment.file.storage, attachment.file.name)
        for attachment in [
            *UcrDocumentAttachment.objects.filter(ucr__in=doomed),
            *BoeObjectionFile.objects.filter(objection__declaration__in=boes),
        ]
        if attachment.file
    ]
    # What builds on a UCR protects it, so the chain goes from its end: BOE, request, application.
    boes.delete()
    for model in (MdaConsignmentRequest, ConsignmentApplication):
        model._base_manager.filter(demonstration_session=session, owner=session.instructor).delete()
    deleted, _ = doomed.delete()

    def _remove_files():
        for storage, name in files:
            try:
                storage.delete(name)
            except OSError:
                pass

    _transaction.on_commit(_remove_files)
    return deleted


def next_demonstration_temp_no():
    """The next ``DEMOUCR`` reference, allocated against every row in the table."""
    return allocate_ucr_number(DEMONSTRATION_TEMP_PREFIX)


def ordinary_ucr_scope_predicate():
    """The explicit ordinary filter, for querysets that reach a UCR by join.

    A model manager cannot help there: ``UcrDocumentAttachment.objects`` and any
    ``select_related("ucr")`` traverse to the UCR through the base manager, which
    is deliberately unfiltered so foreign keys keep working. A query that starts
    on another model and reads through to a UCR has to name the scope itself.
    """
    return Q(ucr__demonstration_session__isnull=True)


# --- Stage 2F: instructor reference UCR selection ----------------------------
#
# The selected reference lives in the Django session store — no schema change —
# and every read re-resolves the record against the instructor-owned
# demonstration scope, so a stale selection (record expired with an old
# session, or a foreign id planted in the store) simply stops resolving.


#: What "select an existing record" means, per the approved product direction.
REFERENCE_INTENTS = ("copy", "continue")


def _instructor_demo_record(user, record_id):
    """The instructor-owned demonstration record with this id, or ``None``."""
    if isinstance(record_id, bool) or not isinstance(record_id, int) or record_id < 1:
        return None
    return (
        UcrDeclaration.all_objects.filter(
            demonstration_session__isnull=False, owner=user
        )
        .select_related("owner")
        .filter(pk=record_id)
        .first()
    )


def reference_options(user):
    """Every demonstration record this instructor may pick as a reference."""
    return list(
        UcrDeclaration.all_objects.filter(demonstration_session__isnull=False, owner=user)
        .order_by("-updated_at")
        .values("id", "temp_no", "ucr_no", "status", "regime", "exporter_name")
    )


def select_reference(request, record_id, intent):
    """Record the instructor's reference choice in their browser session.

    Zero database writes: selection never touches the reference record. An
    unknown or foreign id is refused exactly like an unknown one; ``continue``
    additionally requires a draft, because that intent addresses the record on
    later saves and a submitted UCR cannot be updated.
    """
    from hybrid import demonstrations

    if intent not in REFERENCE_INTENTS:
        raise demonstrations.DemonstrationError(
            "Choose whether to copy values from the reference or continue from it.",
            "reference_intent_invalid",
            400,
        )
    record = _instructor_demo_record(request.user, record_id)
    if record is None:
        raise demonstrations.DemonstrationError(
            "No such demonstration record is available as a reference.", "reference_not_found", 404
        )
    if intent == "continue" and record.status != UcrDeclaration.Status.DRAFT:
        raise demonstrations.DemonstrationError(
            "Only a draft can be continued; a submitted UCR can be copied.",
            "reference_not_draft",
            400,
        )
    if (
        intent == "continue"
        and record.reference_state in UcrDeclaration.IMMUTABLE_REFERENCE_STATES
    ):
        raise demonstrations.DemonstrationError(
            "An approved or retired reference is immutable and cannot be continued.",
            "reference_immutable",
            400,
        )
    demonstrations.set_reference_selection(request, record.pk, intent)
    return record


def clear_reference(request):
    """Drop the reference selection from the browser session."""
    from hybrid import demonstrations

    demonstrations.clear_reference_selection(request)


def selected_reference(request):
    """The selected ``(record, intent)``, or ``(None, None)``.

    The scope is re-checked on every read; a selection whose record has since
    expired with an old session self-heals by clearing itself, mirroring how a
    stale recording binding is dropped.
    """
    from hybrid import demonstrations

    selection = demonstrations.reference_selection(request)
    if selection is None:
        return None, None
    record_id, intent = selection
    record = _instructor_demo_record(request.user, record_id)
    if record is None:
        demonstrations.clear_reference_selection(request)
        return None, None
    return record, intent


# --- The Stage 1B write: a scoped UCR save -----------------------------------

logger = logging.getLogger(__name__)

#: Attempts to land a free ``DEMOUCR`` reference before the save is refused.
#: The allocator is a read-then-write scan and the unique column is the arbiter,
#: so a lost race is a normal outcome, not an error — but a caller that keeps
#: colliding past this budget is answered with a controlled refusal, never a
#: bare integrity error and never a silently different reference.
REFERENCE_ALLOCATION_ATTEMPTS = 5
REFERENCE_ALLOCATION_BASE_DELAY = 0.02

#: The one ``action_code`` a demonstration save records. The event's
#: ``event_type`` already separates created from updated; the action stays the
#: save the instructor pressed.
UCR_SAVE_ACTION_CODE = "ucr.saved"

#: The Import-UCR foundation's second write: a demonstration submit records the
#: draft → submitted transition the moment it commits, so the captured evidence
#: carries the same shape the learner's own submission will have to satisfy.
UCR_SUBMIT_ACTION_CODE = "ucr.submitted"

#: The provider columns the ordinary parser only fills when the provider section
#: is shown. A demonstration save normalizes a hidden section to blanks rather
#: than inheriting the ordinary route's known ``KeyError`` defect
#: (demonstration-recording-operations.md, open risks).
_PROVIDER_KEYS = ("declarant_code", "code", "name", "country", "address", "contact", "phone", "email", "email_2")

#: Sections of the parsed payload whose *validated* completion a record event
#: may name. A section counts as filled when the server-side parser accepted
#: content in it — codes only, never the values themselves.
SECTION_FIELDS = {
    "provider": ("country", "address", "contact", "phone", "email"),
    "exporter": ("identity", "name", "country", "address", "phone", "contact", "contact_no", "designation"),
    "importer": ("identity", "name", "country", "address", "phone", "contact", "contact_no", "designation"),
}

#: The consignment section is flat in the parsed payload — ``goods``,
#: ``origin``, ``destination`` and ``mode`` are top-level keys, not a
#: ``consignment`` sub-dict like the parties are.
CONSIGNMENT_KEYS = ("goods", "origin", "destination", "mode")


def _filled_sections(parsed):
    """The payload sections the parser just validated as carrying content.

    Derived server-side from the same parsed payload the save/submit applies,
    so the evidence can never name a section the record does not have. The
    documents section counts only when a document row exists; the provider
    section only when it is shown (a hidden section is normalized to blanks).
    Returned deduplicated and ordered: the provider section can carry content
    through both its own branch and the shared section loop, and the event
    payload must name each section once.
    """
    sections = set()
    if parsed.get("show_provider") and any(
        str(parsed.get("provider", {}).get(key, "") or "").strip() for key in _PROVIDER_KEYS
    ):
        sections.add("provider")
    for section, keys in SECTION_FIELDS.items():
        values = parsed.get(section, {})
        if values and any(str(values.get(key, "") or "").strip() for key in keys):
            sections.add(section)
    if any(str(parsed.get(key, "") or "").strip() for key in CONSIGNMENT_KEYS):
        sections.add("consignment")
    if parsed.get("documents"):
        sections.add("documents")
    return sorted(sections)


def demonstration_save_applies(request):
    """Whether this ``ucr-save`` POST belongs to a demonstration.

    The flag is the entry gate and the server-side binding is the discriminator:
    a browser either holds a recording (its key is in the Django session) or it
    does not, and an ordinary save never consults either. A key that no longer
    resolves is *not* ordinary traffic either — the strict save refuses it rather
    than silently writing an ordinary row from a browser that believes it is
    demonstrating.
    """
    from hybrid import demonstrations

    if not demonstrations.recording_enabled():
        return False
    return bool(request.session.get(demonstrations.ACTIVE_SESSION_KEY))


def demonstration_create_draft(request, draft_id):
    """The draft a bound browser's Create UCR screen may load, or ``None``.

    Stage 1B.1: after a save the simulator page re-opens with ``?draft=<id>``,
    and that id names a demonstration record the ordinary manager cannot see —
    resolved through this instructor's demonstration scope (Stage 2F: any of
    the instructor's own sessions, so a continued reference reloads too).
    Stage 2F also adds the reference fallback: with no draft named, a selected
    reference loads as the screen's starting point — a ``continue`` selection
    (draft only) is addressed by later saves, a ``copy`` selection only
    prefills values (the payload carries no id, so saving still creates).
    Binding, ownership, lesson scope and live state are re-derived exactly as
    the save does (``recording`` and ``paused`` both count). Anything that does
    not resolve to this instructor's demonstration scope — an ordinary row,
    another instructor's record, an unknown id, a binding that no longer
    resolves — is ``None``, so the screen renders as if no draft were named
    and never confirms a row it cannot see.
    """
    from hybrid import demonstrations

    if not demonstration_save_applies(request):
        return None
    record = None
    if draft_id is not None and str(draft_id).isdigit():
        try:
            session = demonstrations.require_bound_session(request)
        except demonstrations.DemonstrationError:
            return None
        record = get_demonstration_ucr(session, int(draft_id))
    if record is None:
        selected, intent = selected_reference(request)
        if selected is None:
            return None
        if intent == "continue" and selected.status != UcrDeclaration.Status.DRAFT:
            return None
        # A copy selection is a values source: any status prefills, and the
        # payload carrying no id means saving still creates a new record.
        return selected
    if record.status != UcrDeclaration.Status.DRAFT:
        return None
    return record


def save_demonstration_ucr(request):
    """The scoped save, answered as JSON; controlled refusals never raise.

    Every rule is re-derived server-side — manifest, binding, ownership, draft
    lesson, ``recording`` state, the idle deadline — before the payload is even
    parsed, exactly as the lifecycle endpoints do. Field errors keep the
    ordinary route's ``{"errors": …}`` shape so the simulator page's own
    handling works unchanged.
    """
    from hybrid import demonstrations

    try:
        return _save_demonstration_ucr(request)
    except demonstrations.DemonstrationError as error:
        return JsonResponse(error.as_json(), status=error.status)
    except (OperationalError, InterfaceError) as error:
        # The last net, as in hybrid.demonstration_views: the service retried its
        # own collisions, so reaching here means a lock surfaced while the
        # request was only reading. Anything else is re-raised, because a
        # swallowed defect looks exactly like a busy server.
        if not is_database_contention(error):
            raise
        logger.warning("Demonstration UCR save met database contention: %s", error)
        busy = demonstrations.DemonstrationError(
            "The demonstration is busy. Try again in a moment.", "session_busy", 503
        )
        return JsonResponse(busy.as_json(), status=busy.status)


def _save_demonstration_ucr(request):
    from hybrid import demonstrations

    demonstrations.assert_route_authorized("ucr-save", "POST")

    # The whole save re-runs when a lock aborts it — the same treatment every
    # lifecycle control gets — because an aborted attempt committed nothing and
    # a retry re-derives the session, the idempotency pre-check and the
    # reference allocation against table truth. The budget's exhaustion is the
    # controlled 503, not a driver exception reaching the browser.
    def attempt():
        session = demonstrations.require_bound_session(request, require_recording=True)
        return _scoped_save(request, session)

    return demonstrations.retry_on_contention(attempt)


def _scoped_save(request, session):
    from hybrid import demonstrations

    parsed, errors = _parsed_payload(request)
    if errors:
        return JsonResponse({"errors": errors}, status=400)
    refused = _attachment_refusal(parsed, request)
    if refused is not None:
        return refused

    key = demonstrations.client_idempotency_key(_request_idempotency_key(request))

    # A repeated request answers with the record its key already saved: no
    # second row, no second event, no second reference burned.
    record, event = _record_for_key(session, key)
    if record is not None:
        return _saved_response(record, event)

    draft_id = parsed.get("draft_id")
    if draft_id is None:
        # Stage 2F: only a "continue" reference selection addresses the selected
        # record on saves that name no draft — continuing from an earlier
        # demonstration never silently creates a duplicate. A "copy" selection
        # is a values source: saving still creates a new record.
        selected, intent = selected_reference(request)
        if selected is not None and intent == "continue":
            draft_id = selected.pk
    target = None
    if draft_id is not None:
        target = get_demonstration_ucr(session, draft_id)
        if target is None:
            # An ordinary draft of one's own, another session's record, or an
            # unknown id — all the same refusal. A demonstration save never
            # falls through to an ordinary write.
            raise demonstrations.DemonstrationError(
                "This declaration is not available for this operation.", "record_out_of_scope", 403
            )
        if target.status != UcrDeclaration.Status.DRAFT:
            raise demonstrations.DemonstrationError("This UCR has already been submitted.", "already_submitted", 400)
        if target.reference_state in UcrDeclaration.IMMUTABLE_REFERENCE_STATES:
            # Stage R4-A: an approved or retired reference is frozen — a stale
            # continue-selection cannot mutate it either.
            raise demonstrations.DemonstrationError(
                "This UCR is an approved or retired instructor reference and cannot be modified.",
                "reference_immutable",
                400,
            )

    try:
        with transaction.atomic():
            if target is None:
                record = _insert_scoped_record(session, parsed)
                event_type = DemonstrationEvent.EventType.RECORD_CREATED
                payload = {
                    "regime_code": parsed["regime"],
                    "result_status": "saved",
                    "filled_sections": _filled_sections(parsed),
                }
            else:
                record = target
                before = {name: getattr(record, name) for name in demonstrations.DEMONSTRATION_UCR_FIELDS}
                _apply_payload(record, parsed)
                record.save()
                event_type = DemonstrationEvent.EventType.RECORD_UPDATED
                payload = {
                    "regime_code": parsed["regime"],
                    "result_status": "updated",
                    "filled_sections": _filled_sections(parsed),
                }
                changed = sorted(name for name, value in before.items() if value != getattr(record, name))
                if changed:
                    payload["changed_fields"] = changed
            event = demonstrations.append_record_event(
                request,
                event_type=event_type,
                record_kind="ucr",
                record_id=record.pk,
                action_code=UCR_SAVE_ACTION_CODE,
                payload=payload,
                idempotency_key=key,
            )
            if event.record_id == record.pk:
                _store_attachments(record, request)
            if event.record_id != record.pk:
                # This key was claimed by a concurrent twin while this attempt
                # wrote its own row. The twin's record is the answer; the
                # duplicate this attempt wrote must not survive the request.
                transaction.set_rollback(True)
                raise _KeyClaimed(event)
    except _KeyClaimed as claimed:
        record = get_demonstration_ucr(session, claimed.event.record_id)
        if record is None:
            raise demonstrations.DemonstrationError(
                "That record does not belong to this demonstration.", "record_out_of_scope", 403
            ) from None
        event = claimed.event
    return _saved_response(record, event)


def _attachment_refusal(parsed, request):
    """The ordinary save's attachment rules (2026-12-04: demonstrations may
    attach documents, so a lesson can show and check them). Returns the
    ordinary error response, or None."""
    from django.core.exceptions import ValidationError

    from .views import _validate_ucr_attachments

    try:
        _validate_ucr_attachments(parsed["documents"], request)
    except ValidationError as error:
        return JsonResponse({"error": error.messages[0]}, status=400)
    return None


def _store_attachments(record, request):
    from .views import _save_ucr_attachments

    _save_ucr_attachments(record, request)


def _attachment_names(record):
    """The saved file name per document row. No link: the file route serves
    learner records only, so the page shows the name as plain text."""
    first_by_row = {}
    for attachment in record.attachments.all():
        first_by_row.setdefault(attachment.row_index, attachment)
    return [
        {"row_index": row_index, "name": attachment.original_name, "url": ""}
        for row_index, attachment in sorted(first_by_row.items())
    ]


class _KeyClaimed(Exception):
    """Control flow only: the idempotency key belonged to an earlier save."""

    def __init__(self, event):
        super().__init__(event)
        self.event = event


def _parsed_payload(request):
    """The ordinary route's own validation and normalization, untouched."""
    from .views import _parse_ucr_payload

    return _parse_ucr_payload(request)


def _apply_payload(record, parsed):
    """The ordinary route's field application, with the hidden-provider shape."""
    from .views import _apply_ucr_payload

    if not parsed["show_provider"]:
        parsed = {**parsed, "provider": {key: "" for key in _PROVIDER_KEYS}}
    _apply_ucr_payload(record, parsed)


def _request_idempotency_key(request):
    """The save's retry key: a form field beside the payload, or a JSON body key.

    Absent means a fresh key for a fresh action, exactly like the lifecycle
    endpoints; a malformed supplied key is refused, never replaced. The body
    fallback is JSON-only: a multipart stream is consumed by ``request.POST``
    during payload parsing, and touching ``request.body`` afterwards raises —
    the browser always posts multipart, so this is the shape that matters.
    """
    value = request.POST.get("idempotency_key")
    if value in (None, "") and not (request.content_type or "").startswith("multipart/form-data"):
        try:
            body = json.loads(request.body.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError, TypeError):
            body = None
        if isinstance(body, dict):
            value = body.get("idempotency_key")
    return value


def _record_for_key(session, key):
    """The record a previous save with this key produced, with its event."""
    event = DemonstrationEvent.objects.filter(
        session=session,
        idempotency_key=key,
        event_type__in=(DemonstrationEvent.EventType.RECORD_CREATED, DemonstrationEvent.EventType.RECORD_UPDATED),
        record_id__isnull=False,
    ).first()
    if event is None:
        return None, None
    return get_demonstration_ucr(session, event.record_id), event


def _insert_scoped_record(session, parsed):
    """Create the demonstration draft, allocating its reference with bounded retries.

    Each attempt owns a savepoint: under READ COMMITTED two callers can be
    handed the same candidate and the loser finds out only when its ``INSERT``
    hits the table-wide unique column. That error aborts a PostgreSQL
    transaction, so it must roll back only this attempt; the retry re-runs the
    allocator against table truth and can never re-present the conflicting
    reference. No row lock is taken around the scan — a new row has nothing to
    lock, and locking ``UcrDeclaration`` rows would contend with the lifecycle
    transitions for no protection the unique index does not already give.
    """
    from hybrid import demonstrations

    for attempt in range(REFERENCE_ALLOCATION_ATTEMPTS):
        try:
            with transaction.atomic():
                record = UcrDeclaration(owner=session.instructor, demonstration_session=session)
                _apply_payload(record, parsed)
                record.temp_no = allocate_ucr_number(UcrDeclaration.DEMO_TEMP_PREFIX)
                record.save()
                return record
        except IntegrityError as error:
            if not _is_reference_conflict(error):
                raise
        except ValidationError:
            # The allocator's own bounded scan came up empty; give it another
            # turn rather than surfacing its message as a 500.
            pass
        if attempt + 1 < REFERENCE_ALLOCATION_ATTEMPTS:
            time.sleep(REFERENCE_ALLOCATION_BASE_DELAY * (attempt + 1))
    raise demonstrations.DemonstrationError(
        "Could not allocate the next reference number. Please try again.", "reference_busy", 503
    )


def _is_reference_conflict(error):
    """Whether this integrity error is the unique column refusing a duplicate.

    Classified by the driver's own SQLSTATE first (PostgreSQL 23505, named for
    this table's reference columns), with SQLite's message wording as the
    fallback — never a broad "any unique error" that could swallow a genuinely
    unexpected constraint.
    """
    message = str(error).lower()
    if driver_sqlstate(error) == "23505":
        return "scenarios_ucrdeclaration" in message and ("temp_no" in message or "ucr_no" in message)
    if connection.vendor == "sqlite":
        return "unique constraint failed" in message and "scenarios_ucrdeclaration.temp_no" in message
    return False


def _saved_response(record, event):
    """The shape the simulator page already reads, plus what was recorded.

    ``demonstration`` is what the page's script reads to keep its message
    honest inside a recording: the save landed on the demonstration timeline,
    not in the learner's records. Since the Import-UCR foundation a
    demonstration may also submit, so the page enables Submit after a save.
    """
    return JsonResponse(
        {
            "id": record.pk,
            "temp_no": record.temp_no,
            "status": record.status,
            "attachments": _attachment_names(record),
            "demonstration": True,
            "recorded": {
                "event_id": str(event.pk),
                "sequence": event.sequence,
                "action_code": event.action_code,
            },
        }
    )


# --- The Import-UCR foundation write: a scoped UCR submit ---------------------


def demonstration_submit_applies(request):
    """Whether this ``ucr-submit`` POST belongs to a demonstration.

    The same discriminator as the save: the entry flag plus the server-side
    binding in the Django session. A browser that believes it is demonstrating
    but whose binding no longer resolves is refused by the scoped service, not
    silently written as an ordinary submission.
    """
    from hybrid import demonstrations

    if not demonstrations.recording_enabled():
        return False
    return bool(request.session.get(demonstrations.ACTIVE_SESSION_KEY))


def submit_demonstration_ucr(request):
    """The scoped submit, answered as JSON; controlled refusals never raise.

    Mirrors the scoped save exactly — every rule re-derived server-side
    (manifest, binding, ownership, ``recording`` state, the idle deadline) —
    and reuses the ordinary route's parser, field application and final-number
    allocator so the demonstration's submission is the real procedure, not a
    parallel one. The record stays scoped to the session: a submitted
    demonstration UCR is still invisible to learners and excluded from the
    creation ledger.
    """
    from hybrid import demonstrations

    try:
        return _submit_demonstration_ucr(request)
    except demonstrations.DemonstrationError as error:
        return JsonResponse(error.as_json(), status=error.status)
    except (OperationalError, InterfaceError) as error:
        if not is_database_contention(error):
            raise
        logger.warning("Demonstration UCR submit met database contention: %s", error)
        busy = demonstrations.DemonstrationError(
            "The demonstration is busy. Try again in a moment.", "session_busy", 503
        )
        return JsonResponse(busy.as_json(), status=busy.status)


def _submit_demonstration_ucr(request):
    from hybrid import demonstrations

    demonstrations.assert_route_authorized("ucr-submit", "POST")

    def attempt():
        session = demonstrations.require_bound_session(request, require_recording=True)
        return _scoped_submit(request, session)

    return demonstrations.retry_on_contention(attempt)


def _scoped_submit(request, session):
    from hybrid import demonstrations

    parsed, errors = _parsed_payload(request)
    if errors:
        return JsonResponse({"errors": errors}, status=400)
    refused = _attachment_refusal(parsed, request)
    if refused is not None:
        return refused

    key = demonstrations.client_idempotency_key(_request_idempotency_key(request))

    record, event = _record_for_key(session, key)
    if record is not None:
        return _submit_response(record, event)

    draft_id = parsed.get("draft_id")
    target = None
    if draft_id is not None:
        target = get_demonstration_ucr(session, draft_id)
    if target is None:
        # A submit addresses the draft the browser just saved; the create page
        # always carries ``?draft=<id>`` by then. Without one — or naming a
        # row outside this demonstration scope — there is nothing to submit,
        # and the demonstration never falls through to an ordinary write.
        raise demonstrations.DemonstrationError(
            "Save the UCR as a draft before submitting it.", "no_draft_to_submit", 400
        )
    if target.status != UcrDeclaration.Status.DRAFT:
        raise demonstrations.DemonstrationError("This UCR has already been submitted.", "already_submitted", 400)
    if target.reference_state in UcrDeclaration.IMMUTABLE_REFERENCE_STATES:
        raise demonstrations.DemonstrationError(
            "This UCR is an approved or retired instructor reference and cannot be modified.",
            "reference_immutable",
            400,
        )

    try:
        with transaction.atomic():
            before = {name: getattr(target, name) for name in demonstrations.DEMONSTRATION_UCR_FIELDS}
            _apply_payload(target, parsed)
            target.ucr_no = allocate_ucr_number(UcrDeclaration.UCR_PREFIX)
            target.status = UcrDeclaration.Status.SUBMITTED
            target.submitted_at = timezone.now()
            target.save()
            changed = sorted(name for name, value in before.items() if value != getattr(target, name))
            payload = {
                "regime_code": parsed["regime"],
                "result_status": "submitted",
                "filled_sections": _filled_sections(parsed),
            }
            if changed:
                payload["changed_fields"] = changed
            event = demonstrations.append_record_event(
                request,
                event_type=DemonstrationEvent.EventType.RECORD_UPDATED,
                record_kind="ucr",
                record_id=target.pk,
                action_code=UCR_SUBMIT_ACTION_CODE,
                payload=payload,
                idempotency_key=key,
            )
            if event.record_id == target.pk:
                _store_attachments(target, request)
            if event.record_id != target.pk:
                transaction.set_rollback(True)
                raise _KeyClaimed(event)
    except _KeyClaimed as claimed:
        record = get_demonstration_ucr(session, claimed.event.record_id)
        if record is None:
            raise demonstrations.DemonstrationError(
                "That record does not belong to this demonstration.", "record_out_of_scope", 403
            ) from None
        event = claimed.event
    return _submit_response(target, event)


def _submit_response(record, event):
    """The ordinary submit's response shape, plus the demonstration markers.

    ``detail_url`` points at the read-only detail screen; the simulator page
    redirects there and the navigation is captured like any other screen.
    """
    from django.urls import reverse

    return JsonResponse(
        {
            "id": record.pk,
            "temp_no": record.temp_no,
            "ucr_no": record.ucr_no,
            "status": record.status,
            "detail_url": reverse("ucr-detail", args=(record.pk,)),
            "attachments": _attachment_names(record),
            "demonstration": True,
            "recorded": {
                "event_id": str(event.pk),
                "sequence": event.sequence,
                "action_code": event.action_code,
            },
        }
    )
