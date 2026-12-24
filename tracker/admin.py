"""Django admin registrations for the tracker application."""

from django.contrib import admin

from tracker.models import GamblingSession


@admin.register(GamblingSession)
class GamblingSessionAdmin(admin.ModelAdmin):
    """Admin configuration for inspecting and managing gambling sessions."""

    list_display = ('date', 'user', 'game', 'location', 'result', 'created_at')
    list_filter = ('user', 'location', 'game', 'date')
    search_fields = ('game', 'location', 'user__username')
    ordering = ('-date', '-created_at')
    date_hierarchy = 'date'
