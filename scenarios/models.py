import uuid
import re
import secrets
from django.conf import settings

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone

from .country_codes import COUNTRY_CODE_SET


class TrainingStakeholder(models.Model):
    """Fictional stakeholder available to the UCR TIN/NID lookup."""

    class TinType(models.TextChoices):
        INDIVIDUAL = "P00", "Individual / sole proprietor (P00)"
        COMPANY = "C00", "Company / partnership (C00)"
        GOVERNMENT = "G00", "Government agency (G00)"
        FOREIGN_MISSION = "Q00", "Foreign mission (Q00)"
        INSTITUTION = "V00", "Public institution / trust / co-operative (V00)"
        NID = "GHA", "National ID (GHA)"

    ROLE_CHOICES = (
        ("importer", "Importer"), ("exporter", "Exporter"),
        ("cha", "CHA / Declarant"), ("freight_forwarder", "Freight Forwarder"),
        ("other", "Other"),
    )

    tin_type = models.CharField(max_length=3, choices=TinType.choices, default=TinType.COMPANY)
    code = models.CharField(max_length=13, unique=True, blank=True, help_text="11-character TIN or 13-character GHA NID.")
    name = models.CharField(max_length=180)
    description = models.CharField(max_length=180, blank=True)
    address = models.TextField(blank=True)
    roles = models.JSONField(default=list, blank=True)
    is_active = models.BooleanField(default=True)
    merged_into = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="merged_codes", help_text="Optional: this code resolves to the selected surviving TIN. The survivor's details take precedence.")

    class Meta:
        ordering = ("code", "name")
        constraints = [models.UniqueConstraint(Lower("code"), name="unique_training_tin_case_insensitive")]

    def clean(self):
        super().clean()
        self.code = self.code.strip().upper()
        suffix_length = 10 if self.tin_type == self.TinType.NID else 8
        if not re.fullmatch(re.escape(self.tin_type) + rf"[A-Z0-9]{{{suffix_length}}}", self.code):
            raise ValidationError({"code": "Enter an 11-character TIN beginning P00, C00, G00, Q00 or V00, or a 13-character GHA NID."})
        self.name = self.name.strip()
        if self.pk:
            for alias in self.additional_names.filter(name__iexact=self.name):
                if set(alias.roles) & set(self.roles):
                    raise ValidationError({"name": "This name already has one or more of the selected roles under this TIN."})
        if self.merged_into_id:
            if self.pk == self.merged_into_id:
                raise ValidationError({"merged_into": "A TIN cannot merge into itself."})
            if self.merged_into.merged_into_id:
                raise ValidationError({"merged_into": "Choose the surviving TIN, not another merged code."})
            if self.pk and self.merged_into.merged_into_id == self.pk:
                raise ValidationError({"merged_into": "This would create a merge cycle."})
        allowed_roles = {key for key, _ in self.ROLE_CHOICES}
        if not isinstance(self.roles, list) or any(role not in allowed_roles for role in self.roles):
            raise ValidationError({"roles": "Select one or more listed stakeholder roles."})

    def __str__(self):
        return f"{self.code} · {self.name}"


class TrainingStakeholderName(models.Model):
    stakeholder = models.ForeignKey(TrainingStakeholder, on_delete=models.CASCADE, related_name="additional_names")
    name = models.CharField(max_length=180)
    address = models.TextField(blank=True)
    roles = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ("name",)

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        self.name = self.name.strip()
        if self.stakeholder_id:
            if self.stakeholder.name.strip().casefold() == self.name.casefold() and set(self.stakeholder.roles) & set(self.roles):
                raise ValidationError({"name": "This name already has one or more of the selected roles under this TIN."})
            for alias in TrainingStakeholderName.objects.filter(stakeholder_id=self.stakeholder_id, name__iexact=self.name).exclude(pk=self.pk):
                if set(alias.roles) & set(self.roles):
                    raise ValidationError({"name": "This name already has one or more of the selected roles under this TIN."})
        allowed_roles = {key for key, _ in TrainingStakeholder.ROLE_CHOICES}
        if not isinstance(self.roles, list) or any(role not in allowed_roles for role in self.roles):
            raise ValidationError({"roles": "Select one or more listed stakeholder roles."})


class TrainingServiceProvider(models.Model):
    """Fictitious declarant details, used by the accounts linked to it; with no accounts it is shared with everyone.

    Several accounts may work for one service provider (Bernard, 2026-12-19); it was one account each before.
    """

    accounts = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="service_providers", verbose_name="Accounts", help_text="Choose the students and other accounts that work for this service provider. Leave empty to make this record available to everyone in the training simulator.")
    declarant_prefix = models.CharField(max_length=2, default="CH", help_text="Two letters used when generating the declarant code, e.g. CH.")
    declarant_code = models.CharField(max_length=8, unique=True, blank=True, editable=False)
    code = models.CharField(max_length=13, help_text="The service provider's 11-character TIN or 13-character NID, not the declarant code.")
    name = models.CharField(max_length=180)
    country_code = models.CharField(max_length=2, default="GH")
    address = models.TextField()
    contact_name = models.CharField(max_length=180, blank=True)
    contact_designation = models.CharField(max_length=100, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    email = models.EmailField(blank=True)
    email_2 = models.EmailField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("declarant_code", "name")

    def clean(self):
        super().clean()
        self.code = self.code.strip().upper()
        self.declarant_prefix = self.declarant_prefix.strip().upper()
        self.country_code = self.country_code.strip().upper()
        if not re.fullmatch(r"[A-Z]{2}", self.declarant_prefix):
            raise ValidationError({"declarant_prefix": "Enter exactly two letters."})
        if not re.fullmatch(r"(?:P00|C00|G00|Q00|V00)[A-Z0-9]{8}|GHA[A-Z0-9]{10}", self.code):
            raise ValidationError({"code": "Enter a valid 11-character TIN or 13-character GHA NID."})
        if len(self.country_code) != 2 or self.country_code not in COUNTRY_CODE_SET:
            raise ValidationError({"country_code": "Enter a known two-letter country code, or use the search button to pick one."})

    def __str__(self):
        return f"{self.declarant_code} · {self.code}, {self.name}"

    def save(self, *args, **kwargs):
        if not self.declarant_code:
            prefix = self.declarant_prefix.strip().upper()
            for _ in range(100):
                candidate = f"{prefix}{secrets.randbelow(1000000):06d}"
                if not type(self).objects.filter(declarant_code=candidate).exists():
                    self.declarant_code = candidate
                    break
            else:
                raise ValidationError("Could not allocate a unique declarant code. Please try again.")
        super().save(*args, **kwargs)

from onboarding.models import Enrolment
from learning.models import Module


class Scenario(models.Model):
    class Area(models.TextChoices):
        IMPORT = "import", "Import"
        EXPORT = "export", "Export"
        TRANSIT = "transit", "Transit"
        WAREHOUSE = "warehouse", "Warehouse"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.SlugField(max_length=80, unique=True)
    title = models.CharField(max_length=180)
    area = models.CharField(max_length=16, choices=Area.choices)

    def __str__(self):
        return self.title


class ScenarioVersion(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"
        RETIRED = "retired", "Retired"

    class AssistanceMode(models.TextChoices):
        BEGINNER = "beginner", "Beginner"
        INTERMEDIATE = "intermediate", "Intermediate"
        ADVANCED = "advanced", "Advanced"
        COMPETENCY = "competency", "Competency assessment"

    class ReferenceStatus(models.TextChoices):
        CONCEPTUAL = "conceptual", "Conceptual placeholder"
        VERIFIED = "verified", "Reference verified"
        ADAPTED = "adapted", "Deliberately adapted"
        TBC = "tbc", "To be confirmed"

    class Purpose(models.TextChoices):
        PRACTICE = "practice", "Practice"
        MODULE_ASSESSMENT = "module_assessment", "Practical module assessment"
        COMPETENCY = "competency", "Practical competency assessment"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    scenario = models.ForeignKey(Scenario, on_delete=models.PROTECT, related_name="versions")
    module = models.ForeignKey(Module, blank=True, null=True, on_delete=models.PROTECT, related_name="guided_practicals")
    version = models.PositiveIntegerField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT)
    assistance_mode = models.CharField(max_length=16, choices=AssistanceMode.choices, default=AssistanceMode.BEGINNER)
    purpose = models.CharField(max_length=20, choices=Purpose.choices, default=Purpose.PRACTICE)
    maximum_attempts = models.PositiveIntegerField(blank=True, null=True, help_text="Leave blank for unlimited attempts.")
    reference_status = models.CharField(max_length=16, choices=ReferenceStatus.choices, default=ReferenceStatus.CONCEPTUAL)
    briefing = models.TextField()
    learning_objective = models.TextField()
    initial_data = models.JSONField(default=dict, blank=True)
    published_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("scenario", "version"), name="unique_scenario_version")]
        ordering = ("scenario__title", "version")

    def __str__(self):
        return f"{self.scenario.title} v{self.version}"

    def clean(self):
        super().clean()
        if not isinstance(self.initial_data, dict):
            raise ValidationError({"initial_data": "Initial data must be a JSON object."})
        if self.purpose == self.Purpose.COMPETENCY and self.assistance_mode != self.AssistanceMode.COMPETENCY:
            raise ValidationError({"assistance_mode": "A competency assessment must use Competency assistance mode."})


