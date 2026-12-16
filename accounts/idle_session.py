"""Sign-in idle timeout (2026-12-16): 30 minutes without activity signs you out.

Every request a signed-in person makes is activity and puts the clock back to 30 minutes. The
header's Reset puts 60 minutes on it, once; the next activity goes back to 30. The header shows
the countdown after the notifications bell; when it reaches zero the page asks the server (without
counting as activity) whether time is really up, since another tab may have been active.
"""
import time

from django.contrib import messages
from django.contrib.auth import logout
from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST

IDLE_SECONDS = 30 * 60
EXTENDED_SECONDS = 60 * 60
SEEN_KEY = "account_seen_at"
LIMIT_KEY = "account_idle_limit"
STATUS_PATH_SUFFIX = "/session/status/"
SIGNED_OUT_MESSAGE = "You were signed out after 30 minutes without activity."


def seconds_left(request):
    """Seconds before this sign-in ends for inactivity, or None when not signed in or not yet stamped."""
    if not request.user.is_authenticated:
        return None
    seen = request.session.get(SEEN_KEY)
    if seen is None:
        return None
    limit = request.session.get(LIMIT_KEY, IDLE_SECONDS)
    return max(0, int(limit - (time.time() - seen)))


def _touch(request, limit=IDLE_SECONDS):
    request.session[SEEN_KEY] = time.time()
    request.session[LIMIT_KEY] = limit


class IdleSignOutMiddleware:
    """Sign out after the idle limit; any other request is activity and restarts the 30 minutes."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            left = seconds_left(request)
            if left == 0:
                logout(request)
                messages.info(request, SIGNED_OUT_MESSAGE)
            elif not request.path.endswith(STATUS_PATH_SUFFIX):
                _touch(request)
        return self.get_response(request)


@require_POST
def extend(request):
    """The header's Reset: 60 minutes from now (the next activity goes back to 30)."""
    if not request.user.is_authenticated:
        return JsonResponse({"seconds_left": 0}, status=401)
    _touch(request, EXTENDED_SECONDS)
    return JsonResponse({"seconds_left": EXTENDED_SECONDS})


@require_GET
def status(request):
    """Time left, without counting as activity (the middleware skips this path)."""
    return JsonResponse({"seconds_left": seconds_left(request) or 0})


def context(request):
    """The header countdown's starting value."""
    left = seconds_left(request)
    return {"account_seconds_left": IDLE_SECONDS if left is None else left}
