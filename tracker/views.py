"""DRF API views and web dashboard view for the Gambling Finance Tracker.

Permissions model:
  - Public read-only endpoints (`GET /`, `GET /api/stats/`, `GET /api/graph/`,
    `GET /api/sessions/`) allow unauthenticated access via `AllowAny` and
    resolve the displayed account through `get_target_user(request)` (logged-in
    user or `settings.PUBLIC_DASHBOARD_USERNAME`).
  - All write endpoints (`POST /api/sessions/`, `PUT/PATCH/DELETE /api/sessions/<pk>/`,
    `POST /api/import-csv/`) and undoable change-history endpoints
    (`GET /api/changes/`, `DELETE /api/changes/<pk>/`) strictly require
    `IsAuthenticated`.
"""

import csv
import io
import math
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db import transaction
from django.db.models import Count, Sum
from django.db.models.functions import Coalesce
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from tracker.models import DataChangeBatch, GamblingSession
from tracker.serializers import DataChangeBatchSerializer, GamblingSessionSerializer
from tracker.services import (
    ZERO_AMOUNT,
    calculate_cumulative_graph,
    calculate_dashboard_stats,
    exclude_spending_sessions,
    get_semester_bounds,
    get_target_user,
)

REQUIRED_CSV_HEADERS = ('Date', 'Game', 'Where', 'Result')
MAX_ABS_RESULT = Decimal('99999999.99')
TWO_DECIMAL_PLACES = Decimal('0.01')


def _get_semester_label(reference_date: date) -> str:
    """Return a human-readable semester label such as 'Spring 2026'."""
    if reference_date <= date(reference_date.year, 5, 15):
        term = 'Spring'
    elif reference_date <= date(reference_date.year, 8, 15):
        term = 'Summer'
    else:
        term = 'Fall'
    return f'{term} {reference_date.year}'


def health_check(request: HttpRequest) -> JsonResponse:
    """Return a lightweight HTTP 200 JSON response without querying the database.

    External uptime monitors (e.g., UptimeRobot) ping `/health/` every few
    minutes to keep the Render Free Web Service awake without waking up Neon
    PostgreSQL or consuming Neon's free compute hours.
    """
    return JsonResponse({'status': 'ok'}, status=200)


def dashboard_view(request: HttpRequest) -> HttpResponse:
    """Render the Gambling Finance Tracker dashboard for both public and logged-in viewers.

    Unauthenticated visitors see the public read-only dashboard; authenticated
    users additionally gain access to data-entry forms and change-history undo
    controls.
    """
    today = timezone.localdate()
    semester_start, semester_end = get_semester_bounds(today)

    context = {
        'is_authenticated': request.user.is_authenticated,
        'username': request.user.username if request.user.is_authenticated else '',
        'today_iso': today.isoformat(),
        'year_start_iso': date(today.year, 1, 1).isoformat(),
        'year_end_iso': date(today.year, 12, 31).isoformat(),
        'semester_start_iso': semester_start.isoformat(),
        'semester_end_iso': semester_end.isoformat(),
        'semester_label': _get_semester_label(today),
        'current_year': today.year,
    }
    return render(request, 'tracker/dashboard.html', context)


def _parse_iso_date_param(raw_value: str | None, param_name: str) -> date | None:
    """Parse an optional YYYY-MM-DD query parameter into a `datetime.date`."""
    if raw_value is None or raw_value.strip() == '':
        return None
    try:
        return datetime.strptime(raw_value.strip(), '%Y-%m-%d').date()
    except ValueError as exc:
        raise ValueError(
            f"Invalid '{param_name}' value '{raw_value}'. Expected YYYY-MM-DD format."
        ) from exc


def _parse_float_param(
    raw_value: str | None,
    param_name: str,
    default: float = 0.0,
) -> float:
    """Parse an optional finite float query parameter with validation."""
    if raw_value is None or raw_value.strip() == '':
        return default
    try:
        parsed = float(raw_value.strip())
    except ValueError as exc:
        raise ValueError(
            f"Invalid '{param_name}' value '{raw_value}'. Expected a numeric value."
        ) from exc
    if not math.isfinite(parsed):
        raise ValueError(f"'{param_name}' must be a finite number.")
    return parsed


def _parse_csv_currency(raw_amount: str) -> Decimal:
    """Parse a CSV currency string into a validated 2-decimal-place `Decimal`.

    Strips whitespace, dollar signs (`$`), and thousands commas (`,`). Also
    supports accounting-style negatives wrapped in parentheses such as
    `($125.50)` in addition to standard minus signs (`-$125.50`, `$-125.50`).
    """
    cleaned = raw_amount.strip()
    if not cleaned:
        raise ValueError('Result is required.')

    # Support accounting notation like "($50.00)" -> "-50.00".
    is_parenthesized_negative = cleaned.startswith('(') and cleaned.endswith(')')
    if is_parenthesized_negative:
        cleaned = cleaned[1:-1].strip()

    cleaned = cleaned.replace('$', '').replace(',', '').strip()
    if is_parenthesized_negative and not cleaned.startswith('-'):
        cleaned = f'-{cleaned}'

    try:
        amount = Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValueError(f"Invalid Result amount '{raw_amount}'.") from exc

    if not amount.is_finite():
        raise ValueError(f"Result amount '{raw_amount}' must be a finite number.")

    exponent = amount.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        raise ValueError(
            f"Result amount '{raw_amount}' cannot have more than 2 decimal places."
        )

    quantized = amount.quantize(TWO_DECIMAL_PLACES)
    if abs(quantized) > MAX_ABS_RESULT:
        raise ValueError(
            f"Result amount '{raw_amount}' exceeds the maximum allowed value."
        )

    return quantized


