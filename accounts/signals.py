"""Every student gets a Student ID as soon as they are one (2026-12-16): when added to the Student
group, or enrolled in a programme, whichever way the account was made."""
from django.contrib.auth import get_user_model
from django.db.models.signals import m2m_changed, post_save
from django.dispatch import receiver

from .models import ensure_student_id

STUDENT_GROUP = "Student"


@receiver(m2m_changed, sender=get_user_model().groups.through)
def student_group_added(sender, instance, action, reverse, model, pk_set, **kwargs):
    if action != "post_add" or not pk_set:
        return
    from django.contrib.auth.models import Group

    if not reverse:
        # user.groups.add(group, ...)
        if Group.objects.filter(pk__in=pk_set, name=STUDENT_GROUP).exists():
            ensure_student_id(instance)
    elif instance.name == STUDENT_GROUP:
        # group.user_set.add(user, ...)
        for user in get_user_model().objects.filter(pk__in=pk_set, student_id__isnull=True):
            ensure_student_id(user)


@receiver(post_save, sender="onboarding.Enrolment")
def enrolled(sender, instance, created, **kwargs):
    if created:
        ensure_student_id(instance.student)
