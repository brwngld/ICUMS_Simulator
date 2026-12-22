"""Template helpers for the Clear Desk simulator shell (templates/core/base_simulator.html)."""
from django import template

register = template.Library()

_AREAS = (
    ("/practical/clearance", "Clearance"),
    ("/practical/single-window", "Single Window"),
    ("/practical/cargo", "Cargo"),
    ("/practical/access", "Cargo"),
)


@register.simple_tag(takes_context=True)
def sim_shell(context):
    """Sidebar data for the simulator shell, from the same navigation the
    Unfold sidebar used (core.admin_dashboard._simulator_navigation):
    plain link groups first, then the area's collapsible sections as a tree.
    Also the signed-in identity: the service provider the instructor
    assigned to this learner, shown under their name."""
    from core.admin_dashboard import _simulator_navigation

    request = context.get("request")
    if request is None or not request.user.is_authenticated:
        return {"links": [], "sections": [], "area": "", "provider": None}
    path = request.path
    links, sections = [], []
    def mark(item):
        """An item with "children" is a sub-group: open when one of its pages is current."""
        if "children" in item:
            children = [mark(child) for child in item["children"]]
            return {**item, "children": children, "current": False, "open": any(c["current"] for c in children)}
        return {**item, "current": item.get("link", "") == path}

    for group in _simulator_navigation(request):
        items = [mark(item) for item in group.get("items", [])]
        if group.get("collapsible"):
            sections.append({"title": group["title"], "items": items, "open": any(i["current"] or i.get("open") for i in items)})
        else:
            links.extend(items)
    if sections and not any(s["open"] for s in sections):
        sections[0]["open"] = True
    area = next((label for prefix, label in _AREAS if path.startswith(prefix)), "")
    from scenarios.models import TrainingServiceProvider

    provider = TrainingServiceProvider.objects.filter(accounts=request.user).order_by("pk").first()
    return {"links": links, "sections": sections, "area": area, "provider": provider}


@register.simple_tag(takes_context=True)
def learner_nav(context):
    """The learner sidebar's items (core.admin_dashboard.learner_sidebar)."""
    from core.admin_dashboard import learner_sidebar

    request = context.get("request")
    if request is None or not request.user.is_authenticated:
        return {"items": [], "instructor": [], "admin_link": ""}
    return learner_sidebar(request)


@register.simple_tag(takes_context=True)
def instructor_nav(context):
    """The instructor sidebar's items (core.admin_dashboard.instructor_sidebar)."""
    from core.admin_dashboard import instructor_sidebar

    request = context.get("request")
    if request is None or not request.user.is_authenticated:
        return {"items": [], "admin_link": "", "learning_link": ""}
    return instructor_sidebar(request)
