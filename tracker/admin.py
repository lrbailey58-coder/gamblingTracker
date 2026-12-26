"""Django admin registrations for the tracker application."""

from django.contrib import admin

from tracker.models import DataChangeBatch, GamblingSession


@admin.register(DataChangeBatch)
class DataChangeBatchAdmin(admin.ModelAdmin):
    """Admin configuration for viewing and undoing data-change batches."""

    list_display = ('id', 'user', 'description', 'created_at')
    list_filter = ('user', 'created_at')
    search_fields = ('description', 'user__username')
    ordering = ('-created_at',)


@admin.register(GamblingSession)
class GamblingSessionAdmin(admin.ModelAdmin):
    """Admin configuration for inspecting and managing gambling sessions."""

    list_display = ('date', 'user', 'game', 'location', 'result', 'change_batch', 'created_at')
    list_filter = ('user', 'location', 'game', 'date')
    search_fields = ('game', 'location', 'user__username')
    ordering = ('-date', '-created_at')
    date_hierarchy = 'date'
