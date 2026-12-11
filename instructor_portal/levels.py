"""The five levels of a theory course (level ladder, approved 2026-12-11).

A theory course is five fixed levels, Beginner to Advanced. Each level is
stored as one Course row in the version (``difficulty`` = the level key), so
level unlocking, progress and certificates keep working unchanged. The
instructor never adds or removes levels; they are made with the course.
"""
from learning.models import Course
from onboarding.models import Programme

LEVELS = Programme.Difficulty.ladder_choices()


def ensure_levels(version):
    """Make sure the version has one Course row per level; return them in order.

    Versions made before the ladder already hold a Course at some levels:
    the first one at each level (by order) is that level's row. Missing levels
    are created, required and unpublished, with the level key as their code
    (suffixed when an older course already uses it).
    """
    existing = {}
    for course in Course.objects.filter(programme_version=version).order_by("order", "title"):
        existing.setdefault(course.difficulty, course)
    taken = set(Course.objects.filter(programme_version=version).values_list("code", flat=True))
    rows = []
    for index, (key, label) in enumerate(LEVELS, start=1):
        course = existing.get(key)
        if course is None:
            code, n = key, 2
            while code in taken:
                code, n = f"{key}-{n}", n + 1
            taken.add(code)
            course = Course.objects.create(
                programme_version=version, code=code, title=label, difficulty=key, is_required=True, order=index,
            )
        rows.append(course)
    return rows