class SessionListCreateAPIView(generics.ListCreateAPIView):
    """List gambling sessions (public read-only) or create a new session (authenticated).

    - `GET`: Uses `AllowAny` and `get_target_user(request)`. Excludes Spending
      transfers so the Recent Sessions list only displays actual gambling sessions.
    - `POST`: Requires `IsAuthenticated`. Wraps the created session in a
      `DataChangeBatch` (`description="Manual entry"`) so it can be undone cleanly.
    """

    serializer_class = GamblingSessionSerializer

    def get_permissions(self):
        if self.request.method in ('GET', 'HEAD', 'OPTIONS'):
            return [AllowAny()]
        return [IsAuthenticated()]

    def get_queryset(self):
        target_user = get_target_user(self.request)
        if target_user is None:
            return GamblingSession.objects.none()
        return exclude_spending_sessions(
            GamblingSession.objects.filter(user=target_user)
        )

    def perform_create(self, serializer: GamblingSessionSerializer) -> None:
        with transaction.atomic():
            batch = DataChangeBatch.objects.create(
                user=self.request.user,
                description='Manual entry',
            )
            serializer.save(user=self.request.user, change_batch=batch)


class SessionDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    """Retrieve, edit (PUT/PATCH), or delete a session owned by the logged-in user."""

    serializer_class = GamblingSessionSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        # Restricting the queryset to the requesting user ensures a 404 is
        # returned if someone attempts to access or modify another user's record.
        return GamblingSession.objects.filter(user=self.request.user)


class DashboardStatsAPIView(APIView):
    """Return All-Time, YTD, Semester-to-Date, and per-location dashboard stats.

    Publicly readable via `AllowAny`; resolves the target account via
    `get_target_user(request)`.
    """

    permission_classes = [AllowAny]

    def get(self, request: Request) -> Response:
        target_user = get_target_user(request)
        stats = calculate_dashboard_stats(target_user)
        return Response(stats, status=status.HTTP_200_OK)


