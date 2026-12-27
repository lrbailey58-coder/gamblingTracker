"""Idempotent management command to bootstrap an initial Django superuser.

Render's Free Web Service tier does not provide interactive shell access, so
`build.sh` runs this command on every deploy after migrations. It reads
credentials from environment variables:
  - DJANGO_SUPERUSER_USERNAME (required to create a user)
  - DJANGO_SUPERUSER_PASSWORD (required to create a user)
  - DJANGO_SUPERUSER_EMAIL (optional, defaults to '')

If the superuser already exists—or if the environment variables are not
configured (such as in local development)—the command exits cleanly without
error so repeated deploys never fail.
"""

import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    """Create the initial superuser from environment variables if not present."""

    help = (
        'Idempotently create a Django superuser using DJANGO_SUPERUSER_USERNAME, '
        'DJANGO_SUPERUSER_EMAIL, and DJANGO_SUPERUSER_PASSWORD environment variables.'
    )

    def handle(self, *args, **options) -> None:
        username = os.environ.get('DJANGO_SUPERUSER_USERNAME', '').strip()
        email = os.environ.get('DJANGO_SUPERUSER_EMAIL', '').strip()
        password = os.environ.get('DJANGO_SUPERUSER_PASSWORD', '')

        if not username or not password:
            self.stdout.write(
                'Skipping initial superuser creation: '
                'DJANGO_SUPERUSER_USERNAME and/or DJANGO_SUPERUSER_PASSWORD not set.'
            )
            return

        user_model = get_user_model()
        if user_model.objects.filter(username=username).exists():
            self.stdout.write(
                f"Superuser '{username}' already exists; skipping creation."
            )
            return

        user_model.objects.create_superuser(
            username=username,
            email=email,
            password=password,
        )
        self.stdout.write(
            self.style.SUCCESS(f"Successfully created superuser '{username}'.")
        )
