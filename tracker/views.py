"""DRF API views for managing gambling sessions, analytics, and CSV imports.

Views are kept thin by delegating financial analytics to `tracker.services`
and validation/serialization to `tracker.serializers`. All endpoints inherit
SessionAuthentication and IsAuthenticated from `config.settings.REST_FRAMEWORK`.
"""

import csv
import io
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from tracker.models import GamblingSession
from tracker.serializers import GamblingSessionSerializer
from tracker.services import (
    calculate_cumulative_graph,
    calculate_dashboard_stats,
    get_semester_bounds,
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


@login_required
def dashboard_view(request: HttpRequest) -> HttpResponse:
    """Render the main Gambling Finance Tracker dashboard for authenticated users.

    Supplies current calendar-year and semester date bounds so quick-filter
    buttons on the frontend align exactly with `tracker.services` analytics.
    """
    today = timezone.localdate()
    semester_start, semester_end = get_semester_bounds(today)

    context = {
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
    """List the logged-in user's gambling sessions or create a new session."""

    serializer_class = GamblingSessionSerializer

    def get_queryset(self):
        return GamblingSession.objects.filter(user=self.request.user)

    def perform_create(self, serializer: GamblingSessionSerializer) -> None:
        serializer.save(user=self.request.user)


class SessionDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    """Retrieve, edit (PUT/PATCH), or delete a session owned by the logged-in user."""

    serializer_class = GamblingSessionSerializer

    def get_queryset(self):
        # Restricting the queryset to the requesting user ensures a 404 is
        # returned if someone attempts to access or modify another user's record.
        return GamblingSession.objects.filter(user=self.request.user)


class DashboardStatsAPIView(APIView):
    """Return All-Time, YTD, Semester-to-Date, and per-location dashboard stats."""

    def get(self, request: Request) -> Response:
        stats = calculate_dashboard_stats(request.user)
        return Response(stats, status=status.HTTP_200_OK)


class CumulativeGraphAPIView(APIView):
    """Return chronological running-total profit data points for graphing.

    Accepts optional `start_date` and `end_date` query parameters in
    `YYYY-MM-DD` format.
    """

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

        graph_points = calculate_cumulative_graph(
            request.user,
            start_date=start_date,
            end_date=end_date,
        )
        return Response(graph_points, status=status.HTTP_200_OK)


class CSVImportAPIView(APIView):
    """Bulk-import gambling sessions from an uploaded CSV file.

    Expected CSV headers: `Date,Game,Where,Result`
      - `Date`: `MM/DD/YYYY`
      - `Game`: Non-empty string (max 100 chars)
      - `Where`: Non-empty string mapped to `location` (max 100 chars)
      - `Result`: Numeric currency amount; `$` and `,` are stripped automatically

    Valid rows are inserted in bulk for `request.user` via `bulk_create`, while
    invalid rows are collected and returned in the JSON summary with their
    1-based CSV row numbers.
    """

    parser_classes = [MultiPartParser, FormParser]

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

        if sessions_to_create:
            GamblingSession.objects.bulk_create(sessions_to_create)

        imported_count = len(sessions_to_create)
        response_payload = {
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
