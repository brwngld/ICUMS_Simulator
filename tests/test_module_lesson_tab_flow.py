from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from learning.models import Lesson, Module
from onboarding.models import Programme, ProgrammeVersion
from progress.models import LessonProgress


class ModuleLessonTabFlowTests(TestCase):
    def setUp(self):
        group, _ = Group.objects.get_or_create(name="Instructor")
        self.instructor = get_user_model().objects.create_user(username="lesson-tab-instructor", password="test-password")
        self.instructor.groups.add(group)
        self.client.force_login(self.instructor)
        programme = Programme.objects.create(name="Lesson tab course", code="lesson-tab-course")
        self.version = ProgrammeVersion.objects.create(programme=programme, version=1)
        self.module = Module.objects.create(
            programme_version=self.version, code="lesson-tab-module", title="Lesson tab module"
        )

    def test_module_lessons_tab_adds_a_lesson_with_one_button(self):
        response = self.client.get(f'{reverse("module-edit", args=[self.module.pk])}?tab=lessons')
        self.assertNotContains(response, 'id="add-lesson"')
        self.assertContains(response, f'action="{reverse("lesson-create", args=[self.module.pk])}"')
        self.assertContains(response, reverse("course-builder-detail", args=[self.version.pk]))

    def test_added_lesson_opens_in_the_lesson_editor(self):
        response = self.client.post(reverse("lesson-create", args=[self.module.pk]))
        lesson = Lesson.objects.get(module=self.module)
        self.assertEqual(lesson.title, "Untitled lesson")
        self.assertRedirects(response, f'{reverse("lesson-edit", args=[lesson.pk])}?new=1')

    def test_saved_lesson_returns_to_the_lesson_editor(self):
        lesson = Lesson.objects.create(module=self.module, slug="editable", title="Editable lesson")
        response = self.client.post(reverse("lesson-edit", args=[lesson.pk]), {
            "title": "Updated lesson",
            "summary": "Updated summary",
            "objectives": "Updated objective",
            "key_terms": "Term :: Definition",
            "active_tab": "sections",
            "form-TOTAL_FORMS": "0",
            "form-INITIAL_FORMS": "0",
            "form-MIN_NUM_FORMS": "0",
            "form-MAX_NUM_FORMS": "1000",
        })
        self.assertRedirects(response, reverse("lesson-edit", args=[lesson.pk]))

    def test_draft_lesson_can_be_deleted_from_module_tab(self):
        lesson = Lesson.objects.create(module=self.module, slug="disposable", title="Disposable lesson")
        response = self.client.post(reverse("lesson-delete", args=[lesson.pk]))
        self.assertRedirects(response, f'{reverse("module-edit", args=[self.module.pk])}?tab=lessons')
        self.assertFalse(Lesson.objects.filter(pk=lesson.pk).exists())

    def test_lesson_with_student_progress_cannot_be_deleted(self):
        student = get_user_model().objects.create_user(username="lesson-student", password="test-password")
        enrolment = self.version.enrolments.create(student=student)
        lesson = Lesson.objects.create(module=self.module, slug="started", title="Started lesson")
        LessonProgress.objects.create(enrolment=enrolment, lesson=lesson)
        response = self.client.post(reverse("lesson-delete", args=[lesson.pk]), follow=True)
        self.assertContains(response, "cannot be deleted because it already has learner activity")
        self.assertTrue(Lesson.objects.filter(pk=lesson.pk).exists())
