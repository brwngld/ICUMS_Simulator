"""Exchange rates: GHS for one unit of each currency.

Instructors set the rates on the Currency rates page, either by hand (manual)
or from a public feed (automatic). As in ICUMS, the rates change on Tuesdays. A
saved application or BOE keeps the rate it was made with; an unpaid bill follows
the new one (scenarios.boe_bills).
"""

import json
import logging
import urllib.request
from datetime import datetime, timedelta, timezone as datetime_timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

logger = logging.getLogger(__name__)

CURRENCY_NAMES = {"GHS": "Ghanaian Cedi", "USD": "US $", "GBP": "STD Pound", "EUR": "EURO", "CAD": "Canadian $",
                  "CHF": "Switz. Franc", "JPY": "Japanese Yen", "SEK": "Swedish Kronor", "NOK": "Norwegian Kronor",
                  "DKK": "Danish Kronor", "AUD": "Australian $", "ZAR": "South Africa", "CNY": "Chinese Yuan",
                  "NZD": "New Zealand $", "NGN": "Nigerian naira", "XOF": "franc CFA BCEAO"}
BASE_CURRENCY = "GHS"
#: In force until rates are first saved.
STARTING_RATES = {"GHS": "1", "USD": "12.41", "GBP": "16.22", "EUR": "14.08", "CAD": "9.02", "CHF": "13.90",
                  "JPY": "0.085", "SEK": "1.20", "NOK": "1.18", "DKK": "1.89", "AUD": "8.10", "ZAR": "0.71",
                  "CNY": "1.71", "NZD": "7.35", "NGN": "0.008", "XOF": "0.021"}
#: Four places, as applications store their rate.
RATE_PLACES = Decimal("0.0001")
RATE_LIMIT = Decimal("1000000")

#: Free daily feed, no account. Its terms ask for the attribution link the page shows.
FEED_URL = "https://open.er-api.com/v6/latest/USD"
FEED_TIMEOUT = 4
FEED_MAX_BYTES = 200_000
CHANGE_DAY = 1  # Tuesday
RETRY_AFTER = timedelta(hours=1)


class CurrencyFeedError(Exception):
    """The feed could not be read or its answer is not usable."""


def rate_text(rate):
    """12.4100 -> "12.41": the plain form kept on records and pages."""
    return f"{Decimal(rate).normalize():f}"


def current_rates():
    """The rates in force, {code: text}, in the Common Code search's order."""
    from .models import CurrencyRate

    stored = dict(CurrencyRate.objects.values_list("code", "rate"))
    return {code: rate_text(stored.get(code, STARTING_RATES[code])) for code in CURRENCY_NAMES}


def rates_for(currency="", rate=None):
    """The rates a saved record works with: its own currency keeps its own rate."""
    rates = current_rates()
    code = str(currency or "").split(",", 1)[0].strip().upper()
    try:
        own = Decimal(str(rate or "0").replace(",", ""))
    except InvalidOperation:
        own = Decimal("0")
    if code in CURRENCY_NAMES and own.is_finite() and own > 0:
        rates[code] = rate_text(own)
    return rates


def clean_rate(value):
    """A usable rate to four places, or None."""
    try:
        rate = Decimal(str(value).replace(",", "").strip())
    except InvalidOperation:
        return None
    if not rate.is_finite() or not 0 < rate < RATE_LIMIT:
        return None
    return rate.quantize(RATE_PLACES, rounding=ROUND_HALF_UP) or None


def fetch_rates():
    """(rates, published) from the feed. The request carries nothing about the simulator."""
    request = urllib.request.Request(FEED_URL, headers={"User-Agent": "exchange-rate-client/1.0", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=FEED_TIMEOUT) as response:
            answer = json.loads(response.read(FEED_MAX_BYTES))
        per_dollar = {code: Decimal(str(answer["rates"][code])) for code in CURRENCY_NAMES}
        published = datetime.fromtimestamp(int(answer["time_last_update_unix"]), tz=datetime_timezone.utc)
        rates = {code: clean_rate(per_dollar[BASE_CURRENCY] / per_dollar[code]) for code in CURRENCY_NAMES if code != BASE_CURRENCY}
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError) as error:
        raise CurrencyFeedError("The automatic rates could not be read.") from error
    if not all(rates.values()):
        raise CurrencyFeedError("The automatic rates are not complete.")
    return rates, published


def _store(rates, user):
    from .models import CurrencyRate

    current = current_rates()
    for code, rate in rates.items():
        # An unchanged rate keeps its date: unpaid bills follow rates set after them.
        if rate_text(rate) != current[code]:
            CurrencyRate.objects.update_or_create(code=code, defaults={"rate": rate, "updated_by": user})


def save_manual(rates, user):
    """Keep the typed rates and stop automatic updates."""
    from .models import CurrencySettings

    with transaction.atomic():
        settings = CurrencySettings.locked()
        settings.mode = CurrencySettings.Mode.MANUAL
        settings.changed_at, settings.changed_by = timezone.now(), user
        settings.save()
        _store(rates, user)


def save_automatic(user):
    """Take the feed's rates now and keep following it. Nothing changes if it cannot be read."""
    from .models import CurrencySettings

    rates, published = fetch_rates()
    with transaction.atomic():
        settings = CurrencySettings.locked()
        settings.mode = CurrencySettings.Mode.AUTOMATIC
        settings.changed_by = user
        settings.published_at = published
        settings.changed_at = settings.fetched_at = settings.attempted_at = timezone.now()
        settings.save()
        _store(rates, user)


def last_change_day(now):
    """The start of the latest Tuesday."""
    today = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
    return today - timedelta(days=(today.weekday() - CHANGE_DAY) % 7)


def rate_valid_until(now):
    """The last day the rates in force at ``now`` apply: the Monday before the next Tuesday."""
    return last_change_day(now) + timedelta(days=6)


def refresh_if_due():
    """Follow the feed every Tuesday, on the first page that needs the rates.

    One visitor claims the refresh, so others never wait for it. A feed that
    cannot be read leaves the last rates in force and is tried again in an hour.
    """
    from .models import CurrencySettings

    now = timezone.now()
    automatic = CurrencySettings.objects.filter(pk=CurrencySettings.SINGLETON, mode=CurrencySettings.Mode.AUTOMATIC)
    claimed = (automatic.filter(Q(fetched_at__isnull=True) | Q(fetched_at__lt=last_change_day(now)))
               .filter(Q(attempted_at__isnull=True) | Q(attempted_at__lte=now - RETRY_AFTER))
               .update(attempted_at=now))
    if not claimed:
        return
    try:
        rates, published = fetch_rates()
    except CurrencyFeedError:
        logger.warning("Automatic exchange rates were not refreshed", exc_info=True)
        return
    with transaction.atomic():
        settings = CurrencySettings.locked()
        # An instructor may have switched to manual while the feed was read.
        if settings.mode == CurrencySettings.Mode.AUTOMATIC:
            settings.fetched_at, settings.published_at = timezone.now(), published
            settings.save(update_fields=("fetched_at", "published_at"))
            _store(rates, None)
