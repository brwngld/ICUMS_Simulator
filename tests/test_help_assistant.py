"""Help assistant (2026-12-16): settings, the chat endpoint, the assessment
rule, logging and the Advanced Admin pages. The AI service is replaced by a
fake connector, so no request leaves the machine."""
import json
import uuid

import pytest
from django.contrib.auth.models import AnonymousUser, Group
from django.template import Context, Template
from django.test import RequestFactory
from django.urls import reverse

from accounts.models import User
from assistant import knowledge, views
from assistant.models import AssistantMessage, AssistantSettings
from assistant.providers import ProviderError

KEY_VAR = "HELP_ASSISTANT_TEST_API_KEY"
SECRET = "sk-test-not-a-real-key-123"


class FakeConnector:
    """Stands in for an AI service and records what it was sent."""

    calls = []
    pieces = ["A UCR ties ", "every document together."]
    fail = None

    def __init__(self):
        self.usage = (11, 7)

    def stream(self, cfg, system, messages):
        FakeConnector.calls.append({"system": system, "messages": messages})
        if FakeConnector.fail:
            raise ProviderError(FakeConnector.fail)
        yield from FakeConnector.pieces

    def list_models(self, cfg):
        return ["model-a", "model-b"]


@pytest.fixture(autouse=True)
def fake_service(monkeypatch):
    FakeConnector.calls = []
    FakeConnector.fail = None
    monkeypatch.setattr(views, "connector_for", lambda cfg: FakeConnector())
    monkeypatch.setattr("assistant.admin.connector_for", lambda cfg: FakeConnector())
    monkeypatch.setenv(KEY_VAR, SECRET)


@pytest.fixture
def ready(db):
    cfg = AssistantSettings.load()
    cfg.enabled = True
    cfg.api_style = AssistantSettings.ApiStyle.OPENAI
    cfg.base_url = "https://gateway.example.test/v1"
    cfg.api_key_env = KEY_VAR
    cfg.model = "model-a"
    cfg.save()
    return cfg


def _user(username, group=None, **extra):
    user = User.objects.create_user(username=username, email=f"{username}@example.test", password="test-password", **extra)
    if group:
        user.groups.add(Group.objects.get(name=group))
    return user


@pytest.fixture
def student(db):
    return _user("help-student", "Student")


@pytest.fixture
def tutor(db):
    return _user("help-tutor", "Instructor", is_staff=True)


@pytest.fixture
def admin_user(db):
    return User.objects.create_superuser(username="help-admin", email="help-admin@example.test", password="test-password")


def _ask(client, question="What is a UCR?", conversation=None, page_path="/theory/", page_title="Theory"):
    response = client.post(
        reverse("assistant-ask"),
        data=json.dumps({"question": question, "conversation": conversation or str(uuid.uuid4()), "page_path": page_path, "page_title": page_title}),
        content_type="application/json",
    )
    events = [json.loads(line) for line in b"".join(response.streaming_content).decode().splitlines() if line.strip()] if response.streaming else []
    return response, events


# ---------- settings ----------

def test_settings_explain_what_is_missing(db, monkeypatch):
    cfg = AssistantSettings.load()
    assert cfg.problem() == "The help assistant is switched off."
    cfg.enabled = True
    assert cfg.problem() == "No model has been chosen."
    cfg.model = "model-a"
    assert cfg.problem() == "No base URL has been set."
    cfg.base_url = "https://gateway.example.test/v1"
    cfg.api_key_env = "HELP_ASSISTANT_MISSING_API_KEY"
    assert "HELP_ASSISTANT_MISSING_API_KEY is not set" in cfg.problem()
    cfg.api_key_env = KEY_VAR
    assert cfg.problem() == ""
    # Anthropic's own address is the default, so no base URL is needed there.
    cfg.api_style, cfg.base_url = AssistantSettings.ApiStyle.ANTHROPIC, ""
    assert cfg.problem() == ""


# ---------- widget ----------

def _widget(user, path="/"):
    request = RequestFactory().get(path)
    request.user = user
    return Template("{% load assistant_tags %}{% help_assistant %}").render(Context({"request": request}))


def test_widget_hidden_until_switched_on(student):
    assert "help-chat.js" not in _widget(student)
    cfg = AssistantSettings.load()
    cfg.enabled = True
    cfg.save()
    assert "help-chat.js" in _widget(student)


