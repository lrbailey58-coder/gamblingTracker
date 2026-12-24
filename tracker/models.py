"""Database models for the Gambling Finance Tracker application."""

from django.contrib.auth.models import User
from django.db import models


class GamblingSession(models.Model):
    """Represents a single gambling or bankroll transaction logged by a user.

    Each record stores the net monetary outcome (`result`) for a session:
    positive values indicate profit, negative values indicate a loss, and
    zero indicates a break-even session.
    """

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='gambling_sessions',
        help_text='The user who owns this gambling session.',
    )
    date = models.DateField(
        help_text='Calendar date on which the gambling session took place.',
    )
    game = models.CharField(
        max_length=100,
        help_text='Type of game or transaction (e.g., Poker, Scratchoff, Transfer to Spending Money).',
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

    def __str__(self) -> str:
        formatted_date = self.date.strftime('%m/%d/%Y')
        return f'{formatted_date} | {self.game} @ {self.location}: {self.result:+.2f}'
