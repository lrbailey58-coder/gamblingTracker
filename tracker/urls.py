"""URL routes for the tracker application (web dashboard and `/api/` endpoints)."""

from django.urls import path

from tracker.views import (
    CSVImportAPIView,
    ChangeHistoryListAPIView,
    ChangeHistoryUndoAPIView,
    CumulativeGraphAPIView,
    DashboardStatsAPIView,
    SessionDetailAPIView,
    SessionListCreateAPIView,
    dashboard_view,
)

urlpatterns = [
    # Main web dashboard (public read-only; write controls shown when authenticated)
    path('', dashboard_view, name='dashboard'),
    # DRF API endpoints
    path('api/sessions/', SessionListCreateAPIView.as_view(), name='session-list-create'),
    path('api/sessions/<int:pk>/', SessionDetailAPIView.as_view(), name='session-detail'),
    path('api/stats/', DashboardStatsAPIView.as_view(), name='dashboard-stats'),
    path('api/graph/', CumulativeGraphAPIView.as_view(), name='cumulative-graph'),
    path('api/import-csv/', CSVImportAPIView.as_view(), name='import-csv'),
    path('api/changes/', ChangeHistoryListAPIView.as_view(), name='change-history-list'),
    path('api/changes/<int:pk>/', ChangeHistoryUndoAPIView.as_view(), name='change-history-undo'),
]
