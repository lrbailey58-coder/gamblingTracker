"""DRF serializers for validating and formatting gambling session and change-batch data."""

from decimal import Decimal

from django.db.models import Sum
from rest_framework import serializers

from tracker.models import DataChangeBatch, GamblingSession


class GamblingSessionSerializer(serializers.ModelSerializer):
    """Serializer for creating, updating, and displaying `GamblingSession` records.

    Date handling:
      - Output is always formatted as `MM/DD/YYYY` for consistent frontend display.
      - Input accepts either ISO format (`YYYY-MM-DD`, e.g., from HTML date
        inputs) or US format (`MM/DD/YYYY`, e.g., from spreadsheets/CSV).
    """

    date = serializers.DateField(
        format='%m/%d/%Y',
        input_formats=['%Y-%m-%d', '%m/%d/%Y'],
    )

    class Meta:
        model = GamblingSession
        fields = ['id', 'date', 'game', 'location', 'result']
        read_only_fields = ['id']


class DataChangeBatchSerializer(serializers.ModelSerializer):
    """Serializer for listing undoable `DataChangeBatch` history entries.

    `created_at` is serialized as an ISO-8601 timestamp string so the frontend
    can format it cleanly in the viewer's local timezone. `change_count` and
    `net_result` read pre-annotated queryset fields when available to avoid N+1
    queries, with a safe fallback when serializing a single model instance.
    """

    change_count = serializers.SerializerMethodField()
    net_result = serializers.SerializerMethodField()

    class Meta:
        model = DataChangeBatch
        fields = ['id', 'created_at', 'description', 'change_count', 'net_result']
        read_only_fields = fields

    def get_change_count(self, obj: DataChangeBatch) -> int:
        annotated = getattr(obj, 'change_count', None)
        if annotated is not None:
            return int(annotated)
        return obj.sessions.count()

    def get_net_result(self, obj: DataChangeBatch) -> float:
        annotated = getattr(obj, 'net_result', None)
        if annotated is not None:
            total = Decimal(annotated)
        else:
            total = obj.sessions.aggregate(total=Sum('result'))['total'] or Decimal('0.00')
        return float(total.quantize(Decimal('0.01')))