class ScenarioState(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    scenario_version = models.ForeignKey(ScenarioVersion, on_delete=models.CASCADE, related_name="states")
    key = models.SlugField(max_length=80)
    label = models.CharField(max_length=180)
    guidance = models.TextField(blank=True)
    order = models.PositiveIntegerField(default=1)
    is_initial = models.BooleanField(default=False)
    is_terminal = models.BooleanField(default=False)
    binding = models.JSONField(
        default=dict,
        blank=True,
        help_text="Optional simulator task for this step: {'route': <registry route name>, 'task': <label>, 'verify': {'record': 'ucr|boe|consignment|mda', 'status': <record status>}}.",
    )

    class Meta:
        ordering = ("order", "label")
        constraints = [
            models.UniqueConstraint(fields=("scenario_version", "key"), name="unique_scenario_state_key"),
            models.UniqueConstraint(fields=("scenario_version",), condition=models.Q(is_initial=True), name="one_initial_state_per_scenario_version"),
        ]

    def __str__(self):
        return self.label


class ScenarioActionDefinition(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    scenario_version = models.ForeignKey(ScenarioVersion, on_delete=models.CASCADE, related_name="action_definitions")
    code = models.SlugField(max_length=80)
    label = models.CharField(max_length=180)
    from_state = models.ForeignKey(ScenarioState, blank=True, null=True, on_delete=models.CASCADE, related_name="outgoing_actions")
    to_state = models.ForeignKey(ScenarioState, blank=True, null=True, on_delete=models.PROTECT, related_name="incoming_actions")
    conditions = models.JSONField(default=dict, blank=True, help_text="Required state-data key/value pairs.")
    effects = models.JSONField(default=dict, blank=True, help_text="State-data key/value pairs applied after the action.")
    success_feedback = models.TextField(blank=True)
    beginner_hint = models.TextField(blank=True)
    order = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ("order", "label")
        constraints = [models.UniqueConstraint(fields=("scenario_version", "code"), name="unique_scenario_action_code")]

    def clean(self):
        super().clean()
        for field_name in ("from_state", "to_state"):
            state = getattr(self, field_name)
            if state and state.scenario_version_id != self.scenario_version_id:
                raise ValidationError({field_name: "The state must belong to this scenario version."})
        if not isinstance(self.conditions, dict):
            raise ValidationError({"conditions": "Conditions must be a JSON object."})
        if not isinstance(self.effects, dict):
            raise ValidationError({"effects": "Effects must be a JSON object."})

    def __str__(self):
        return self.label


class ScenarioDocument(models.Model):
    class PdfLayout(models.TextChoices):
        GENERIC = "generic", "General customs document"
        BILL_OF_LADING = "bill_of_lading", "Bill of Lading"
        COMMERCIAL_INVOICE = "commercial_invoice", "Commercial Invoice"
        PACKING_LIST = "packing_list", "Packing List"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    scenario_version = models.ForeignKey(ScenarioVersion, on_delete=models.CASCADE, related_name="documents")
    document_type = models.CharField(max_length=80)
    title = models.CharField(max_length=180)
    reference = models.CharField(max_length=100, blank=True)
    pdf_layout = models.CharField(max_length=24, choices=PdfLayout.choices, default=PdfLayout.GENERIC)
    learner_data = models.JSONField(default=dict, blank=True)
    evaluator_data = models.JSONField(default=dict, blank=True)
    order = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ("order", "title")

    def __str__(self):
        return self.title

    def clean(self):
        super().clean()
        if not isinstance(self.learner_data, dict):
            raise ValidationError({"learner_data": "Learner data must be a JSON object."})
        if not isinstance(self.evaluator_data, dict):
            raise ValidationError({"evaluator_data": "Evaluator data must be a JSON object."})


class BillOfLading(models.Model):
    class Template(models.TextChoices):
        CARRIER_GRID = "carrier_grid", "Carrier Grid BL"
        OCEAN_TRANSPORT = "ocean_transport", "Ocean Transport BL"
        MULTIMODAL = "multimodal", "Multimodal BL"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    scenario_version = models.ForeignKey(ScenarioVersion, on_delete=models.CASCADE, related_name="bills_of_lading")
    title = models.CharField(max_length=180, default="Fictitious Bill of Lading")
    reference = models.CharField(max_length=100, unique=True)
    template = models.CharField(max_length=24, choices=Template.choices, default=Template.CARRIER_GRID)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT)
    carrier = models.CharField(max_length=180)
    carrier_agent = models.TextField(blank=True)
    shipper = models.TextField()
    consignee = models.TextField()
    notify_party = models.TextField(blank=True)
    booking_reference = models.CharField(max_length=100, blank=True)
    shipper_reference = models.CharField(max_length=100, blank=True)
    original_status = models.CharField(max_length=80, default="Non-negotiable training copy")
    number_of_originals = models.PositiveSmallIntegerField(default=0)
    vessel = models.CharField(max_length=180)
    voyage_number = models.CharField(max_length=80)
    place_of_receipt = models.CharField(max_length=180, blank=True)
    port_of_loading = models.CharField(max_length=180)
    port_of_discharge = models.CharField(max_length=180)
    place_of_delivery = models.CharField(max_length=180, blank=True)
    freight_terms = models.CharField(max_length=180, blank=True)
    shippers_declared_value = models.CharField(max_length=100, blank=True, help_text="Optional BL declaration; this is not the commercial invoice total.")
    place_of_issue = models.CharField(max_length=180, blank=True)
    date_of_issue = models.DateField(blank=True, null=True)
    shipped_on_board_date = models.DateField(blank=True, null=True)
    additional_declarations = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-updated_at", "title")
        verbose_name = "Bill of Lading"
        verbose_name_plural = "Bills of Lading"

    def __str__(self):
        return f"{self.reference} - {self.title}"


class BillOfLadingCargoItem(models.Model):
    class CargoType(models.TextChoices):
        VEHICLE = "vehicle", "Vehicle"
        GENERAL = "general", "General merchandise"
        PERSONAL_EFFECTS = "personal_effects", "Household or personal effects"
        MACHINERY = "machinery", "Machinery"
        OTHER = "other", "Other cargo"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    bill_of_lading = models.ForeignKey(BillOfLading, on_delete=models.CASCADE, related_name="cargo_items")
    order = models.PositiveIntegerField(default=1)
    cargo_type = models.CharField(max_length=24, choices=CargoType.choices, default=CargoType.GENERAL)
    container_number = models.CharField(max_length=30)
    seal_number = models.CharField(max_length=30, blank=True)
    container_type = models.CharField(max_length=80, blank=True)
    marks_and_numbers = models.TextField(blank=True)
    package_quantity = models.PositiveIntegerField(default=1)
    package_type = models.CharField(max_length=80, default="package")
    goods_description = models.TextField(blank=True)
    vehicle_year = models.PositiveSmallIntegerField("Year of manufacture", blank=True, null=True)
    vehicle_make = models.CharField("Make or manufacturer", max_length=80, blank=True)
    vehicle_model = models.CharField("Model", max_length=100, blank=True)
    vin_or_chassis = models.CharField("VIN, chassis or serial number", max_length=80, blank=True)
    hs_code = models.CharField(max_length=24, blank=True)
    gross_weight = models.DecimalField(max_digits=12, decimal_places=3)
    weight_unit = models.CharField(max_length=12, default="KGM")
    measurement = models.DecimalField(max_digits=12, decimal_places=3, blank=True, null=True)
    measurement_unit = models.CharField(max_length=12, default="MTQ")

    class Meta:
        ordering = ("order", "id")

    def __str__(self):
        return f"{self.container_number}: {self.goods_description[:60]}"

    def clean(self):
        super().clean()
        if self.cargo_type == self.CargoType.VEHICLE:
            missing = [name for name in ("vehicle_year", "vehicle_make", "vehicle_model", "vin_or_chassis") if not getattr(self, name)]
            if missing:
                raise ValidationError({name: "This vehicle detail is required." for name in missing})
        elif self.cargo_type in (self.CargoType.GENERAL, self.CargoType.PERSONAL_EFFECTS, self.CargoType.MACHINERY, self.CargoType.OTHER) and not self.goods_description.strip():
            raise ValidationError({"goods_description": "Describe this cargo item."})


class CommercialDocument(models.Model):
    class DocumentType(models.TextChoices):
        INVOICE = "invoice", "Commercial invoice"
        PROFORMA_INVOICE = "proforma_invoice", "Proforma invoice"
        PACKING_LIST = "packing_list", "Packing list"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    scenario_version = models.ForeignKey(ScenarioVersion, on_delete=models.CASCADE, related_name="commercial_documents")
    document_type = models.CharField(max_length=16, choices=DocumentType.choices, default=DocumentType.INVOICE)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT)
    title = models.CharField(max_length=180, default="Fictitious commercial document")
    reference = models.CharField(max_length=100, unique=True)
    document_date = models.DateField(blank=True, null=True)
    exporter_name = models.CharField(max_length=180)
    exporter_address = models.TextField(blank=True)
    exporter_contact = models.CharField(max_length=180, blank=True)
    consignee_name = models.CharField(max_length=180)
    consignee_address = models.TextField(blank=True)
    currency = models.CharField(max_length=8, default="USD")
    container_reference = models.CharField(max_length=180, blank=True)
    payment_terms = models.CharField(max_length=180, blank=True)
    fob = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    freight = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    insurance = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-updated_at", "title")

    def __str__(self):
        return f"{self.reference} - {self.title}"

    def clean(self):
        super().clean()
        if self.document_type == self.DocumentType.PACKING_LIST:
            for name in ("fob", "freight", "insurance"):
                if getattr(self, name) not in (None, ""):
                    raise ValidationError({name: "Packing lists do not contain commercial totals."})


