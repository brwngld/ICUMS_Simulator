"""The Currency rates page: manual or automatic exchange rates for the simulator."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect
from django.views.decorators.http import require_http_methods

from core.admin_dashboard import render_student_page
from scenarios.currency import BASE_CURRENCY, CURRENCY_NAMES, CurrencyFeedError, clean_rate, current_rates, refresh_if_due, save_automatic, save_manual
from scenarios.models import CurrencySettings

from .views import _require_instructor


@login_required
@require_http_methods(["GET", "POST"])
def currency_rates(request):
    """One set of rates serves every instructor and student."""
    _require_instructor(request.user)
    typed, invalid = {}, set()
    if request.method == "POST":
        if request.POST.get("mode") == CurrencySettings.Mode.AUTOMATIC:
            try:
                save_automatic(request.user)
            except CurrencyFeedError:
                messages.error(request, "The automatic rates could not be reached. Nothing was changed. Try again later.")
            else:
                messages.success(request, "The automatic rates were updated.")
            return redirect("currency-rates")
        typed = {code: request.POST.get(f"rate_{code}", "").strip() for code in CURRENCY_NAMES if code != BASE_CURRENCY}
        cleaned = {code: clean_rate(value) for code, value in typed.items()}
        invalid = {code for code, rate in cleaned.items() if rate is None}
        if not invalid:
            save_manual(cleaned, request.user)
            messages.success(request, "The currency rates were saved.")
            return redirect("currency-rates")
        messages.error(request, f"Enter a rate above 0 for {', '.join(code for code in typed if code in invalid)}.")
    else:
        refresh_if_due()
    settings = CurrencySettings.load()
    rates = current_rates()
    return render_student_page(request, "instructor_portal/currency_rates.html", {
        "settings": settings,
        # A refused manual save keeps what was typed and the choice made.
        "automatic": settings.mode == CurrencySettings.Mode.AUTOMATIC and not typed,
        "rows": [
            {"code": code, "name": name, "rate": typed.get(code, rates.get(code, "")), "base": code == BASE_CURRENCY, "invalid": code in invalid}
            for code, name in CURRENCY_NAMES.items()
        ],
    })
