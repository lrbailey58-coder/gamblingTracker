"""DRF serializers for validating and formatting gambling session data."""

from rest_framework import serializers

from tracker.models import GamblingSession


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