class CommercialDocumentLine(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document = models.ForeignKey(CommercialDocument, on_delete=models.CASCADE, related_name="line_items")
    order = models.PositiveIntegerField(default=1)
    description = models.TextField()
    quantity = models.DecimalField(max_digits=12, decimal_places=3, default=1)
    quantity_unit = models.CharField(max_length=32, default="pcs")
    package_count = models.PositiveIntegerField(blank=True, null=True)
    pieces_per_package = models.CharField(max_length=80, blank=True)
    net_weight = models.DecimalField(max_digits=12, decimal_places=3, blank=True, null=True)
    gross_weight = models.DecimalField(max_digits=12, decimal_places=3, blank=True, null=True)
    weight_unit = models.CharField(max_length=12, default="KGM")
    dimensions = models.CharField(max_length=120, blank=True)
    hs_code = models.CharField(max_length=24, blank=True)
    unit_price = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    amount = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)

    class Meta:
        ordering = ("order", "id")

    def __str__(self):
        return self.description[:80]

    def clean(self):
        super().clean()
        if self.document and self.document.document_type == CommercialDocument.DocumentType.PACKING_LIST and (self.unit_price is not None or self.amount is not None):
            raise ValidationError({"unit_price": "Packing lists do not contain prices."})


class ScenarioAttempt(models.Model):
    class Status(models.TextChoices):
        IN_PROGRESS = "in_progress", "In progress"
        COMPLETED = "completed", "Completed"
        ABANDONED = "abandoned", "Abandoned"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    enrolment = models.ForeignKey(Enrolment, on_delete=models.PROTECT, related_name="scenario_attempts")
    scenario_version = models.ForeignKey(ScenarioVersion, on_delete=models.PROTECT, related_name="attempts")
    attempt_number = models.PositiveIntegerField()
    assistance_mode = models.CharField(max_length=16, choices=ScenarioVersion.AssistanceMode.choices)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.IN_PROGRESS)
    current_state = models.ForeignKey(ScenarioState, on_delete=models.PROTECT, related_name="attempts")
    state_data = models.JSONField(default=dict, blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    last_saved_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        ordering = ("-started_at",)
        constraints = [models.UniqueConstraint(fields=("enrolment", "scenario_version", "attempt_number"), name="unique_scenario_attempt_number")]


class ScenarioAction(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    attempt = models.ForeignKey(ScenarioAttempt, on_delete=models.CASCADE, related_name="actions")
    sequence = models.PositiveIntegerField()
    action_definition = models.ForeignKey(ScenarioActionDefinition, on_delete=models.PROTECT, related_name="recorded_actions")
    action_code = models.CharField(max_length=80)
    state_before = models.CharField(max_length=80)
    state_after = models.CharField(max_length=80)
    input_data = models.JSONField(default=dict, blank=True)
    outcome_code = models.CharField(max_length=40, default="success")
    feedback_shown = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("sequence",)
        constraints = [models.UniqueConstraint(fields=("attempt", "sequence"), name="unique_scenario_action_sequence")]


class OrdinaryUcrDeclarationManager(models.Manager):
    """Every UCR that is a real learner or instructor record — and no
    demonstration records.

    This is the model's default manager, so an unqualified
    ``UcrDeclaration.objects`` query is safe by construction: simulator search,
    detail, reference lookups, the admin changelist and every ``hybrid``
    enumeration all take the ordinary path without having to remember a filter.

    The manager is *not* the whole boundary. Four paths never consult it:
    the ``post_save`` creation-evidence receiver (which gets the instance, not a
    queryset), any queryset of another model that joins to a UCR (attachments,
    search ``select_related``), forward-FK and reverse one-to-one traversal
    through the base manager, and writes that construct an instance directly.
    Those need an explicit scope predicate, and ``scenarios.demonstration_ucr``
    plus the regression tests in ``tests/test_demonstration_isolation.py`` own
    them.
    """

    def get_queryset(self):
        return super().get_queryset().filter(
            demonstration_session__isnull=True, practice_attempt__isnull=True,
        )


class UcrDeclaration(models.Model):
    """Learner-authored UCR practice record; Save stores a draft (TEMPUCR…), Submit issues the final number."""

    TEMP_PREFIX = "TEMPUCR"
    UCR_PREFIX = "KGHTESTUCR"
    PRACTICE_PREFIX = "PRCTUCR"

    class ReferenceState(models.TextChoices):
        """Stage R4-A instructor reference lifecycle. Empty is every record the
        existing rules govern: ordinary learner records and temporary
        demonstration records alike."""

        TEMPORARY = "", "Temporary"
        WORKING = "working", "Working instructor reference"
        APPROVED = "approved", "Approved instructor reference"
        RETIRED = "retired", "Retired instructor reference"

    #: Approved and retired references are frozen: no supported application
    #: write path may change anything about them. Working references stay
    #: editable; retirement freezes a row that is kept for its provenance.
    IMMUTABLE_REFERENCE_STATES = (ReferenceState.APPROVED, ReferenceState.RETIRED)

    #: Demonstration drafts never take a ``TEMPUCR`` number: the ordinary
    #: allocator scans only ordinary rows, so a shared stem would let a
    #: demonstration draft and a learner draft claim the same reference.
    DEMO_TEMP_PREFIX = "DEMOUCR"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        SUBMITTED = "submitted", "Submitted"

    #: Ordinary records only. Historical models inside a data migration get a
    #: plain unfiltered ``objects`` instead (``use_in_migrations`` is False), so
    #: a migration touching UCRs must filter ``demonstration_session`` itself.
    @property
    def is_demonstration(self):
        return self.demonstration_session_id is not None

    objects = OrdinaryUcrDeclarationManager()
    #: Unfiltered. The demonstration service, discard and the demonstration
    #: allocator; never a business query, and never reachable from a request
    #: that has not resolved an exact active session.
    all_objects = models.Manager()

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="ucr_declarations")
    source_ucr = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="derived_ucrs")
    demonstration_session = models.ForeignKey(
        "hybrid.DemonstrationSession",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="ucr_declarations",
        editable=False,
        help_text="Server-set scope for a demonstration record. Null means an ordinary learner or instructor record. The field is excluded from every form and from the admin change page, so only the demonstration service can set or clear it.",
    )
    practice_attempt = models.ForeignKey(
        "hybrid.LessonAttempt",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        editable=False,
        help_text="Server-set scope for a practice-run record: scratch created inside a lesson's Practise Again attempt, verified against that attempt and discarded when the run completes. Null means an ordinary learner or instructor record. Like the demonstration scope, only the practice service can set it, and the ordinary manager never returns these rows.",
    )
    derivation = models.CharField(max_length=8, blank=True, choices=(("clone", "Clone"), ("amend", "Amendment")))
    temp_no = models.CharField(max_length=20, unique=True, blank=True, editable=False)
    ucr_no = models.CharField(max_length=20, blank=True, editable=False)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT)
    regime = models.CharField(max_length=2)
    show_provider = models.BooleanField(default=True)

    declarant_code = models.CharField(max_length=8, blank=True)
    provider_code = models.CharField(max_length=64, blank=True)
    provider_name = models.CharField(max_length=180, blank=True)
    provider_country = models.CharField(max_length=2, blank=True)
    provider_address = models.TextField(blank=True)
    provider_contact = models.CharField(max_length=180, blank=True)
    provider_phone = models.CharField(max_length=40, blank=True)
    provider_email = models.EmailField(blank=True)
    provider_email_2 = models.EmailField(blank=True)

    exporter_identity = models.CharField(max_length=64, blank=True)
    exporter_name = models.CharField(max_length=180, blank=True)
    exporter_country = models.CharField(max_length=2, blank=True)
    exporter_address = models.TextField(blank=True)
    exporter_phone = models.CharField(max_length=40, blank=True)
    exporter_fax = models.CharField(max_length=40, blank=True)
    exporter_contact = models.CharField(max_length=180, blank=True)
    exporter_contact_no = models.CharField(max_length=40, blank=True)
    exporter_designation = models.CharField(max_length=100, blank=True)

    importer_identity = models.CharField(max_length=180, blank=True)
    importer_name = models.CharField(max_length=180, blank=True)
    importer_country = models.CharField(max_length=2, blank=True)
    importer_address = models.TextField(blank=True)
    importer_phone = models.CharField(max_length=40, blank=True)
    importer_fax = models.CharField(max_length=40, blank=True)
    importer_contact = models.CharField(max_length=180, blank=True)
    importer_contact_no = models.CharField(max_length=40, blank=True)
    importer_designation = models.CharField(max_length=100, blank=True)

    goods_description = models.TextField(blank=True)
    origin_country = models.CharField(max_length=2, blank=True)
    destination_country = models.CharField(max_length=2, blank=True)
    transport_mode = models.CharField(max_length=40, blank=True)
    user_reference = models.CharField(max_length=100, blank=True)
    ucr_email = models.TextField(blank=True)
    documents = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    submitted_at = models.DateTimeField(blank=True, null=True)

    #: Stage R4-A instructor reference lifecycle. Empty means an ordinary or
    #: temporary demonstration record governed by the existing rules; working/
    #: approved/retired are instructor references retained beyond recording
    #: cleanup. Managed by the (future) promotion service, never by forms —
    #: hence ``editable=False``. No index yet: no query filters on it until the
    #: R4-B library exists.
    reference_state = models.CharField(
        max_length=12,
        choices=ReferenceState.choices,
        default=ReferenceState.TEMPORARY,
        editable=False,
    )
    #: Provenance: the demonstration session that produced this record before
    #: it became a reference. ``SET_NULL`` so the session's own expiry can never
    #: delete or degrade a retained reference.
    reference_source_session = models.ForeignKey(
        "hybrid.DemonstrationSession",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reference_records",
        editable=False,
    )

    def save(self, *args, **kwargs):
        # Stage R4-A immutability chokepoint: an approved or retired instructor
        # reference cannot be modified through any supported path, because every
        # ORM write except queryset updates flows through save(). The prior
        # state is read from the database, never trusted from the instance.
        if self.pk is not None:
            prior_state = (
                UcrDeclaration.all_objects.filter(pk=self.pk)
                .values_list("reference_state", flat=True)
                .first()
            )
            if prior_state in self.IMMUTABLE_REFERENCE_STATES:
                raise ValidationError(
                    "This UCR is an approved or retired instructor reference and cannot be modified.",
                    code="reference_immutable",
                )
        super().save(*args, **kwargs)

    class Meta:
        ordering = ("-updated_at",)
        # The unfiltered manager is the base manager, so forward-FK traversal,
        # related-instance existence checks and the delete cascade all resolve a
        # demonstration UCR when asked for it directly. The ordinary manager
        # stays the default so business queries keep failing closed.
        base_manager_name = "all_objects"
        constraints = [models.UniqueConstraint(fields=("ucr_no",), condition=Q(ucr_no__gt=""), name="unique_ucr_number_when_issued")]

    def __str__(self):
        return self.ucr_no or self.temp_no or f"UCR draft ({self.regime})"