@pytest.mark.parametrize("who", ["student", "tutor", "admin_user"])
def test_widget_for_every_role(ready, who, request):
    html = _widget(request.getfixturevalue(who))
    assert "help-chat.js" in html and 'data-assessment="0"' in html


def test_widget_knows_where_to_sign_in_again(ready, student):
    assert f'data-login-url="{reverse("login")}"' in _widget(student)


def test_widget_not_for_visitors_or_inside_advanced_admin(ready, admin_user):
    assert "help-chat.js" not in _widget(AnonymousUser())
    assert "help-chat.js" not in _widget(admin_user, "/admin/")


# ---------- asking ----------

def test_question_is_answered_streamed_and_logged(ready, student, client):
    client.force_login(student)
    response, events = _ask(client)
    assert response["Content-Type"] == "application/x-ndjson"
    assert [e["text"] for e in events if e["type"] == "text"] == FakeConnector.pieces
    assert events[-1]["type"] == "done"
    row = AssistantMessage.objects.get()
    assert row.role == "student"
    assert row.answer == "A UCR ties every document together."
    assert row.status == AssistantMessage.Status.ANSWERED
    assert (row.input_tokens, row.output_tokens) == (11, 7)
    assert row.model == "model-a" and row.api_style == "openai"


def test_roles_are_recorded(ready, tutor, admin_user, client):
    client.force_login(tutor)
    _ask(client)
    client.force_login(admin_user)
    _ask(client)
    assert sorted(AssistantMessage.objects.values_list("role", flat=True)) == ["administrator", "instructor"]


def test_no_personal_details_go_to_the_service(ready, student, client):
    client.force_login(student)
    _ask(client)
    sent = json.dumps(FakeConnector.calls)
    assert student.username not in sent and student.email not in sent


def test_earlier_turns_of_the_same_chat_are_sent(ready, student, client):
    client.force_login(student)
    chat = str(uuid.uuid4())
    _ask(client, "First question", conversation=chat)
    _ask(client, "Second question", conversation=chat)
    sent = FakeConnector.calls[-1]["messages"]
    assert [m["content"] for m in sent] == ["First question", "A UCR ties every document together.", "Second question"]


def test_service_failure_shows_error_and_is_logged(ready, student, client):
    client.force_login(student)
    FakeConnector.fail = "The service is busy (rate limit). Try again shortly."
    _, events = _ask(client)
    assert events == [{"type": "error"}]
    row = AssistantMessage.objects.get()
    assert row.status == AssistantMessage.Status.FAILED and "rate limit" in row.error


def test_misconfigured_assistant_answers_with_error(ready, student, client, monkeypatch):
    monkeypatch.delenv(KEY_VAR)
    client.force_login(student)
    _, events = _ask(client)
    assert events == [{"type": "error"}]
    assert FakeConnector.calls == []
    assert "is not set" in AssistantMessage.objects.get().error


def test_switched_off_assistant_refuses(ready, student, client):
    ready.enabled = False
    ready.save()
    client.force_login(student)
    response, _ = _ask(client)
    assert response.status_code == 503


def test_too_many_questions_in_a_minute(ready, student, client):
    client.force_login(student)
    for _ in range(views.PER_MINUTE_LIMIT):
        _ask(client)
    _, events = _ask(client)
    assert events == [{"type": "error"}]
    assert len(FakeConnector.calls) == views.PER_MINUTE_LIMIT


def test_signed_out_and_bad_requests(ready, student, client):
    assert client.post(reverse("assistant-ask"), data="{}", content_type="application/json").status_code == 401
    client.force_login(student)
    assert client.get(reverse("assistant-ask")).status_code == 405
    response, _ = _ask(client, question="   ")
    assert response.status_code == 400
    response, _ = _ask(client, question="x" * (views.MAX_QUESTION_CHARS + 1))
    assert response.status_code == 400


# ---------- assessment rule ----------

def test_assessment_rule_added_when_in_assessment(ready, student, client, monkeypatch):
    monkeypatch.setattr(knowledge, "in_assessment", lambda user, path="": True)
    client.force_login(student)
    _ask(client)
    assert "THE USER IS IN AN ASSESSMENT" in FakeConnector.calls[-1]["system"]
    assert AssistantMessage.objects.get().in_assessment is True


def test_no_assessment_rule_otherwise(ready, student, client):
    client.force_login(student)
    _ask(client)
    assert "THE USER IS IN AN ASSESSMENT" not in FakeConnector.calls[-1]["system"]


