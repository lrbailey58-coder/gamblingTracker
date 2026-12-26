"""Database models for the Gambling Finance Tracker application."""

from django.contrib.auth.models import User
from django.db import models


class DataChangeBatch(models.Model):
    """Groups one or more `GamblingSession` writes into an atomic undoable batch.

    Every manual entry, CSV bulk import, or initial backfill creates a
    `DataChangeBatch` record linked to its child `GamblingSession` rows via
    `on_delete=models.CASCADE`. Deleting a batch cleanly and atomically undoes
    all sessions created in that operation without leaving orphaned records.
    """

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='change_batches',
        help_text='The user who performed this data change.',
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        help_text='Timestamp when this batch was recorded.',
    )
    description = models.CharField(
        max_length=255,
        blank=True,
        default='',
        help_text='Human-readable summary (e.g., "Manual entry", "CSV import: file.csv").',
    )

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Data Change Batch'
        verbose_name_plural = 'Data Change Batches'

    def __str__(self) -> str:
        timestamp = self.created_at.strftime('%m/%d/%Y %I:%M %p') if self.created_at else 'unsaved'
        label = self.description or 'Data change'
        return f'{self.user.username} | {label} ({timestamp})'


class GamblingSession(models.Model):
    """Represents a single gambling or bankroll transaction logged by a user.

    Each record stores the net monetary outcome (`result`) for a session:
    positive values indicate profit, negative values indicate a loss, and
    zero indicates a break-even session.

    Spending rule:
      A session is classified as a Spending transfer (bankroll withdrawal/transfer
      rather than a gambling session) if and only if BOTH `game` and `location`
      equal `"Spending"` (case-insensitive, ignoring surrounding whitespace).
    """

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='gambling_sessions',
        help_text='The user who owns this gambling session.',
    )
    change_batch = models.ForeignKey(
        DataChangeBatch,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='sessions',
        help_text='The undoable DataChangeBatch that created this session.',
    )
    date = models.DateField(
        help_text='Calendar date on which the gambling session took place.',
    )
    game = models.CharField(
        max_length=100,
        help_text='Type of game or transaction (e.g., Poker, Scratchoff, Spending).',
    )
    location = models.CharField(
        max_length=100,
        help_text='Venue, platform, or place where the session occurred.',
    )
    result = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        help_text='Net profit or loss in dollars (positive for profit, negative for loss).',
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        help_text='Timestamp when the record was created in the database.',
    )

    class Meta:
        ordering = ['-date', '-created_at']
        verbose_name = 'Gambling Session'
        verbose_name_plural = 'Gambling Sessions'

    @property
    def is_spending(self) -> bool:
        """Return True when both `game` and `location` are 'Spending' (case-insensitive)."""
        return (
            self.game.strip().lower() == 'spending'
            and self.location.strip().lower() == 'spending'
        )

    def __str__(self) -> str:
        formatted_date = self.date.strftime('%m/%d/%Y')
        return f'{formatted_date} | {self.game} @ {self.location}: {self.result:+.2f}'