class UcrDocumentAttachment(models.Model):
    ucr = models.ForeignKey(UcrDeclaration, on_delete=models.CASCADE, related_name="attachments")
    row_index = models.PositiveSmallIntegerField()
    file = models.FileField(upload_to="ucr_attachments/%Y/%m/")
    original_name = models.CharField(max_length=255)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("row_index", "pk")


def purge_expired_ucr_drafts(max_age_days=7):
    """Delete ordinary TEMPUCR drafts that were never submitted within the retention window.

    The ordinary manager makes this demonstration-safe by construction: a
    demonstration draft is never purged here. Demonstration retention is a
    separate, idempotent command — ``hybrid`` owns it because a session's
    records and events expire together. Stage R4-A: instructor reference
    records (working, approved or retired) are retained beyond ordinary draft
    expiry and are excluded here explicitly.
    """
    from datetime import timedelta

    from django.utils import timezone

    cutoff = timezone.now() - timedelta(days=max_age_days)
    deleted, _ = (
        UcrDeclaration.objects.filter(
            status=UcrDeclaration.Status.DRAFT,
            updated_at__lt=cutoff,
            # Stage R4-A: only temporary records age out — working, approved and
            # retired instructor references are retained beyond ordinary expiry.
            reference_state=UcrDeclaration.ReferenceState.TEMPORARY,
        )
        .delete()
    )
    return deleted


def allocate_ucr_number(prefix):
    """prefix + two-digit year + a 7-digit sequence, e.g. KGHTESTUCR260000001 then ...000002.

    The scan deliberately uses the unfiltered manager. ``temp_no`` is unique
    across the whole table, and a scoped manager cannot see every holder of the
    stem it is about to hand out — the ordinary ``TEMPUCR``/``KGHTESTUCR``
    sequences and the demonstration ``DEMOUCR`` sequence all draw their next
    number from the same table-wide truth.
    """
    from django.db import transaction
    from django.utils import timezone

    year = timezone.localtime().strftime("%y")
    stem = f"{prefix}{year}"
    for _ in range(3):
        with transaction.atomic():
            issued = []
            for temp_no, ucr_no in UcrDeclaration.all_objects.filter(
                Q(temp_no__startswith=stem) | Q(ucr_no__startswith=stem)
            ).values_list("temp_no", "ucr_no"):
                issued.extend(number for number in (temp_no, ucr_no) if number.startswith(stem))
            sequences = [int(number[len(stem):]) for number in issued if number[len(stem):].isdigit()]
            candidate = f"{stem}{(max(sequences) + 1) if sequences else 1:07d}"
            if not UcrDeclaration.all_objects.filter(Q(temp_no=candidate) | Q(ucr_no=candidate)).exists():
                return candidate
    raise ValidationError("Could not allocate the next reference number. Please try again.")



class GhanaHSCode(models.Model):
    """Customs-approved Ghana HS tariff code imported from the supplied reference list."""

    code = models.CharField(max_length=10, unique=True, db_index=True)
    description = models.TextField()
    heading_code = models.CharField(max_length=4, blank=True, db_index=True)
    quantity_unit = models.CharField(max_length=120, blank=True)
    import_duty = models.CharField(max_length=24, blank=True)
    import_vat = models.CharField(max_length=24, blank=True)
    import_excise = models.CharField(max_length=24, blank=True)
    export_duty = models.CharField(max_length=24, blank=True)
    nhil_rate = models.CharField(max_length=24, blank=True)
    source_page = models.PositiveSmallIntegerField(blank=True, null=True)

    class Meta:
        ordering = ("code",)
        verbose_name = "Ghana HS code"
        verbose_name_plural = "Ghana HS codes"

    def __str__(self):
        return f"{self.code} - {self.description}"


class CustomsRegime(models.Model):
    """Admin-managed customs regime used by BOE declaration lookups."""

    code = models.CharField(max_length=2, unique=True)
    name = models.CharField(max_length=240)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("code",)

    def clean(self):
        self.code = self.code.strip().upper()
        self.name = self.name.strip()

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.code}, {self.name}"


class CustomsProcedureCode(models.Model):
    """CPC linked to the customs regime under which it can be selected."""

    regime = models.ForeignKey(CustomsRegime, on_delete=models.CASCADE, related_name="procedure_codes")
    code = models.CharField(max_length=12, unique=True)
    description = models.TextField()
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("code",)

    def clean(self):
        self.code = self.code.strip().upper()
        self.description = self.description.strip()
        if self.regime_id and not self.code.startswith(self.regime.code):
            raise ValidationError({"code": "The CPC must start with its linked regime code."})

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.code} - {self.description}"


class CustomsAreaCode(models.Model):
    """A company code from ICUMS's Customs Area or Location of Goods list (the
    BOE BL/AWB tab's "Company" search), read from Bernard's 2026-12-11 PDFs."""

    class Kind(models.TextChoices):
        AREA = "area", "Customs area"
        LOCATION = "location", "Location of goods"

    kind = models.CharField(max_length=10, choices=Kind.choices, db_index=True)
    code = models.CharField(max_length=20, db_index=True)
    name = models.CharField(max_length=200, db_index=True)
    address = models.CharField(max_length=300, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("kind", "id")
        constraints = [models.UniqueConstraint(fields=("kind", "code"), name="unique_customs_area_code_per_kind")]
        verbose_name = "Customs area / goods location code"
        verbose_name_plural = "Customs area / goods location codes"

    def __str__(self):
        return f"{self.code} {self.name}"


class PortCode(models.Model):
    """Admin-maintained port/city code used by the transport lookup."""

    code = models.CharField(max_length=12, unique=True, db_index=True)
    name = models.CharField(max_length=180, db_index=True)
    country_code = models.CharField(max_length=2, blank=True, db_index=True)
    country_name = models.CharField(max_length=100, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("code",)
        verbose_name = "Port code"
        verbose_name_plural = "Port codes"

    def clean(self):
        self.code = self.code.strip().upper()
        self.name = self.name.strip()
        self.country_code = self.country_code.strip().upper()
        self.country_name = self.country_name.strip()
        if self.country_code and self.country_code not in COUNTRY_CODE_SET:
            raise ValidationError({"country_code": "Enter a valid two-letter country code."})

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.code} - {self.name}"


# Customs zones used by the BOE declaration (ECOWAS/AfCFTA/EPA etc.).
CUSTOMS_ZONES = [
    ("ECO", "ECOWAS Imports"),
    ("GEN", "General Imports"),
    ("XPT", "Exports"),
    ("AFR", "AFRICAN UNION IMP. LEVY"),
    ("TVI", "Temporary Vehicle Imports"),
    ("ACT", "Africa Continental Free Trade (AfCFTA)"),
    ("EPA", "GH-EU Economic Partnership Agreement (EPA)"),
    ("UPA", "GH-UK Trade Partnership Agreement"),
]


class CustomsOfficeCode(models.Model):
    """Admin-maintained customs office (CEPS station) used by the customs-office lookup."""

    code = models.CharField(max_length=12, unique=True, db_index=True)
    name = models.CharField(max_length=180, db_index=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("code",)
        verbose_name = "Customs office"
        verbose_name_plural = "Customs offices"

    def clean(self):
        self.code = self.code.strip().upper()
        self.name = self.name.strip()

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.code} - {self.name}"

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.code} - {self.name}"


