"""Business logic and financial analytics services for gambling sessions.

Keeping aggregation, semester window calculations, and cumulative profit
series generation in this module separates domain logic from HTTP/DRF views.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.db.models import Count, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from tracker.models import GamblingSession

ZERO_AMOUNT = Decimal('0.00')


def get_semester_bounds(reference_date: date) -> tuple[date, date]:
    """Return the inclusive (start_date, end_date) bounds for a date's semester.

    Academic semester boundaries are fixed for every calendar year as:
      - Spring: January 1  through May 15    (01/01 - 05/15)
      - Summer: May 16     through August 15 (05/16 - 08/15)
      - Fall:   August 16  through December 31 (08/16 - 12/31)

    Args:
        reference_date: A `datetime.date` (or `datetime.datetime`) used to
            determine which semester window applies.

    Returns:
        A 2-tuple of `(start_date, end_date)` as `datetime.date` instances.
    """
    if isinstance(reference_date, datetime):
        reference_date = reference_date.date()

    year = reference_date.year
    spring_start, spring_end = date(year, 1, 1), date(year, 5, 15)
    summer_start, summer_end = date(year, 5, 16), date(year, 8, 15)
    fall_start, fall_end = date(year, 8, 16), date(year, 12, 31)

    if reference_date <= spring_end:
        return spring_start, spring_end
    if reference_date <= summer_end:
        return summer_start, summer_end
    return fall_start, fall_end


def _calculate_win_percentage(win_count: int, total_count: int) -> float:
    """Compute win percentage rounded to 2 decimal places.

    Financial rule for win rate:
      - Only sessions with strictly positive profit (`result > 0`) count as wins.
      - Break-even sessions (`result == 0`) are NOT counted as wins, but they
        ARE included in `total_count` (the denominator) because a $0 session
        did not generate profit.
      - If `total_count` is 0, returns `0.0` to avoid division by zero.
    """
    if total_count == 0:
        return 0.0
    return round((win_count / total_count) * 100, 2)


def _decimal_to_currency_float(amount: Decimal) -> float:
    """Convert a Decimal dollar amount to a 2-decimal-place float for JSON."""
    return float(amount.quantize(Decimal('0.01')))


def calculate_dashboard_stats(
    user: User,
    reference_date: date | None = None,
) -> dict[str, Any]:
    """Calculate overall and per-location financial statistics for a user.

    Timeframe definitions (anchored to `reference_date`, defaulting to today):
      - All-Time (`all_time_net`): Sum of `result` across every session owned
        by the user regardless of date.
      - Year-to-Date (`ytd_net`): Sum of `result` for all sessions within the
        current calendar year (January 1 through December 31 of
        `reference_date.year`).
      - Semester-to-Date (`semester_net`): Sum of `result` for all sessions
        falling inclusively within the semester bounds returned by
        `get_semester_bounds(reference_date)`.

    Win percentage calculation:
      - Defined as `(winning_sessions / total_sessions) * 100`, where a winning
        session has `result > 0`.
      - Break-even sessions (`result == 0`) are excluded from the numerator
        (not a win) and included in the denominator (part of total sessions).

    Args:
        user: The authenticated Django `User` whose sessions should be analyzed.
        reference_date: Optional date override for YTD and semester calculations
            (useful for deterministic testing). Defaults to `timezone.localdate()`.

    Returns:
        A dictionary with two keys:
          - `totals`: Overall `all_time_net`, `ytd_net`, `semester_net`,
            `session_count`, and `win_percentage`.
          - `location_stats`: List of dicts (ordered alphabetically by location),
            each containing `location`, `all_time_net`, `ytd_net`,
            `semester_net`, `session_count`, and `win_percentage`.
    """
    today = reference_date or timezone.localdate()
    if isinstance(today, datetime):
        today = today.date()

    year_start = date(today.year, 1, 1)
    year_end = date(today.year, 12, 31)
    semester_start, semester_end = get_semester_bounds(today)

    ytd_filter = Q(date__gte=year_start, date__lte=year_end)
    semester_filter = Q(date__gte=semester_start, date__lte=semester_end)
    win_filter = Q(result__gt=ZERO_AMOUNT)

    user_sessions = GamblingSession.objects.filter(user=user)

    # Aggregate overall totals in a single SQL query using exact Decimal math.
    totals_agg = user_sessions.aggregate(
        all_time_net=Coalesce(Sum('result'), ZERO_AMOUNT),
        ytd_net=Coalesce(Sum('result', filter=ytd_filter), ZERO_AMOUNT),
        semester_net=Coalesce(Sum('result', filter=semester_filter), ZERO_AMOUNT),
        session_count=Count('id'),
        win_count=Count('id', filter=win_filter),
    )

    totals = {
        'all_time_net': _decimal_to_currency_float(totals_agg['all_time_net']),
        'ytd_net': _decimal_to_currency_float(totals_agg['ytd_net']),
        'semester_net': _decimal_to_currency_float(totals_agg['semester_net']),
        'session_count': totals_agg['session_count'],
        'win_percentage': _calculate_win_percentage(
            totals_agg['win_count'],
            totals_agg['session_count'],
        ),
    }

    # Aggregate the same metrics grouped by location in a single SQL query.
    location_rows = (
        user_sessions.values('location')
        .annotate(
            all_time_net=Coalesce(Sum('result'), ZERO_AMOUNT),
            ytd_net=Coalesce(Sum('result', filter=ytd_filter), ZERO_AMOUNT),
            semester_net=Coalesce(Sum('result', filter=semester_filter), ZERO_AMOUNT),
            session_count=Count('id'),
            win_count=Count('id', filter=win_filter),
        )
        .order_by('location')
    )

    location_stats = [
        {
            'location': row['location'],
            'all_time_net': _decimal_to_currency_float(row['all_time_net']),
            'ytd_net': _decimal_to_currency_float(row['ytd_net']),
            'semester_net': _decimal_to_currency_float(row['semester_net']),
            'session_count': row['session_count'],
            'win_percentage': _calculate_win_percentage(
                row['win_count'],
                row['session_count'],
            ),
        }
        for row in location_rows
    ]

    return {
        'totals': totals,
        'location_stats': location_stats,
    }


def calculate_cumulative_graph(
    user: User,
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[dict[str, Any]]:
    """Build a chronological running-total profit series for a user's sessions.

    Sessions are optionally filtered to `[start_date, end_date]` (inclusive) and
    sorted chronologically by `(date, created_at, id)` so same-day sessions
    appear in the order they were recorded. The running cumulative total starts
    at `$0.00` for the selected timeframe and is accumulated using `Decimal`
    arithmetic to avoid binary floating-point rounding drift.

    Args:
        user: The authenticated Django `User` whose sessions should be plotted.
        start_date: Optional inclusive lower bound on `GamblingSession.date`.
        end_date: Optional inclusive upper bound on `GamblingSession.date`.

    Returns:
        A list of data-point dictionaries in chronological order:
        `[{"date": "MM/DD/YYYY", "session_result": float, "cumulative_total": float}, ...]`
    """
    sessions = GamblingSession.objects.filter(user=user)

    if start_date is not None:
        sessions = sessions.filter(date__gte=start_date)
    if end_date is not None:
        sessions = sessions.filter(date__lte=end_date)

    # Order oldest-to-newest so the cumulative sum progresses forward in time.
    chronological_sessions = sessions.order_by('date', 'created_at', 'id').only(
        'date',
        'result',
    )

    running_total = ZERO_AMOUNT
    data_points: list[dict[str, Any]] = []

    for session in chronological_sessions:
        running_total += session.result
        data_points.append(
            {
                'date': session.date.strftime('%m/%d/%Y'),
                'session_result': _decimal_to_currency_float(session.result),
                'cumulative_total': _decimal_to_currency_float(running_total),
            }
        )

    return data_points
