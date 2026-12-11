"""The levels a theory course offers (course builder plan, agreed 2026-12-11).

Like Udemy or Coursera, a theory course has its own level, chosen when it is
made: Beginner, Intermediate or Advanced. That level is the top of the
course: a Beginner course offers only Beginner, an Intermediate course offers
Beginner and Intermediate, an Advanced course all three. The setting "Use
in-between levels" (``Programme.use_in_between_levels``) adds Beginner to
Intermediate and Intermediate to Advanced. Nothing is compulsory to fill.

Each level a module uses is stored as one hidden ``learning.Course`` row in
the version (``difficulty`` = the level key), so level unlocking, progress
and certificates keep working unchanged.
"""
from learning.models import Course
from onboarding.models import Programme

D = Programme.Difficulty
LADDER = [key for key, _label in D.ladder_choices()]
MAIN_LEVELS = [D.BEGINNER, D.INTERMEDIATE, D.ADVANCED]
IN_BETWEEN = [D.BEGINNER_INTERMEDIATE, D.INTERMEDIATE_ADVANCED]
LABELS = dict(D.choices)
# The levels offered for a course's own level on the new-course form.
COURSE_LEVEL_CHOICES = [(key, LABELS[key]) for key in MAIN_LEVELS]


def course_top(programme):
    """The course's own level; a course without one (or "Beginner to
    Advanced", from before this plan) reaches Advanced."""
    return programme.difficulty if programme.difficulty in LADDER else D.ADVANCED


def course_levels(programme):
    """The level keys a course offers, lowest first."""
    top = LADDER.index(course_top(programme))
    return [
        key for key in LADDER[: top + 1]
        if key in MAIN_LEVELS or programme.use_in_between_levels
    ]


def ensure_levels(version):
    """One Course row per level the course offers; return them in order.

    Versions made before this plan may already hold a Course at a level:
    the first one at each level (by order) is that level's row. Missing levels
    are created, required and unpublished, with the level key as their code
    (suffixed when an older course already uses it).
    """
    existing = {}
    for course in Course.objects.filter(programme_version=version).order_by("order", "title"):
        existing.setdefault(course.difficulty, course)
    taken = set(Course.objects.filter(programme_version=version).values_list("code", flat=True))
    rows = []
    for key in course_levels(version.programme):
        course = existing.get(key)
        if course is None:
            code, n = key, 2
            while code in taken:
                code, n = f"{key}-{n}", n + 1
            taken.add(code)
            course = Course.objects.create(
                programme_version=version, code=code, title=LABELS[key], difficulty=key,
                is_required=True, order=LADDER.index(key) + 1,
            )
        rows.append(course)
    return rows


def level_rows(version):
    """Every level row of the version a module may sit in, lowest level first:
    the course's levels plus any other level that already holds modules.
    A draft gets any missing level rows first."""
    if version.status == version.Status.DRAFT:
        ensure_levels(version)
    offered = set(course_levels(version.programme))
    rows = {}
    for course in Course.objects.filter(programme_version=version).order_by("order", "title"):
        if course.difficulty in LADDER and course.difficulty not in rows:
            if course.difficulty in offered or course.modules.exists():
                rows[course.difficulty] = course
    return [rows[key] for key in LADDER if key in rows]