class MdaAgency(models.Model):
    """Regulatory agency available from the Confirmation application launcher."""

    code = models.CharField(max_length=12, unique=True)
    name = models.CharField(max_length=180)
    is_active = models.BooleanField(default=True)
    document_codes = models.CharField(
        max_length=120, blank=True,
        help_text="eDocument type codes this MDA issues, comma-separated (e.g. 027). "
                  "On the BOE Documents tab their references are picked from the UCR, not typed.")

    class Meta:
        ordering = ("code",)
        verbose_name = "MDA"
        verbose_name_plural = "MDAs"

    def clean(self):
        self.code = self.code.strip().upper()
        self.name = self.name.strip()

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.code}, {self.name}"


class MdaApplication(models.Model):
    """An application offered by one MDA; its processes are configured separately."""

    mda = models.ForeignKey(MdaAgency, on_delete=models.CASCADE, related_name="applications")
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=180)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("mda__code", "code")
        constraints = [models.UniqueConstraint(fields=("mda", "code"), name="unique_application_code_per_mda")]

    def clean(self):
        self.code = self.code.strip().upper()
        self.name = self.name.strip()

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.mda.code} · {self.code}, {self.name}"


class MdaProcess(models.Model):
    """One of the processes available for an MDA application."""

    application = models.ForeignKey(MdaApplication, on_delete=models.CASCADE, related_name="processes")
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=180)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("application__mda__code", "application__code", "code")
        constraints = [models.UniqueConstraint(fields=("application", "code"), name="unique_process_code_per_mda_application")]

    def clean(self):
        self.code = self.code.strip().upper()
        self.name = self.name.strip()

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.application} · {self.code}, {self.name}"


class OrdinaryConsignmentApplicationManager(models.Manager):
    """Every consignment application that is a real learner or instructor record — and no demonstration records."""

    def get_queryset(self):
        return super().get_queryset().filter(demonstration_session__isnull=True)


class ConsignmentApplication(models.Model):
    """Consignment Document application built on top of an issued UCR; five tabs, one sequence number."""

    APPLICATION_PREFIX = "CD"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        SUBMITTED = "submitted", "Submitted"

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="consignment_applications")
    ucr = models.ForeignKey(UcrDeclaration, on_delete=models.PROTECT, related_name="applications")
    demonstration_session = models.ForeignKey(
        "hybrid.DemonstrationSession",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="consignment_applications",
        editable=False,
        help_text="Server-set scope for a demonstration record. Null means an ordinary learner or instructor record. Only the demonstration service can set or clear it, and the ordinary manager never returns these rows.",
    )
    application_no = models.CharField(max_length=24, blank=True, editable=False)
    version = models.PositiveSmallIntegerField(default=1)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT)
    reference_info = models.TextField(blank=True)

    exporter_name = models.CharField(max_length=180, blank=True)
    exporter_physical_country = models.CharField(max_length=2, blank=True)
    exporter_physical_address = models.TextField(blank=True)
    exporter_postal_country = models.CharField(max_length=2, blank=True)
    exporter_tel = models.CharField(max_length=40, blank=True)
    exporter_fax = models.CharField(max_length=40, blank=True)
    exporter_email = models.EmailField(blank=True)
    exporter_postal_address = models.TextField(blank=True)
    exporter_mda_ref = models.CharField(max_length=60, blank=True)
    exporter_sector = models.CharField(max_length=80, blank=True)
    exporter_warehouse = models.CharField(max_length=180, blank=True)

    consignor_same = models.BooleanField(default=False)
    consignor_name = models.CharField(max_length=180, blank=True)
    consignor_physical_country = models.CharField(max_length=2, blank=True)
    consignor_physical_address = models.TextField(blank=True)
    consignor_postal_country = models.CharField(max_length=2, blank=True)
    consignor_tel = models.CharField(max_length=40, blank=True)
    consignor_fax = models.CharField(max_length=40, blank=True)
    consignor_email = models.EmailField(blank=True)
    consignor_postal_address = models.TextField(blank=True)
    consignor_mda_ref = models.CharField(max_length=60, blank=True)
    consignor_sector = models.CharField(max_length=80, blank=True)
    consignor_warehouse = models.CharField(max_length=180, blank=True)

    importer_code = models.CharField(max_length=180, blank=True)
    importer_physical_country = models.CharField(max_length=2, blank=True)
    importer_physical_address = models.TextField(blank=True)
    importer_postal_country = models.CharField(max_length=2, blank=True)
    importer_tel = models.CharField(max_length=40, blank=True)
    importer_fax = models.CharField(max_length=40, blank=True)
    importer_email = models.EmailField(blank=True)
    importer_postal_address = models.TextField(blank=True)
    importer_mda_ref = models.CharField(max_length=60, blank=True)
    importer_sector = models.CharField(max_length=80, blank=True)
    importer_warehouse = models.CharField(max_length=180, blank=True)

    consignee_same = models.BooleanField(default=False)
    consignee_code = models.CharField(max_length=180, blank=True)
    consignee_physical_country = models.CharField(max_length=2, blank=True)
    consignee_physical_address = models.TextField(blank=True)
    consignee_postal_country = models.CharField(max_length=2, blank=True)
    consignee_tel = models.CharField(max_length=40, blank=True)
    consignee_fax = models.CharField(max_length=40, blank=True)
    consignee_email = models.EmailField(blank=True)
    consignee_postal_address = models.TextField(blank=True)
    consignee_mda_ref = models.CharField(max_length=60, blank=True)
    consignee_sector = models.CharField(max_length=80, blank=True)
    consignee_warehouse = models.CharField(max_length=180, blank=True)

    means_of_transport = models.CharField(max_length=40, blank=True)
    vessel_name = models.CharField(max_length=180, blank=True)
    voyage_no = models.CharField(max_length=80, blank=True)
    shipment_date = models.DateField(blank=True, null=True)
    carrier = models.CharField(max_length=180, blank=True)
    manifest_no = models.CharField(max_length=80, blank=True)
    bl_awb_no = models.CharField(max_length=80, blank=True)
    marks_numbers = models.TextField(blank=True)
    port_arrival = models.CharField(max_length=80, blank=True)
    port_departure = models.CharField(max_length=80, blank=True)
    customs_office = models.CharField(max_length=80, blank=True)
    freight_station = models.CharField(max_length=120, blank=True)
    inland_transport_co = models.CharField(max_length=180, blank=True)
    inland_transport_ref = models.CharField(max_length=80, blank=True)
    cargo_type = models.CharField(max_length=60, blank=True)
    containers_up_to_20 = models.PositiveSmallIntegerField(default=0)
    containers_30_plus = models.PositiveSmallIntegerField(default=0)

    delivery_term = models.CharField(max_length=60, blank=True)
    currency = models.CharField(max_length=8, blank=True)
    exchange_rate = models.DecimalField(max_digits=14, decimal_places=4, blank=True, null=True)
    fob_fcy = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    fob_ncy = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    freight_fcy = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    freight_ncy = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    insurance_fcy = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    insurance_ncy = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    other_costs_fcy = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    other_costs_ncy = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    customs_value_fcy = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    customs_value_ncy = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)

    items = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    submitted_at = models.DateTimeField(blank=True, null=True)

    objects = OrdinaryConsignmentApplicationManager()
    all_objects = models.Manager()

    class Meta:
        ordering = ("-updated_at",)
        constraints = [models.UniqueConstraint(fields=("application_no",), condition=Q(application_no__gt=""), name="unique_application_number_when_issued")]

    def __str__(self):
        return self.application_no or f"Application draft for {self.ucr}"