def test_assessment_pages_count_as_in_assessment(student):
    path = reverse("assessment-take", args=[uuid.uuid4()])
    assert knowledge.in_assessment(student, path) is True
    assert knowledge.in_assessment(student, "/theory/") is False


def test_widget_shows_assessment_banner_on_assessment_pages(ready, student):
    html = _widget(student, reverse("hybrid-assessment-run", args=[uuid.uuid4()]))
    assert 'data-assessment="1"' in html


# ---------- Advanced Admin ----------

def test_settings_page_never_shows_the_key(ready, admin_user, client):
    client.force_login(admin_user)
    response = client.get(reverse("admin:assistant_assistantsettings_changelist"), follow=True)
    content = response.content.decode()
    assert response.status_code == 200
    assert f"Found in {KEY_VAR} (hidden)." in content
    assert SECRET not in content


def test_refresh_models_fills_the_list(ready, admin_user, client):
    client.force_login(admin_user)
    url = reverse("admin:assistant_assistantsettings_refresh_models", args=[ready.pk])
    client.get(url)
    ready.refresh_from_db()
    assert ready.available_models == ["model-a", "model-b"]
    page = client.get(reverse("admin:assistant_assistantsettings_change", args=[ready.pk])).content.decode()
    assert '<option value="model-b">' in page


def test_test_connection_reports_reply(ready, admin_user, client):
    client.force_login(admin_user)
    url = reverse("admin:assistant_assistantsettings_test_connection", args=[ready.pk])
    page = client.get(url, follow=True).content.decode()
    assert "Connected." in page


def test_question_log_is_read_only_for_admin(ready, student, admin_user, client):
    client.force_login(student)
    _ask(client)
    client.force_login(admin_user)
    listing = client.get(reverse("admin:assistant_assistantmessage_changelist"))
    assert listing.status_code == 200 and "What is a UCR?" in listing.content.decode()
    assert client.get(reverse("admin:assistant_assistantmessage_add")).status_code == 403


def test_students_cannot_open_the_settings(ready, student, client):
    client.force_login(student)
    response = client.get(reverse("admin:assistant_assistantsettings_changelist"))
    assert response.status_code in (302, 403)


@pytest.mark.django_db
def test_editor_notes_in_the_guide_are_not_sent():
    """Notes for whoever edits the guide stay in it, not in what the AI reads (2026-12-16)."""
    from assistant import knowledge

    sent = knowledge.app_guide()
    assert "<!--" not in sent and "DRAFT" not in sent and "Bernard" not in sent
    assert sent.startswith("# Customs Training Simulator")
    assert "TRAINING SIMULATOR, NOT OFFICIAL ICUMS" in sent


@pytest.mark.django_db
def test_the_assistant_uses_the_app_name():
    from assistant import knowledge

    prompt = knowledge.system_prompt("student", False, "", "/", "")
    assert "Customs Training Simulator" in prompt and "ICUMS Training Simulator" not in prompt


@pytest.mark.django_db
def test_the_guide_is_edited_in_admin_and_keeps_what_it_replaced(client):
    """The guide lives in Advanced Admin (2026-12-16): an edit applies to the next question at
    once, and the replaced text is kept."""
    from accounts.models import User
    from assistant import knowledge
    from assistant.models import AssistantGuide, AssistantGuideRevision

    guide = AssistantGuide.load()
    assert guide.text.startswith("# Customs Training Simulator")  # started from the file
    before = guide.text
    client.force_login(User.objects.create_superuser(username="guide-admin", email="guide-admin@example.test", password="x"))
    url = reverse("admin:assistant_assistantguide_change", args=[guide.pk])
    assert client.get(reverse("admin:assistant_assistantguide_changelist")).url == url
    new_text = "# Customs Training Simulator\n\n<!-- editor note -->\nThe Customs desk is for instructors.\n"
    assert client.post(url, {"text": new_text, "_save": "Save"}).status_code == 302
    sent = knowledge.app_guide()
    assert "The Customs desk is for instructors." in sent and "editor note" not in sent
    revision = AssistantGuideRevision.objects.get()
    assert revision.text == before and revision.replaced_by.username == "guide-admin"
    assert AssistantGuide.load().updated_by.username == "guide-admin"
    # Saving without changing the text keeps no extra copy.
    client.post(url, {"text": new_text, "_save": "Save"})
    assert AssistantGuideRevision.objects.count() == 1
