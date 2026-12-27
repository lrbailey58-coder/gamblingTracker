"""Root URL configuration for the Gambling Finance Tracker project."""

from django.contrib import admin
from django.urls import include, path

from tracker.views import health_check

urlpatterns = [
    path('health/', health_check, name='health-check'),
    path('admin/', admin.site.urls),
    path('accounts/', include('django.contrib.auth.urls')),
    path('', include('tracker.urls')),
]