class MdaStatus(models.TextChoices):
    """MDA application statuses; shared with the clearance side.

    Every MDA passes through SU (Submitted). MOTI and GSA approve automatically
    from SU to AP. AD/AE (DTRD), AG (GCUS), and SC (2nd MDA Checking Officer,
    GCoO) belong to MDAs with multi-officer approval chains.
    """

    DRAFT = "DR", "DR, Draft"
    SUBMIT_PENDING_FEE = "PP", "PP, Submit - Pending Fee"
    SUBMITTED = "SU", "SU, Submitted"
    ON_HOLD = "OH", "OH, On-Hold"
    QUERY = "QY", "QY, Query"
    REJECTED = "RJ", "RJ, Rejected"
    APPROVAL_PENDING_FEE = "PD", "PD, Approval - Pending Fee"
    APPROVED_CHECKING_OFFICER = "AC", "AC, Approved Checking Officer"
    APPROVED_VALIDATION_OFFICER = "AV", "AV, Approved Validation Officer"
    APPROVED_MDA = "AM", "AM, Approved MDA"
    APPROVED_DTRD_CHECKING_OFFICER = "AD", "AD, Approved DTRD Checking Officer"
    APPROVED_DTRD_VALIDATION_OFFICER = "AE", "AE, Approved DTRD Validation Officer"
    APPROVED_GCUS_CHECKING_OFFICER = "AG", "AG, Approved GCUS Checking Officer"
    APPROVED = "AP", "AP, Approved"
    RE_SUBMIT = "RS", "RS, Re-Submit"
    APPEAL = "MA", "MA, Appeal"
    APPROVED_APPEAL = "MP", "MP, Approved Appeal"
    REJECTED_APPEAL = "MR", "MR, Rejected Appeal"
    APPROVED_SECOND_MDA_CHECKING_OFFICER = "SC", "SC, Approved 2nd MDA Checking Officer(GCoO)"


class MdaConsignmentRequest(models.Model):
    """MDA application launched from a Consignment Document confirmation tab."""

    class ConsignmentType(models.TextChoices):
        SUB = "SB", "Sub Consignment"
        SINGLE = "SG", "Single Consignment"
        NON_BL = "NB", "Non B/L"

    consignment_application = models.ForeignKey(
        ConsignmentApplication, on_delete=models.CASCADE, related_name="mda_requests"
    )
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="mda_consignment_requests")
    demonstration_session = models.ForeignKey(
        "hybrid.DemonstrationSession",
        null=True, blank=True, on_delete=models.CASCADE,
        related_name="mda_requests", editable=False,
        help_text="Server-set scope for a demonstration record. Null means an ordinary record.",
    )
    mda = models.ForeignKey(MdaAgency, on_delete=models.PROTECT, related_name="consignment_requests")
    application = models.ForeignKey(MdaApplication, on_delete=models.PROTECT, related_name="consignment_requests")
    process = models.ForeignKey(MdaProcess, on_delete=models.PROTECT, related_name="consignment_requests")
    consignment_type = models.CharField(max_length=2, choices=ConsignmentType.choices)
    master_no = models.CharField(max_length=30, blank=True)
    # The customs collection the request is for; asked only for CUST, GRA Customs Division (scenarios.views.MDA_LOCATIONS).
    location = models.CharField(max_length=8, blank=True)
    application_no = models.CharField(max_length=25, unique=True, editable=False)
    sequence_month = models.CharField(max_length=6, blank=True, null=True, editable=False)
    monthly_sequence = models.PositiveIntegerField(blank=True, null=True, editable=False)
    form_data = models.JSONField(default=dict, blank=True)
    approval_terms = models.BooleanField(default=False)
    approval_purpose = models.TextField(blank=True)
    approval_remarks = models.TextField(blank=True)
    additional_parties = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=2, choices=MdaStatus.choices, default=MdaStatus.DRAFT)
    submitted_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = models.Manager()
    all_objects = models.Manager()

    class Meta:
        ordering = ("created_at", "pk")
        constraints = [
            models.UniqueConstraint(fields=("sequence_month", "monthly_sequence"), name="unique_mda_monthly_sequence")
        ]

    def clean(self):
        if self.application_id and self.mda_id and self.application.mda_id != self.mda_id:
            raise ValidationError({"application": "The selected application does not belong to this MDA."})
        if self.process_id and self.application_id and self.process.application_id != self.application_id:
            raise ValidationError({"process": "The selected process does not belong to this application."})
        if self.consignment_type == self.ConsignmentType.SUB and not self.master_no.strip():
            raise ValidationError({"master_no": "Master No. is required for a Sub Consignment."})
        if self.consignment_type != self.ConsignmentType.SUB:
            self.master_no = ""

    def __str__(self):
        return self.application_no


def allocate_application_number():
    """CD + creation date (YYYYMMDD) + a 6-digit sequence, e.g. CD20260919000001."""
    from django.utils import timezone

    stamp = timezone.localtime().strftime("%Y%m%d")
    stem = f"{ConsignmentApplication.APPLICATION_PREFIX}{stamp}"
    existing = ConsignmentApplication._base_manager.filter(application_no__startswith=stem).values_list("application_no", flat=True)
    sequences = [int(number[len(stem):]) for number in existing if number[len(stem):].isdigit()]
    return f"{stem}{(max(sequences) + 1) if sequences else 1:06d}"

class AssistanceEvent(models.Model):
    class Kind(models.TextChoices):
        HINT = "hint", "Hint"
        GUIDANCE = "guidance", "Guidance"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    attempt = models.ForeignKey(ScenarioAttempt, on_delete=models.CASCADE, related_name="assistance_events")
    kind = models.CharField(max_length=16, choices=Kind.choices)
    context_code = models.CharField(max_length=100)
    content_shown = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at",)


class BoeSequence(models.Model):
    key = models.CharField(max_length=20, primary_key=True, default="boe", editable=False)
    current_value = models.PositiveIntegerField(default=0)


class JobSequence(models.Model):
    key = models.CharField(max_length=20, primary_key=True, default="job", editable=False)
    current_value = models.PositiveIntegerField(default=0)


def allocate_job_number(declarant_code=""):
    """yymmdd + 4-digit sequence + G + the service provider's declarant code, e.g. 2612110007GCH000006.

    The ending stays the same for every declaration of one service provider
    (declarant code CH000006 gives ...GCH000006); only the numbers before it
    change (Bernard, 2026-12-19). Without a declarant code the ending carries the
    sequence, as before.
    """
    from django.db import transaction
    from django.utils import timezone

    date_part = timezone.localtime().strftime("%y%m%d")
    code = str(declarant_code or "").strip().upper()
    with transaction.atomic():
        sequence, _ = JobSequence.objects.select_for_update().get_or_create(key="job")
        sequence.current_value += 1
        sequence.save(update_fields=("current_value",))
        if re.fullmatch(r"[A-Z]{2}\d{6}", code):
            return f"{date_part}{sequence.current_value % 10000:04d}G{code}"
        return f"{date_part}{sequence.current_value % 10000:04d}GCH{sequence.current_value:06d}"


BOE_NUMBER_LENGTH = 10  # one short of the real system's 11, so the two are never confused


def allocate_boe_number(regime="40"):
    """Regime + month + year + running number, 10 digits, e.g. 4122600001.

    A regime ending in 0 is written with its first digit (40 -> 4, 70 -> 7);
    any other keeps both (47 -> 47) and has one digit less to run. Regimes
    sharing a first digit share one count, so a 47 carries on from the last 40.
    """
    from django.db import transaction
    from django.utils import timezone

    regime = str(regime or "").strip() or "40"
    prefix = regime[:1] if regime.endswith("0") else regime[:2]
    stem = f"{prefix}{timezone.localtime():%m%y}"
    width = BOE_NUMBER_LENGTH - len(stem)
    with transaction.atomic():
        sequence, _ = BoeSequence.objects.select_for_update().get_or_create(key=f"boe-{regime[:1]}")
        sequence.current_value += 1
        sequence.save(update_fields=("current_value",))
        return f"{stem}{sequence.current_value % 10 ** width:0{width}d}"


