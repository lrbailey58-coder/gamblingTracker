"""Business logic and financial analytics services for gambling sessions.

Separating domain rules from HTTP/DRF views ensures consistent financial math
across the public read-only dashboard and authenticated write/history endpoints.

Key domain rules implemented here:
  - **Public vs. Authenticated User Resolution (`get_target_user`)**:
    Authenticated users see their own data; anonymous visitors see the
    configured `PUBLIC_DASHBOARD_USERNAME` account in read-only mode.
  - **Spending Filter Rules (`is_spending_session`, `exclude_spending_sessions`)**:
    A record is classified as a Spending transfer if and only if BOTH
    `game.strip().lower() == 'spending'` AND `location.strip().lower() == 'spending'`.
    Spending entries represent bankroll transfers/withdrawals rather than
    gambling outcomes, so they:
      * ARE included in net bankroll totals (`all_time_net`, `ytd_net`,
        `semester_net`) and in the cumulative profit graph.
      * ARE excluded from `win_percentage`, `total_gambling_sessions`,
        `location_stats`, and the Recent Sessions list.
  - **Cumulative Graph Anchor-Point Math (`calculate_cumulative_graph`)**:
    Resets the running total to `starting_value` at `start_date`, plots every
    session individually (never merging same-day sessions), and inserts
    synthetic anchor points (`is_anchor=True`) on `start_date` and/or `end_date`
    whenever no real session occurs on those boundary dates.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.contrib.auth.models import User
from django.db.models import Count, Min, Q, QuerySet, Sum
from django.db.models.functions import Coalesce, Lower, Trim
from django.utils import timezone

from tracker.models import GamblingSession

ZERO_AMOUNT = Decimal('0.00')
SPENDING_KEYWORD = 'spending'


def get_target_user(request: Any) -> User | None:
    """Resolve which user's data should be queried for read-only endpoints.

    If the caller is authenticated, returns `request.user`. Otherwise, falls
    back to the user configured in `settings.PUBLIC_DASHBOARD_USERNAME` (or
    `None` if that user does not exist yet).
    """
    user = getattr(request, 'user', None)
    if user is not None and user.is_authenticated:
        return user

    public_username = getattr(settings, 'PUBLIC_DASHBOARD_USERNAME', '')
    if not public_username:
        return None
    return User.objects.filter(username=public_username).first()


def is_spending_session(session: GamblingSession) -> bool:
    """Return True when a session represents a bankroll Spending transfer.

    Spending rule: BOTH `game` and `location` must equal `"Spending"`
    (case-insensitive, ignoring leading/trailing whitespace).
    """
    return (
        session.game.strip().lower() == SPENDING_KEYWORD
        and session.location.strip().lower() == SPENDING_KEYWORD
    )


def exclude_spending_sessions(
    queryset: QuerySet[GamblingSession],
) -> QuerySet[GamblingSession]:
    """Return a queryset excluding Spending transfers using exact SQL normalization.

    Matches `is_spending_session()` by normalizing both `game` and `location`
    with `LOWER(TRIM(...))` and excluding rows where BOTH equal `'spending'`.
    """
    return queryset.annotate(
        _normalized_game=Lower(Trim('game')),
        _normalized_location=Lower(Trim('location')),
    ).exclude(
        _normalized_game=SPENDING_KEYWORD,
        _normalized_location=SPENDING_KEYWORD,
    )


def get_semester_bounds(reference_date: date) -> tuple[date, date]:
    """Return the inclusive (start_date, end_date) bounds for a date's semester.

    Academic semester boundaries are fixed for every calendar year as:
      - Spring: January 1  through May 15      (01/01 - 05/15)
      - Summer: May 16     through August 15   (05/16 - 08/15)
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
      - Only non-Spending sessions with strictly positive profit (`result > 0`)
        count as wins.
      - Break-even gambling sessions (`result == 0`) are NOT counted as wins,
        but ARE included in `total_count` (the denominator).
      - If `total_count` is 0, returns `0.0` to avoid division by zero.
    """
    if total_count == 0:
        return 0.0
    return round((win_count / total_count) * 100, 2)


def _decimal_to_currency_float(amount: Decimal) -> float:
    """Convert a Decimal dollar amount to a 2-decimal-place float for JSON."""
    return float(amount.quantize(Decimal('0.01')))


def calculate_dashboard_stats(
    user: User | None,
    reference_date: date | None = None,
) -> dict[str, Any]:
    """Calculate overall and per-location financial statistics for a user.

    Spending filter rules:
      - **Net Totals** (`all_time_net`, `ytd_net`, `semester_net`): INCLUDE
        Spending sessions because transfers affect overall net bankroll.
      - **Overall Win % & `total_gambling_sessions`**: EXCLUDE Spending sessions
        so withdrawals do not distort gambling win rate or session count.
      - **`location_stats`**: EXCLUDE Spending sessions completely so Spending
        never appears as a venue row in the per-location table.

    Timeframe definitions (anchored to `reference_date`, defaulting to today):
      - All-Time (`all_time_net`): Sum of `result` across every session owned
        by the user regardless of date.
      - Year-to-Date (`ytd_net`): Sum of `result` for all sessions within the
        current calendar year (January 1 through December 31).
      - Semester-to-Date (`semester_net`): Sum of `result` for all sessions
        falling inclusively within `get_semester_bounds(reference_date)`.

    Args:
        user: The target Django `User`, or `None` if no public/logged-in user exists.
        reference_date: Optional date override for deterministic testing.
            Defaults to `timezone.localdate()`.

    Returns:
        Dictionary containing:
          - `totals`: `all_time_net`, `ytd_net`, `semester_net`,
            `total_gambling_sessions`, `session_count` (alias of
            `total_gambling_sessions`), and `win_percentage`.
          - `location_stats`: Per-location metrics (excluding Spending), ordered
            alphabetically by `location`.
          - `first_session_date`: Earliest `YYYY-MM-DD` across all sessions
            (including Spending), or `None` if the user has no sessions.
          - `today_date`: Current reference date in `YYYY-MM-DD` format.
    """
    today = reference_date or timezone.localdate()
    if isinstance(today, datetime):
        today = today.date()

    if user is None:
        return {
            'totals': {
                'all_time_net': 0.0,
                'ytd_net': 0.0,
                'semester_net': 0.0,
                'total_gambling_sessions': 0,
                'session_count': 0,
                'win_percentage': 0.0,
            },
            'location_stats': [],
            'first_session_date': None,
            'today_date': today.isoformat(),
        }

    year_start = date(today.year, 1, 1)
    year_end = date(today.year, 12, 31)
    semester_start, semester_end = get_semester_bounds(today)

    ytd_filter = Q(date__gte=year_start, date__lte=year_end)
    semester_filter = Q(date__gte=semester_start, date__lte=semester_end)
    win_filter = Q(result__gt=ZERO_AMOUNT)

    all_sessions = GamblingSession.objects.filter(user=user)
    gambling_sessions = exclude_spending_sessions(all_sessions)

    # 1. Net bankroll totals and earliest session date INCLUDE Spending sessions.
    net_agg = all_sessions.aggregate(
        all_time_net=Coalesce(Sum('result'), ZERO_AMOUNT),
        ytd_net=Coalesce(Sum('result', filter=ytd_filter), ZERO_AMOUNT),
        semester_net=Coalesce(Sum('result', filter=semester_filter), ZERO_AMOUNT),
        first_session_date=Min('date'),
    )

    # 2. Gambling session count and win rate EXCLUDE Spending sessions.
    gambling_agg = gambling_sessions.aggregate(
        total_gambling_sessions=Count('id'),
        win_count=Count('id', filter=win_filter),
    )

    total_gambling_sessions = gambling_agg['total_gambling_sessions']
    totals = {
        'all_time_net': _decimal_to_currency_float(net_agg['all_time_net']),
        'ytd_net': _decimal_to_currency_float(net_agg['ytd_net']),
        'semester_net': _decimal_to_currency_float(net_agg['semester_net']),
        'total_gambling_sessions': total_gambling_sessions,
        'session_count': total_gambling_sessions,
        'win_percentage': _calculate_win_percentage(
            gambling_agg['win_count'],
            total_gambling_sessions,
        ),
    }

    # 3. Per-location breakdown EXCLUDES Spending sessions completely.
    location_rows = (
        gambling_sessions.values('location')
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

    first_date = net_agg['first_session_date']
    return {
        'totals': totals,
        'location_stats': location_stats,
        'first_session_date': first_date.isoformat() if first_date else None,
        'today_date': today.isoformat(),
    }


def calculate_cumulative_graph(
    user: User | None,
    start_date: date | None = None,
    end_date: date | None = None,
    starting_value: float = 0.0,
    reference_date: date | None = None,
) -> dict[str, Any]:
    """Build a chronological cumulative profit series with boundary anchor points.

    Includes ALL sessions for the user (including Spending entries) so the line
    tracks true net bankroll over time.

    Effective date-range rules:
      - If `end_date` is omitted, defaults to today (`reference_date` or
        `timezone.localdate()`).
      - If `start_date` is omitted ("All Time" mode):
          * If the user has at least one session, `start_date` is set to
            `(earliest_session.date - 1 day)` so the graph begins cleanly at
            `starting_value` one day before the first recorded session.
          * If no sessions exist (or `user` is `None`), `start_date` defaults to
            `end_date`.

    Reset-at-start-date & anchor-point math:
      1. Sessions are filtered inclusively to `start_date <= date <= end_date`
         and ordered by `(date, created_at, id)` ascending.
      2. `running_total` starts at `Decimal(str(starting_value))` at the left
         edge of the selected range (prior sessions before `start_date` do not
         carry into `running_total`).
      3. **Leftmost anchor**: If no filtered session falls on `start_date`, a
         synthetic anchor point (`is_anchor=True`) is added at
         `(x=start_date, y=starting_value)`.
      4. **Session points**: Each session is appended as its OWN point
         (`is_anchor=False`) without merging same-day sessions, carrying
         `session_result`, `game`, and `location`.
      5. **Rightmost anchor**: If the series is empty or its last point's date
         is earlier than `end_date`, a synthetic anchor point (`is_anchor=True`)
         is appended at `(x=end_date, y=running_total)` so the line extends
         horizontally through `end_date`.

    Args:
        user: Target Django `User`, or `None` if no public/logged-in user exists.
        start_date: Optional inclusive lower bound on `GamblingSession.date`.
        end_date: Optional inclusive upper bound on `GamblingSession.date`.
        starting_value: Baseline dollar value at `start_date` (defaults to `0.0`).
        reference_date: Optional "today" override for deterministic testing.

    Returns:
        Dictionary:
        `{"start_date": "YYYY-MM-DD", "end_date": "YYYY-MM-DD",
          "starting_value": float, "points": [...]}`
    """
    today = reference_date or timezone.localdate()
    if isinstance(today, datetime):
        today = today.date()

    effective_end = end_date if end_date is not None else today

    all_sessions = (
        GamblingSession.objects.filter(user=user)
        if user is not None
        else GamblingSession.objects.none()
    )

    if start_date is not None:
        effective_start = start_date
    else:
        earliest_date = all_sessions.aggregate(first_date=Min('date'))['first_date']
        if earliest_date is not None:
            effective_start = min(earliest_date - timedelta(days=1), effective_end)
        else:
            effective_start = effective_end

    starting_decimal = Decimal(str(starting_value)).quantize(Decimal('0.01'))
    running_total = starting_decimal

    chronological_sessions = list(
        all_sessions.filter(
            date__gte=effective_start,
            date__lte=effective_end,
        )
        .order_by('date', 'created_at', 'id')
        .only('date', 'result', 'game', 'location')
    )

    points: list[dict[str, Any]] = []
    start_iso = effective_start.isoformat()
    end_iso = effective_end.isoformat()

    # Leftmost anchor: ensure the curve starts visually at start_date if no session occurred that day.
    has_session_on_start = bool(
        chronological_sessions and chronological_sessions[0].date == effective_start
    )
    if not has_session_on_start:
        points.append(
            {
                'x': start_iso,
                'y': _decimal_to_currency_float(running_total),
                'session_result': None,
                'game': None,
                'location': None,
                'is_anchor': True,
            }
        )

    # Individual session points (same-day sessions remain separate points in recorded order).
    for session in chronological_sessions:
        running_total += session.result
        points.append(
            {
                'x': session.date.isoformat(),
                'y': _decimal_to_currency_float(running_total),
                'session_result': _decimal_to_currency_float(session.result),
                'game': session.game,
                'location': session.location,
                'is_anchor': False,
            }
        )

    # Rightmost anchor: extend horizontally to end_date when no session occurs on end_date.
    if not points or points[-1]['x'] < end_iso:
        points.append(
            {
                'x': end_iso,
                'y': _decimal_to_currency_float(running_total),
                'session_result': None,
                'game': None,
                'location': None,
                'is_anchor': True,
            }
        )

    return {
        'start_date': start_iso,
        'end_date': end_iso,
        'starting_value': _decimal_to_currency_float(starting_decimal),
        'points': points,
    }
