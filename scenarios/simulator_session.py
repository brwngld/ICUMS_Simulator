"""The simulator sign-in session: it ends after 30 minutes without activity.

ICUMS signs a user out after half an hour idle, and the simulator's top bar
shows the countdown (design/prototype/simulator-portal.html, "29:52 · Reset").
A learner's simulator sign-in is the session key ``simulator_user_id``; this
module stamps the last activity beside it and drops the sign-in once the
stamp is older than SIMULATOR_IDLE_SECONDS. Staff (simulator authors) have
permanent access and no simulator sign-in, so nothing here applies to them.
"""

import time

SIMULATOR_IDLE_SECONDS = 30 * 60
SEEN_KEY = "simulator_seen_at"
# Requests under these paths are simulator activity and restart the countdown.
SIMULATOR_ACTIVITY_PREFIX = "/practical/"


def touch(request):
    """Record simulator activity now."""
    request.session[SEEN_KEY] = time.time()


def seconds_left(request):
    """Seconds before an idle simulator sign-in ends, or None without one."""
    if not request.session.get("simulator_user_id"):
        return None
    seen = request.session.get(SEEN_KEY)
    if seen is None:
        return None
    return max(0, int(SIMULATOR_IDLE_SECONDS - (time.time() - seen)))


def end(request):
    request.session.pop("simulator_user_id", None)
    request.session.pop(SEEN_KEY, None)


class SimulatorIdleTimeoutMiddleware:
    """End a simulator sign-in after 30 idle minutes; activity restarts the clock."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        session = getattr(request, "session", None)
        if session is not None and session.get("simulator_user_id"):
            seen = session.get(SEEN_KEY)
            if seen is not None and time.time() - seen >= SIMULATOR_IDLE_SECONDS:
                end(request)
            elif request.path.startswith(SIMULATOR_ACTIVITY_PREFIX) or seen is None:
                touch(request)
        return self.get_response(request)