class BoeDeclaration(models.Model):
    """A BOE declaration created from a reuse document (e.g. an IDF) in Clearance."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        SUBMITTED = "submitted", "Submitted"
        ASSESSED = "assessed", "Assessed"
        ACCEPTED = "accepted", "Accepted"
        # An approved cancellation request (2026-12-18): no longer tracked.
        CANCELLED = "cancelled", "Cancelled"

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="boe_declarations")
    demonstration_session = models.ForeignKey(
        "hybrid.DemonstrationSession",
        null=True, blank=True, on_delete=models.CASCADE,
        related_name="boe_declarations", editable=False,
        help_text="Server-set scope for a demonstration record. Null means an ordinary record.",
    )

    @property
    def status_code_display(self):
        codes = {self.Status.DRAFT: "DR - Draft", self.Status.SUBMITTED: "SU - Submitted",
                 self.Status.ASSESSED: "AS - Assessed", self.Status.ACCEPTED: "AC - Accepted",
                 self.Status.CANCELLED: "CA - Cancelled"}
        return codes.get(self.status, self.status)

    @property
    def current_state(self):
        """Where the BOE stands now: its latest customs stage once submitted."""
        if self.status == self.Status.SUBMITTED:
            latest = self.stage_events.order_by("-created_at", "-pk").first()
            if latest:
                # Customs accepting the BOE is not the declarant accepting the assessment.
                return latest.name or f"{latest.process} by Customs"
        return self.get_status_display()

    declaration_no = models.CharField(max_length=24, blank=True, editable=False)
    # Ver. (2026-12-19): 0 as submitted; each Simple Amendment submitted adds 1, approved or not.
    version = models.PositiveSmallIntegerField(default=0, editable=False)
    # Classification & Valuation (2026-12-19): the officers' HS code and values by item index
    # (scenarios/boe_officer.py). The assessment is worked out from these; form_data keeps what was declared.
    officer_values = models.JSONField(default=dict, blank=True, editable=False)
    job_no = models.CharField(max_length=24, unique=True, editable=False)
    idf = models.ForeignKey(MdaConsignmentRequest, on_delete=models.PROTECT, related_name="boe_declarations")
    ucr = models.OneToOneField(UcrDeclaration, on_delete=models.PROTECT, related_name="boe_declaration")
    regime = models.CharField(max_length=2, blank=True)
    cpc = models.CharField(max_length=12, blank=True)
    zone = models.CharField(max_length=3, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT)
    form_data = models.JSONField(default=dict, blank=True)
    assessment_rows = models.JSONField(null=True, blank=True)
    assessment_total = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    # The full tax figures as assessed, so later tariff changes leave an assessed BOE alone.
    assessment_figures = models.JSONField(null=True, blank=True, editable=False)
    submitted_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = models.Manager()
    all_objects = models.Manager()

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            # Drafts carry an empty BoE number; uniqueness applies once it is issued on submission.
            models.UniqueConstraint(fields=("declaration_no",), condition=models.Q(declaration_no__gt=""), name="unique_boe_number_when_issued"),
        ]

    def __str__(self) -> str:
        return self.declaration_no or f"BOE draft for {self.ucr}"


class CurrencyRate(models.Model):
    """GHS for one unit of a currency (scenarios.currency). GHS itself is always 1."""

    code = models.CharField(max_length=3, unique=True)
    rate = models.DecimalField(max_digits=14, decimal_places=4)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ("code",)

    def __str__(self) -> str:
        return f"{self.code} {self.rate}"


class CurrencySettings(models.Model):
    """How the exchange rates are set. One row."""

    SINGLETON = 1

    class Mode(models.TextChoices):
        MANUAL = "manual", "Manual"
        AUTOMATIC = "automatic", "Automatic"

    mode = models.CharField(max_length=10, choices=Mode.choices, default=Mode.MANUAL)
    changed_at = models.DateTimeField(null=True, blank=True)
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    attempted_at = models.DateTimeField(null=True, blank=True, help_text="Last time the automatic feed was asked.")
    fetched_at = models.DateTimeField(null=True, blank=True, help_text="Last time the automatic feed answered.")
    published_at = models.DateTimeField(null=True, blank=True, help_text="The feed's own date for those rates.")

    class Meta:
        verbose_name = verbose_name_plural = "currency settings"

    def __str__(self) -> str:
        return self.get_mode_display()

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=cls.SINGLETON)[0]

    @classmethod
    def locked(cls):
        """The row, held until the caller's transaction ends."""
        cls.load()
        return cls.objects.select_for_update().get(pk=cls.SINGLETON)


class OrdinaryOptInOutRequestManager(models.Manager):
    """Every Opt In/Out request that is a real learner or instructor record — and no demonstration records."""

    def get_queryset(self):
        return super().get_queryset().filter(demonstration_session__isnull=True)


class OptInOutRequest(models.Model):
    """A student's Opt In/Out request (scenarios.opt_in_out): submitted with a Product Group Fee bill,
    approved when the bill is paid."""

    class Status(models.TextChoices):
        SUBMIT = "SU", "Submit"
        APPROVAL = "AP", "Approval"

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="opt_in_out_requests")
    demonstration_session = models.ForeignKey(
        "hybrid.DemonstrationSession",
        null=True, blank=True, on_delete=models.CASCADE,
        related_name="opt_in_out_requests", editable=False,
        help_text="Server-set scope for a demonstration record. Null means an ordinary record; the ordinary manager never returns these rows.",
    )
    opt_no = models.CharField("Opt No.", max_length=24, unique=True)
    mda = models.CharField("MDA", max_length=8)
    branch_code = models.CharField(max_length=12)
    branch_name = models.CharField(max_length=120)
    importer_code = models.CharField(max_length=40)
    importer_name = models.CharField(max_length=200)
    type_code = models.CharField(max_length=8, default="IMP")
    importer_tel = models.CharField(max_length=40, blank=True)
    importer_fax = models.CharField(max_length=40, blank=True)
    importer_address = models.TextField()
    status = models.CharField(max_length=2, choices=Status.choices, default=Status.SUBMIT)
    submitted_at = models.DateTimeField()
    approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = OrdinaryOptInOutRequestManager()
    all_objects = models.Manager()

    class Meta:
        ordering = ("-submitted_at", "-pk")
        base_manager_name = "all_objects"

    def __str__(self) -> str:
        return self.opt_no

    @property
    def expiry_date(self):
        """An approved request's product groups run to 31 December of the year it was approved."""
        return timezone.localtime(self.approved_at).date().replace(month=12, day=31) if self.approved_at else None


class OptInOutItem(models.Model):
    """One product group of an Opt In/Out request, with its fee as it was when submitted."""

    request = models.ForeignKey(OptInOutRequest, on_delete=models.CASCADE, related_name="items")
    position = models.PositiveSmallIntegerField()
    code = models.CharField(max_length=12)
    name = models.CharField(max_length=200)
    fee = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        ordering = ("request", "position")

    def __str__(self) -> str:
        return self.name


class BoeBill(models.Model):
    """A bill issued on an accepted BOE (scenarios.boe_bills), e.g. TMA1-G-4122600001-01,
    or the Product Group Fee bill of an Opt In/Out request (scenarios.opt_in_out)."""

    class Kind(models.TextChoices):
        GENERAL = "G", "General"
        ASSOCIATION = "L", "CHA Levy"
        OPT_IN_OUT = "O", "Product Group Fee"

    # A bill belongs to a BOE or to an Opt In/Out request.
    declaration = models.ForeignKey(BoeDeclaration, on_delete=models.CASCADE, related_name="bills", null=True, blank=True)
    opt_request = models.ForeignKey(OptInOutRequest, on_delete=models.CASCADE, related_name="bills", null=True, blank=True)
    kind = models.CharField(max_length=1, choices=Kind.choices)
    version = models.PositiveSmallIntegerField()
    number = models.CharField(max_length=48)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    issued_at = models.DateTimeField()
    due_date = models.DateField()
    received_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        # Newest first; the levy sits above the General bill of the same moment.
        ordering = ("-issued_at", "-kind", "-version")
        constraints = [models.UniqueConstraint(fields=("declaration", "kind", "version"), name="unique_boe_bill_version")]

    def __str__(self) -> str:
        return self.number

    @property
    def owner(self):
        return (self.declaration or self.opt_request).owner

    @property
    def source_no(self):
        """The BOE No. or Opt No. the bill was issued on."""
        return self.declaration.declaration_no if self.declaration_id else self.opt_request.opt_no

    @property
    def status(self):
        if self.cancelled_at:
            return "Bill Cancellation"
        return "Receipt" if self.received_at else "Issued"


class BoePayment(models.Model):
    """A training payment of one student's bills, in full (scenarios.bill_payments)."""

    reference = models.CharField(max_length=24, unique=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="bill_payments")
    bills = models.ManyToManyField(BoeBill, related_name="payments")
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    paid_at = models.DateTimeField()
    paid_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ("-paid_at", "-pk")

    def __str__(self) -> str:
        return self.reference


class BoePaymentUndo(models.Model):
    """One bill of a payment made unpaid again; undoing a whole payment adds one for each of its bills."""

    payment = models.ForeignKey(BoePayment, on_delete=models.CASCADE, related_name="undos")
    bill = models.ForeignKey(BoeBill, on_delete=models.CASCADE, related_name="undos")
    undone_at = models.DateTimeField()
    undone_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    reason = models.CharField(max_length=300)

    class Meta:
        ordering = ("-undone_at", "-pk")
        constraints = [models.UniqueConstraint(fields=("payment", "bill"), name="unique_boe_payment_undo")]

    def __str__(self) -> str:
        return f"{self.bill} undone from {self.payment}"


class BoeObjection(models.Model):
    """The declarant's objection to an assessment, and customs' reply."""

    TEXT_LIMIT = 2000

    declaration = models.ForeignKey(BoeDeclaration, on_delete=models.CASCADE, related_name="objections")
    freight = models.BooleanField(default=False, help_text="Total freight is appealed.")
    insurance = models.BooleanField(default=False, help_text="Total insurance is appealed.")
    valuation_items = models.JSONField(default=list, blank=True, help_text="Numbers of the items whose valuation is appealed.")
    opinion = models.TextField()
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    reply = models.TextField(blank=True)
    replied_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    replied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at", "-pk")

    def __str__(self) -> str:
        return f"Objection to {self.declaration}"

    @property
    def appealed(self):
        """What is appealed, in words."""
        lines = [name for name, chosen in (("Freight", self.freight), ("Insurance", self.insurance)) if chosen]
        if self.valuation_items:
            lines.append(f"Valuation of item {', '.join(map(str, self.valuation_items))}")
        return lines


class BoeObjectionFile(models.Model):
    objection = models.ForeignKey(BoeObjection, on_delete=models.CASCADE, related_name="files")
    file = models.FileField(upload_to="boe_objections/%Y/%m/")
    original_name = models.CharField(max_length=255)

    class Meta:
        ordering = ("pk",)


