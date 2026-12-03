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
    for group in _simulator_navigation(request):
        items = [
            {**item, "current": item.get("link", "") == path}
            for item in group.get("items", [])
        ]
        if group.get("collapsible"):
            sections.append({"title": group["title"], "items": items, "open": any(i["current"] for i in items)})
        else:
            links.extend(items)
    if sections and not any(s["open"] for s in sections):
        sections[0]["open"] = True
    area = next((label for prefix, label in _AREAS if path.startswith(prefix)), "")
    from scenarios.models import TrainingServiceProvider

    provider = TrainingServiceProvider.objects.filter(owner=request.user).order_by("pk").first()
    return {"links": links, "sections": sections, "area": area, "provider": provider}