class CumulativeGraphAPIView(APIView):
    """Return chronological running-total profit data points with boundary anchors.

    Publicly readable via `AllowAny`; resolves the target account via
    `get_target_user(request)`. Accepts optional `start_date` (`YYYY-MM-DD`),
    `end_date` (`YYYY-MM-DD`), and `starting_value` (`float`, defaults to `0.0`).
    """

    permission_classes = [AllowAny]

    def get(self, request: Request) -> Response:
        try:
            start_date = _parse_iso_date_param(
                request.query_params.get('start_date'),
                'start_date',
            )
            end_date = _parse_iso_date_param(
                request.query_params.get('end_date'),
                'end_date',
            )
            starting_value = _parse_float_param(
                request.query_params.get('starting_value'),
                'starting_value',
                default=0.0,
            )
        except ValueError as exc:
            return Response(
                {'detail': str(exc)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if start_date and end_date and start_date > end_date:
            return Response(
                {'detail': "'start_date' cannot be later than 'end_date'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        target_user = get_target_user(request)
        graph_payload = calculate_cumulative_graph(
            target_user,
            start_date=start_date,
            end_date=end_date,
            starting_value=starting_value,
        )
        return Response(graph_payload, status=status.HTTP_200_OK)


class CSVImportAPIView(APIView):
    """Bulk-import gambling sessions from an uploaded CSV file inside one undoable batch.

    Expected CSV headers: `Date,Game,Where,Result`
      - `Date`: `MM/DD/YYYY`
      - `Game`: Non-empty string (max 100 chars)
      - `Where`: Non-empty string mapped to `location` (max 100 chars)
      - `Result`: Numeric currency amount; `$` and `,` are stripped automatically

    Valid rows are inserted atomically under a single `DataChangeBatch`
    (`description="CSV import: <filename>"`) so the entire import can be undone
    in one click. Invalid rows are collected and returned with their 1-based
    CSV row numbers.
    """

    parser_classes = [MultiPartParser, FormParser]
    permission_classes = [IsAuthenticated]

    def post(self, request: Request) -> Response:
        uploaded_file = request.FILES.get('file')
        if uploaded_file is None and request.FILES:
            # Fallback to the first uploaded file if a different form field name was used.
            uploaded_file = next(iter(request.FILES.values()))

        if uploaded_file is None:
            return Response(
                {'detail': "No CSV file uploaded. Provide the file under the 'file' field."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            # Decode with 'utf-8-sig' to gracefully strip Excel UTF-8 BOM headers.
            decoded_text = uploaded_file.read().decode('utf-8-sig')
        except UnicodeDecodeError:
            return Response(
                {'detail': 'Uploaded file must be a valid UTF-8 encoded CSV.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        csv_stream = io.StringIO(decoded_text, newline='')
        reader = csv.DictReader(csv_stream)

        if not reader.fieldnames:
            return Response(
                {'detail': 'The uploaded CSV file is empty or missing a header row.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Normalize whitespace around header column names before checking requirements.
        normalized_headers = [header.strip() for header in reader.fieldnames if header]
        reader.fieldnames = [header.strip() if header else '' for header in reader.fieldnames]

        missing_headers = [
            col for col in REQUIRED_CSV_HEADERS if col not in normalized_headers
        ]
        if missing_headers:
            return Response(
                {
                    'detail': (
                        f"Missing required CSV header(s): {', '.join(missing_headers)}. "
                        f"Expected headers: {', '.join(REQUIRED_CSV_HEADERS)}."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        sessions_to_create: list[GamblingSession] = []
        row_errors: list[dict[str, Any]] = []

        # Row 1 is the header row, so data rows begin at row 2.
        for row_number, row in enumerate(reader, start=2):
            raw_date = (row.get('Date') or '').strip()
            raw_game = (row.get('Game') or '').strip()
            raw_location = (row.get('Where') or '').strip()
            raw_result = (row.get('Result') or '').strip()

            # Skip completely blank lines in the CSV.
            if not any((raw_date, raw_game, raw_location, raw_result)):
                continue

            try:
                parsed_date = datetime.strptime(raw_date, '%m/%d/%Y').date()
            except ValueError:
                row_errors.append(
                    {
                        'row': row_number,
                        'error': f"Invalid Date '{raw_date}'. Expected MM/DD/YYYY format.",
                    }
                )
                continue

            if not raw_game:
                row_errors.append({'row': row_number, 'error': 'Game is required.'})
                continue
            if len(raw_game) > 100:
                row_errors.append(
                    {'row': row_number, 'error': 'Game exceeds maximum length of 100 characters.'}
                )
                continue

            if not raw_location:
                row_errors.append({'row': row_number, 'error': 'Where (location) is required.'})
                continue
            if len(raw_location) > 100:
                row_errors.append(
                    {
                        'row': row_number,
                        'error': 'Where (location) exceeds maximum length of 100 characters.',
                    }
                )
                continue

            try:
                parsed_result = _parse_csv_currency(raw_result)
            except ValueError as exc:
                row_errors.append({'row': row_number, 'error': str(exc)})
                continue

            sessions_to_create.append(
                GamblingSession(
                    user=request.user,
                    date=parsed_date,
                    game=raw_game,
                    location=raw_location,
                    result=parsed_result,
                )
            )

        created_batch_id: int | None = None
        if sessions_to_create:
            filename = getattr(uploaded_file, 'name', '') or 'upload.csv'
            batch_description = f'CSV import: {filename}'[:255]
            with transaction.atomic():
                batch = DataChangeBatch.objects.create(
                    user=request.user,
                    description=batch_description,
                )
                for session in sessions_to_create:
                    session.change_batch = batch
                GamblingSession.objects.bulk_create(sessions_to_create)
                created_batch_id = batch.id

        imported_count = len(sessions_to_create)
        response_payload = {
            'batch_id': created_batch_id,
            'imported_count': imported_count,
            'error_count': len(row_errors),
            'errors': row_errors,
        }

        if imported_count > 0:
            response_status = status.HTTP_201_CREATED
        elif row_errors:
            response_status = status.HTTP_400_BAD_REQUEST
        else:
            response_status = status.HTTP_200_OK

        return Response(response_payload, status=response_status)


class ChangeHistoryListAPIView(generics.ListAPIView):
    """List all undoable `DataChangeBatch` records owned by the logged-in user.

    Includes batches containing Spending entries as well as gambling sessions,
    ordered newest first (`-created_at`). Annotates `change_count` and
    `net_result` in SQL for efficient rendering.
    """

    serializer_class = DataChangeBatchSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return (
            DataChangeBatch.objects.filter(user=self.request.user)
            .annotate(
                change_count=Count('sessions'),
                net_result=Coalesce(Sum('sessions__result'), ZERO_AMOUNT),
            )
            .order_by('-created_at')
        )


class ChangeHistoryUndoAPIView(generics.DestroyAPIView):
    """Undo a `DataChangeBatch` owned by the logged-in user by deleting it.

    Because `GamblingSession.change_batch` uses `on_delete=models.CASCADE`,
    deleting the batch atomically removes all sessions created in that batch
    along with the batch history entry itself.
    """

    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return DataChangeBatch.objects.filter(user=self.request.user)