class BoeStageEvent(models.Model):
    """One customs-response stage a submitted BOE has passed through."""

    declaration = models.ForeignKey(BoeDeclaration, on_delete=models.CASCADE, related_name="stage_events")
    process = models.CharField(max_length=40, blank=True)
    name = models.CharField("action", max_length=120, blank=True)
    # A cancellation request's reason can be a letter (2026-12-18).
    remarks = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="boe_stage_events")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at", "pk")

    def __str__(self) -> str:
        return f"{self.declaration.declaration_no}: {self.name or self.process}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        # The system assesses the declaration once the officers reach the Assessment stage.
        if self.name.strip().lower() == "assessment" and self.declaration.status == BoeDeclaration.Status.SUBMITTED:
            from assessment.service import compute_boe_assessment

            declaration = self.declaration
            from .boe_officer import assessed_form_data

            declaration.assessment_rows, declaration.assessment_total, declaration.assessment_figures = compute_boe_assessment(assessed_form_data(declaration))
            self.declaration.status = BoeDeclaration.Status.ASSESSED
            self.declaration.save(update_fields=("assessment_rows", "assessment_total", "assessment_figures", "status", "updated_at"))


class BoeCancellationRequest(models.Model):
    """A declarant's request to cancel an assessed BOE (2026-12-18).

    While it waits, the BOE leaves Search BOE for Search Cancellation Request;
    the instructor (standing in for Customs) approves or rejects it on the
    Customs desk. Approval cancels the BOE and its bills.
    """

    declaration = models.ForeignKey(BoeDeclaration, on_delete=models.CASCADE, related_name="cancellations")
    code = models.CharField("cancellation code", max_length=20)
    reason = models.TextField("reason for cancellation")
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    requested_at = models.DateTimeField(auto_now_add=True)
    approved = models.BooleanField(null=True, help_text="Empty while the request waits for Customs.")
    decision_remarks = models.TextField(blank=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-requested_at", "-pk")
        constraints = [models.UniqueConstraint(fields=("declaration",), condition=models.Q(approved__isnull=True),
                                               name="one_open_boe_cancellation")]

    def __str__(self) -> str:
        return f"{self.declaration.declaration_no}: cancellation {self.code}"


class BoeAmendment(models.Model):
    """A Simple Amendment of a submitted BOE (2026-12-19).

    The declarant answers Customs' Correction Query (or corrects the BOE while it
    is still with the classification officer) by changing the items' HS,
    description and weights and giving a Modification Request Remark. Submitting
    it adds 1 to the BOE's Ver.; the instructor, as Customs, approves it (the BOE
    takes the changes) or rejects it on the Customs desk. scenarios/boe_amendment.py.
    """

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        SUBMITTED = "submitted", "Simple Amendment Received"
        APPROVED = "approved", "Accepted"
        REJECTED = "rejected", "Rejected"

    declaration = models.ForeignKey(BoeDeclaration, on_delete=models.CASCADE, related_name="amendments")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT)
    version = models.PositiveSmallIntegerField(null=True, blank=True, help_text="The BOE's Ver. this amendment made; empty while a draft.")
    remark = models.TextField("modification request remark", blank=True)
    form_data = models.JSONField(default=dict, blank=True, help_text="The BOE's form as amended.")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    decision_remarks = models.TextField(blank=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at", "-pk")
        constraints = [models.UniqueConstraint(fields=("declaration",), condition=models.Q(status__in=("draft", "submitted")),
                                               name="one_open_boe_amendment")]

    def __str__(self) -> str:
        return f"{self.declaration.job_no}: simple amendment ({self.status})"

    @property
    def status_code_display(self) -> str:
        return {"draft": "DR, Draft", "submitted": "SR, Simple Amendment Received",
                "approved": "AP, Accepted", "rejected": "RJ, Rejected"}[self.status]


class CargoManifest(models.Model):
    """A vessel's training manifest, made by an instructor (instructor_portal/cargo.py)."""

    number = models.CharField(max_length=24, unique=True)
    carrier_code = models.CharField(max_length=3)
    vessel_name = models.CharField(max_length=120)
    voyage_no = models.CharField(max_length=40)
    vessel_nationality = models.CharField("nationality of vessel", max_length=80, blank=True)
    rotation_no = models.CharField(max_length=40, blank=True)
    port_of_loading = models.CharField(max_length=120)
    port_of_discharge = models.CharField(max_length=120)
    customs_office = models.CharField(max_length=120)
    estimated_arrival = models.DateField("estimated date of arrival")
    carrier = models.CharField(max_length=180)
    shipping_agent = models.CharField(max_length=180, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="cargo_manifests")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-pk")

    def __str__(self) -> str:
        return self.number


class CargoBl(models.Model):
    """A BL on a training manifest; students find it in Cargo Tracking (scenarios/cargo_tracking.py)."""

    class BlType(models.TextChoices):
        MASTER = "Master", "Master"
        HOUSE = "House", "House"
        CONSOLE = "Console", "Console"

    # A house (or console) BL follows its master BL, which the shipping line submits first;
    # its packages, weight and containers come out of the master's.
    master = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="houses",
                               limit_choices_to={"bl_type": "Master"})

    class CargoType(models.TextChoices):
        IMPORT = "IM", "[IM] IMPORT"
        EXPORT = "EX", "[EX] EXPORT"

    class PackingType(models.TextChoices):
        CONTAINER = "C", "[C] Container"
        VEHICLE_IN_CONTAINER = "M", "[M] Vehicle in Container"
        VEHICLE = "V", "[V] Vehicle"

    manifest = models.ForeignKey(CargoManifest, on_delete=models.CASCADE, related_name="bls")
    sequence = models.PositiveSmallIntegerField()
    number = models.CharField("BL number", max_length=40, unique=True)
    bl_type = models.CharField("BL type", max_length=8, choices=BlType.choices, default=BlType.MASTER)
    cargo_type = models.CharField(max_length=2, choices=CargoType.choices, default=CargoType.IMPORT)
    packages = models.PositiveIntegerField(default=1)
    package_unit = models.CharField(max_length=8, default="PK")
    # Blank only on BLs saved before packing types were fixed (2026-12-15).
    packing_type = models.CharField(max_length=80, blank=True, choices=PackingType.choices)
    # Containers: [{"number", "size", "seal"}] for C; [{"number", "seal", "vins": [...]}] for M.
    containers = models.JSONField(default=list, blank=True)
    # VIN/chassis numbers of a V (Vehicle) BL.
    vins = models.JSONField(default=list, blank=True)
    gross_weight = models.DecimalField(max_digits=12, decimal_places=2)
    net_weight = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    description = models.TextField("description of goods")
    terminal_code = models.CharField(max_length=20)
    terminal_name = models.CharField(max_length=120)
    delivery_code = models.CharField("place of delivery code", max_length=20)
    delivery_name = models.CharField("place of delivery name", max_length=120)
    forwarder = models.CharField(max_length=180, blank=True)
    # Blank only on BLs saved before they were asked for (2026-12-15).
    shipper_name = models.CharField(max_length=180, blank=True)
    shipper_address = models.TextField(blank=True)
    importer_name = models.CharField(max_length=180, blank=True)
    importer_address = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("manifest", "sequence")
        constraints = [models.UniqueConstraint(fields=("manifest", "sequence"), name="unique_cargo_bl_sequence")]

    def __str__(self) -> str:
        return self.number

    @property
    def cargo_reference(self):
        return f"{self.manifest.number}-{self.sequence:04d}-000"

    @property
    def has_master(self):
        return self.bl_type != self.BlType.MASTER

    @property
    def master_number(self):
        return self.master.number if self.master_id else ""

    @property
    def container_list(self):
        return self.containers if self.packing_type in (self.PackingType.CONTAINER, self.PackingType.VEHICLE_IN_CONTAINER) else []

    @property
    def vehicle_list(self):
        """Each vehicle's VIN and, in a container, the container's number."""
        if self.packing_type == self.PackingType.VEHICLE_IN_CONTAINER:
            return [{"vin": vin, "container": row["number"]} for row in self.containers for vin in row.get("vins", [])]
        if self.packing_type == self.PackingType.VEHICLE:
            return [{"vin": vin, "container": ""} for vin in self.vins]
        return []


class CargoManifestEvent(models.Model):
    """One manifest or discharge declaration stage of a vessel (scenarios.cargo_tracking.MANIFEST_STAGES)."""

    manifest = models.ForeignKey(CargoManifest, on_delete=models.CASCADE, related_name="events")
    stage = models.PositiveSmallIntegerField()
    at = models.DateTimeField()
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ("manifest", "stage")
        constraints = [models.UniqueConstraint(fields=("manifest", "stage"), name="unique_cargo_manifest_stage")]

    def __str__(self) -> str:
        return f"{self.manifest}: stage {self.stage}"


class CargoTrackingEvent(models.Model):
    """One stage a BL has reached (scenarios.cargo_tracking.STAGES)."""

    bl = models.ForeignKey(CargoBl, on_delete=models.CASCADE, related_name="events")
    stage = models.PositiveSmallIntegerField()
    at = models.DateTimeField()
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ("bl", "stage")
        constraints = [models.UniqueConstraint(fields=("bl", "stage"), name="unique_cargo_tracking_stage")]

    def __str__(self) -> str:
        return f"{self.bl}: stage {self.stage}"
