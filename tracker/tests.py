"""Unit and API integration tests for the Gambling Finance Tracker backend."""

from datetime import date
from decimal import Decimal
import importlib
import io
import os
from unittest import mock

from django.apps import apps
from django.conf import settings
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from tracker.models import DataChangeBatch, GamblingSession
from tracker.services import (
    calculate_cumulative_graph,
    calculate_dashboard_stats,
    get_semester_bounds,
    is_spending_session,
)


class SemesterBoundsTests(TestCase):
    """Verify exact Spring, Summer, and Fall semester date boundaries."""

    def test_spring_semester_boundaries(self):
        self.assertEqual(
            get_semester_bounds(date(2026, 1, 1)),
            (date(2026, 1, 1), date(2026, 5, 15)),
        )
        self.assertEqual(
            get_semester_bounds(date(2026, 3, 20)),
            (date(2026, 1, 1), date(2026, 5, 15)),
        )
        self.assertEqual(
            get_semester_bounds(date(2026, 5, 15)),
            (date(2026, 1, 1), date(2026, 5, 15)),
        )

    def test_summer_semester_boundaries(self):
        self.assertEqual(
            get_semester_bounds(date(2026, 5, 16)),
            (date(2026, 5, 16), date(2026, 8, 15)),
        )
        self.assertEqual(
            get_semester_bounds(date(2026, 7, 4)),
            (date(2026, 5, 16), date(2026, 8, 15)),
        )
        self.assertEqual(
            get_semester_bounds(date(2026, 8, 15)),
            (date(2026, 5, 16), date(2026, 8, 15)),
        )

    def test_fall_semester_boundaries(self):
        self.assertEqual(
            get_semester_bounds(date(2026, 8, 16)),
            (date(2026, 8, 16), date(2026, 12, 31)),
        )
        self.assertEqual(
            get_semester_bounds(date(2026, 10, 31)),
            (date(2026, 8, 16), date(2026, 12, 31)),
        )
        self.assertEqual(
            get_semester_bounds(date(2026, 12, 31)),
            (date(2026, 8, 16), date(2026, 12, 31)),
        )


class SpendingRuleAndBatchModelTests(TestCase):
    """Verify Spending classification and DataChangeBatch cascade undo behavior."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username='modeluser', password='password123')

    def test_is_spending_requires_both_game_and_location(self):
        spending = GamblingSession(
            user=self.user,
            date=date(2026, 5, 1),
            game='  SpEnDiNg ',
            location=' spending',
            result=Decimal('-100.00'),
        )
        game_only = GamblingSession(
            user=self.user,
            date=date(2026, 5, 1),
            game='Spending',
            location='Bank',
            result=Decimal('-50.00'),
        )
        location_only = GamblingSession(
            user=self.user,
            date=date(2026, 5, 1),
            game='Poker',
            location='Spending',
            result=Decimal('50.00'),
        )

        self.assertTrue(spending.is_spending)
        self.assertTrue(is_spending_session(spending))
        self.assertFalse(game_only.is_spending)
        self.assertFalse(is_spending_session(game_only))
        self.assertFalse(location_only.is_spending)
        self.assertFalse(is_spending_session(location_only))

    def test_deleting_batch_cascades_to_sessions(self):
        batch = DataChangeBatch.objects.create(user=self.user, description='CSV import: test.csv')
        GamblingSession.objects.create(
            user=self.user,
            change_batch=batch,
            date=date(2026, 5, 1),
            game='Poker',
            location='Casino',
            result=Decimal('50.00'),
        )
        GamblingSession.objects.create(
            user=self.user,
            change_batch=batch,
            date=date(2026, 5, 2),
            game='Spending',
            location='Spending',
            result=Decimal('-25.00'),
        )

        self.assertEqual(GamblingSession.objects.filter(user=self.user).count(), 2)
        batch.delete()
        self.assertEqual(GamblingSession.objects.filter(user=self.user).count(), 0)

    def test_data_migration_backfill_groups_unbatched_sessions_per_user(self):
        migration_mod = importlib.import_module(
            'tracker.migrations.0003_backfill_initial_change_batches'
        )
        GamblingSession.objects.create(
            user=self.user,
            change_batch=None,
            date=date(2026, 1, 1),
            game='Poker',
            location='Home',
            result=Decimal('25.00'),
        )
        GamblingSession.objects.create(
            user=self.user,
            change_batch=None,
            date=date(2026, 1, 2),
            game='Slots',
            location='Casino',
            result=Decimal('-10.00'),
        )

        migration_mod.backfill_initial_change_batches(apps, None)

        batches = DataChangeBatch.objects.filter(
            user=self.user,
            description='Initial existing data',
        )
        self.assertEqual(batches.count(), 1)
        self.assertEqual(batches.first().sessions.count(), 2)


class AnalyticsServiceTests(TestCase):
    """Verify dashboard stats (with Spending rules) and graph anchor math."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username='alice', password='password123')
        cls.other_user = User.objects.create_user(username='bob', password='password123')

    def test_dashboard_stats_none_user(self):
        stats = calculate_dashboard_stats(None, reference_date=date(2026, 9, 1))
        self.assertEqual(
            stats,
            {
                'totals': {
                    'all_time_net': 0.0,
                    'ytd_net': 0.0,
                    'semester_net': 0.0,
                    'total_gambling_sessions': 0,
                    'session_count': 0,
                    'win_percentage': 0.0,
                },
                'location_stats': [],
                'first_session_date': None,
                'today_date': '2026-09-01',
            },
        )

    def test_dashboard_stats_spending_rules_and_zero_result_handling(self):
        # Prior year Spending transfer (earliest overall date -> affects All-Time net & first_session_date)
        GamblingSession.objects.create(
            user=self.user,
            date=date(2025, 10, 1),
            game='Spending',
            location='Spending',
            result=Decimal('-20.00'),
        )
        # Prior year gambling win (All-Time only)
        GamblingSession.objects.create(
            user=self.user,
            date=date(2025, 11, 10),
            game='Poker',
            location='Home Game',
            result=Decimal('100.00'),
        )
        # Current year, Spring semester - loss
        GamblingSession.objects.create(
            user=self.user,
            date=date(2026, 2, 15),
            game='Blackjack',
            location='Casino',
            result=Decimal('-50.00'),
        )
        # Current year, Fall semester - winning session
        GamblingSession.objects.create(
            user=self.user,
            date=date(2026, 9, 1),
            game='Poker',
            location='Home Game',
            result=Decimal('75.50'),
        )
        # Current year, Fall semester - break-even ($0.00) session (NOT a win)
        GamblingSession.objects.create(
            user=self.user,
            date=date(2026, 10, 5),
            game='Scratchoff',
            location='Casino',
            result=Decimal('0.00'),
        )
        # Current year, Fall semester - Spending transfer (mixed case + whitespace)
        # Included in Net Totals; EXCLUDED from Win %, total_gambling_sessions, and location_stats
        GamblingSession.objects.create(
            user=self.user,
            date=date(2026, 10, 10),
            game='  spending ',
            location=' SPENDING ',
            result=Decimal('-30.00'),
        )
        # Another user's session (must be excluded)
        GamblingSession.objects.create(
            user=self.other_user,
            date=date(2026, 10, 5),
            game='Poker',
            location='Home Game',
            result=Decimal('999.00'),
        )

        stats = calculate_dashboard_stats(self.user, reference_date=date(2026, 10, 20))

        # Net Totals INCLUDE Spending (-20 + 100 - 50 + 75.5 + 0 - 30 = 75.5)
        # YTD INCLUDES Spending (-50 + 75.5 + 0 - 30 = -4.5)
        # Semester INCLUDES Spending (75.5 + 0 - 30 = 45.5)
        # Gambling sessions EXCLUDE Spending (4 total: 2 wins, 1 loss, 1 break-even => 50.0%)
        self.assertEqual(
            stats['totals'],
            {
                'all_time_net': 75.5,
                'ytd_net': -4.5,
                'semester_net': 45.5,
                'total_gambling_sessions': 4,
                'session_count': 4,
                'win_percentage': 50.0,
            },
        )
        self.assertEqual(stats['first_session_date'], '2025-10-01')
        self.assertEqual(stats['today_date'], '2026-10-20')

        # location_stats MUST NOT include a 'Spending' row
        self.assertEqual(
            stats['location_stats'],
            [
                {
                    'location': 'Casino',
                    'all_time_net': -50.0,
                    'ytd_net': -50.0,
                    'semester_net': 0.0,
                    'session_count': 2,
                    'win_percentage': 0.0,
                },
                {
                    'location': 'Home Game',
                    'all_time_net': 175.5,
                    'ytd_net': 75.5,
                    'semester_net': 75.5,
                    'session_count': 2,
                    'win_percentage': 100.0,
                },
            ],
        )

    def test_cumulative_graph_all_time_anchors_spending_and_same_day_points(self):
        # Two sessions on the same day + one Spending entry later
        GamblingSession.objects.create(
            user=self.user,
            date=date(2026, 1, 10),
            game='Poker',
            location='Home Game',
            result=Decimal('100.00'),
        )
        GamblingSession.objects.create(
            user=self.user,
            date=date(2026, 1, 10),
            game='Blackjack',
            location='Casino',
            result=Decimal('-25.00'),
        )
        GamblingSession.objects.create(
            user=self.user,
            date=date(2026, 2, 1),
            game='Spending',
            location='Spending',
            result=Decimal('-40.00'),
        )

        graph = calculate_cumulative_graph(
            self.user,
            reference_date=date(2026, 3, 15),
        )

        # All Time starts at earliest - 1 day (2026-01-09) and ends at today (2026-03-15)
        self.assertEqual(graph['start_date'], '2026-01-09')
        self.assertEqual(graph['end_date'], '2026-03-15')
        self.assertEqual(graph['starting_value'], 0.0)
        self.assertEqual(
            graph['points'],
            [
                {
                    'x': '2026-01-09',
                    'y': 0.0,
                    'session_result': None,
                    'game': None,
                    'location': None,
                    'is_anchor': True,
                },
                {
                    'x': '2026-01-10',
                    'y': 100.0,
                    'session_result': 100.0,
                    'game': 'Poker',
                    'location': 'Home Game',
                    'is_anchor': False,
                },
                {
                    'x': '2026-01-10',
                    'y': 75.0,
                    'session_result': -25.0,
                    'game': 'Blackjack',
                    'location': 'Casino',
                    'is_anchor': False,
                },
                {
                    'x': '2026-02-01',
                    'y': 35.0,
                    'session_result': -40.0,
                    'game': 'Spending',
                    'location': 'Spending',
                    'is_anchor': False,
                },
                {
                    'x': '2026-03-15',
                    'y': 35.0,
                    'session_result': None,
                    'game': None,
                    'location': None,
                    'is_anchor': True,
                },
            ],
        )

    def test_cumulative_graph_custom_range_reset_and_boundary_sessions(self):
        # Prior session before range should NOT affect starting_value
        GamblingSession.objects.create(
            user=self.user,
            date=date(2026, 1, 1),
            game='Poker',
            location='Home',
            result=Decimal('500.00'),
        )
        # Session directly ON start_date and session directly ON end_date -> NO synthetic anchors
        GamblingSession.objects.create(
            user=self.user,
            date=date(2026, 2, 1),
            game='Poker',
            location='Casino',
            result=Decimal('50.00'),
        )
        GamblingSession.objects.create(
            user=self.user,
            date=date(2026, 2, 10),
            game='Slots',
            location='Casino',
            result=Decimal('-20.00'),
        )

        graph = calculate_cumulative_graph(
            self.user,
            start_date=date(2026, 2, 1),
            end_date=date(2026, 2, 10),
            starting_value=100.0,
        )

        self.assertEqual(graph['start_date'], '2026-02-01')
        self.assertEqual(graph['end_date'], '2026-02-10')
        self.assertEqual(graph['starting_value'], 100.0)
        self.assertEqual(
            graph['points'],
            [
                {
                    'x': '2026-02-01',
                    'y': 150.0,
                    'session_result': 50.0,
                    'game': 'Poker',
                    'location': 'Casino',
                    'is_anchor': False,
                },
                {
                    'x': '2026-02-10',
                    'y': 130.0,
                    'session_result': -20.0,
                    'game': 'Slots',
                    'location': 'Casino',
                    'is_anchor': False,
                },
            ],
        )

    def test_cumulative_graph_empty_range_produces_flat_anchor_line(self):
        graph = calculate_cumulative_graph(
            self.user,
            start_date=date(2026, 4, 1),
            end_date=date(2026, 4, 30),
            starting_value=250.0,
        )
        self.assertEqual(
            graph['points'],
            [
                {
                    'x': '2026-04-01',
                    'y': 250.0,
                    'session_result': None,
                    'game': None,
                    'location': None,
                    'is_anchor': True,
                },
                {
                    'x': '2026-04-30',
                    'y': 250.0,
                    'session_result': None,
                    'game': None,
                    'location': None,
                    'is_anchor': True,
                },
            ],
        )


class TrackerAPITests(APITestCase):
    """Integration tests for public read-only API, auth writes, CSV import, and undo history."""

    @classmethod
    def setUpTestData(cls):
        cls.public_user = User.objects.create_user(
            username=settings.PUBLIC_DASHBOARD_USERNAME,
            password='password123',
        )
        cls.other_user = User.objects.create_user(
            username='player2',
            password='password123',
        )

    def test_auth_urls_are_wired(self):
        self.assertEqual(reverse('login'), '/accounts/login/')
        self.assertEqual(reverse('logout'), '/accounts/logout/')

    def test_public_read_endpoints_allow_anonymous_and_resolve_public_user(self):
        GamblingSession.objects.create(
            user=self.public_user,
            date=date(2026, 3, 1),
            game='Poker',
            location='Bellagio',
            result=Decimal('200.00'),
        )
        GamblingSession.objects.create(
            user=self.public_user,
            date=date(2026, 3, 2),
            game='Spending',
            location='Spending',
            result=Decimal('-50.00'),
        )

        # GET /api/stats/ is public and reflects public user's data (Spending included in net, excluded from wins/locations)
        stats_resp = self.client.get(reverse('dashboard-stats'))
        self.assertEqual(stats_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(stats_resp.data['totals']['all_time_net'], 150.0)
        self.assertEqual(stats_resp.data['totals']['total_gambling_sessions'], 1)
        self.assertEqual(len(stats_resp.data['location_stats']), 1)

        # GET /api/graph/ is public and includes Spending
        graph_resp = self.client.get(
            reverse('cumulative-graph'),
            {'start_date': '2026-03-01', 'end_date': '2026-03-02', 'starting_value': '10'},
        )
        self.assertEqual(graph_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(graph_resp.data['starting_value'], 10.0)
        self.assertEqual(len(graph_resp.data['points']), 2)
        self.assertEqual(graph_resp.data['points'][-1]['y'], 160.0)

        # GET /api/sessions/ is public and EXCLUDES Spending rows
        sessions_resp = self.client.get(reverse('session-list-create'))
        self.assertEqual(sessions_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(sessions_resp.data), 1)
        self.assertEqual(sessions_resp.data[0]['game'], 'Poker')

    def test_write_and_history_endpoints_require_authentication(self):
        post_session = self.client.post(
            reverse('session-list-create'),
            {'date': '2026-04-01', 'game': 'Poker', 'location': 'Home', 'result': '50.00'},
            format='json',
        )
        self.assertEqual(post_session.status_code, status.HTTP_403_FORBIDDEN)

        import_resp = self.client.post(reverse('import-csv'))
        self.assertEqual(import_resp.status_code, status.HTTP_403_FORBIDDEN)

        changes_list = self.client.get(reverse('change-history-list'))
        self.assertEqual(changes_list.status_code, status.HTTP_403_FORBIDDEN)

        changes_undo = self.client.delete(reverse('change-history-undo', args=[1]))
        self.assertEqual(changes_undo.status_code, status.HTTP_403_FORBIDDEN)

    def test_manual_session_creates_batch_and_can_be_undone(self):
        self.client.force_login(self.public_user)

        # Create using ISO date format (YYYY-MM-DD)
        create_iso = self.client.post(
            reverse('session-list-create'),
            {
                'date': '2026-04-01',
                'game': 'Poker',
                'location': 'Bellagio',
                'result': '150.00',
            },
            format='json',
        )
        self.assertEqual(create_iso.status_code, status.HTTP_201_CREATED)
        self.assertEqual(create_iso.data['date'], '04/01/2026')
        session_id = create_iso.data['id']

        session_obj = GamblingSession.objects.get(pk=session_id)
        self.assertIsNotNone(session_obj.change_batch)
        self.assertEqual(session_obj.change_batch.description, 'Manual entry')
        batch_id = session_obj.change_batch.id

        # Create a Spending session manually -> hidden from /api/sessions/, visible in /api/changes/
        spending_resp = self.client.post(
            reverse('session-list-create'),
            {
                'date': '04/05/2026',
                'game': 'Spending',
                'location': 'Spending',
                'result': '-40.00',
            },
            format='json',
        )
        self.assertEqual(spending_resp.status_code, status.HTTP_201_CREATED)

        list_resp = self.client.get(reverse('session-list-create'))
        self.assertEqual(len(list_resp.data), 1)
        self.assertEqual(list_resp.data[0]['game'], 'Poker')

        # Change history includes BOTH manual entries (including Spending)
        history_resp = self.client.get(reverse('change-history-list'))
        self.assertEqual(history_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(history_resp.data), 2)
        self.assertEqual(history_resp.data[0]['change_count'], 1)
        self.assertEqual(history_resp.data[0]['net_result'], -40.0)

        # Another user cannot undo public_user's batch
        self.client.force_login(self.other_user)
        forbidden_undo = self.client.delete(reverse('change-history-undo', args=[batch_id]))
        self.assertEqual(forbidden_undo.status_code, status.HTTP_404_NOT_FOUND)

        # Owner can undo the batch, deleting the batch and its linked session
        self.client.force_login(self.public_user)
        undo_resp = self.client.delete(reverse('change-history-undo', args=[batch_id]))
        self.assertEqual(undo_resp.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(DataChangeBatch.objects.filter(pk=batch_id).exists())
        self.assertFalse(GamblingSession.objects.filter(pk=session_id).exists())

    def test_graph_validation_errors(self):
        bad_date = self.client.get(
            reverse('cumulative-graph'),
            {'start_date': '01/01/2026'},
        )
        self.assertEqual(bad_date.status_code, status.HTTP_400_BAD_REQUEST)

        bad_starting_val = self.client.get(
            reverse('cumulative-graph'),
            {'starting_value': 'not-a-number'},
        )
        self.assertEqual(bad_starting_val.status_code, status.HTTP_400_BAD_REQUEST)

        nan_starting_val = self.client.get(
            reverse('cumulative-graph'),
            {'starting_value': 'NaN'},
        )
        self.assertEqual(nan_starting_val.status_code, status.HTTP_400_BAD_REQUEST)

        inverted_range = self.client.get(
            reverse('cumulative-graph'),
            {'start_date': '2026-05-10', 'end_date': '2026-05-01'},
        )
        self.assertEqual(inverted_range.status_code, status.HTTP_400_BAD_REQUEST)

    def test_csv_import_wraps_in_single_undoable_batch_and_reports_errors(self):
        self.client.force_login(self.public_user)

        csv_content = (
            '\ufeffDate,Game,Where,Result\n'
            '01/15/2026,Poker,Bellagio,"$1,250.50"\n'
            '02/01/2026,Scratchoff,Gas Station,-$40.00\n'
            '02/10/2026,Spending,Spending,($100.00)\n'
            'not-a-date,Poker,Home,$50\n'
            '03/01/2026,Blackjack,Casino,not-a-number\n'
            ',,,\n'
        ).encode('utf-8')

        upload = SimpleUploadedFile('sessions.csv', csv_content, content_type='text/csv')
        response = self.client.post(reverse('import-csv'), {'file': upload})

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['imported_count'], 3)
        self.assertEqual(response.data['error_count'], 2)
        self.assertEqual(len(response.data['errors']), 2)
        self.assertEqual(response.data['errors'][0]['row'], 5)
        self.assertEqual(response.data['errors'][1]['row'], 6)

        batch_id = response.data['batch_id']
        batch = DataChangeBatch.objects.get(pk=batch_id)
        self.assertEqual(batch.description, 'CSV import: sessions.csv')
        self.assertEqual(batch.sessions.count(), 3)

        # Verify history endpoint summarizes all 3 rows together (1250.50 - 40 - 100 = 1110.50)
        history_resp = self.client.get(reverse('change-history-list'))
        self.assertEqual(history_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(history_resp.data[0]['description'], 'CSV import: sessions.csv')
        self.assertEqual(history_resp.data[0]['change_count'], 3)
        self.assertEqual(history_resp.data[0]['net_result'], 1110.5)

        # Undoing the CSV batch deletes all 3 imported sessions atomically
        undo_resp = self.client.delete(reverse('change-history-undo', args=[batch_id]))
        self.assertEqual(undo_resp.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(GamblingSession.objects.filter(user=self.public_user).count(), 0)

    def test_csv_import_missing_headers_returns_400(self):
        self.client.force_login(self.public_user)
        bad_csv = b'Date,Game,Result\n01/01/2026,Poker,$10\n'
        upload = SimpleUploadedFile('bad.csv', bad_csv, content_type='text/csv')
        response = self.client.post(reverse('import-csv'), {'file': upload})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Where', response.data['detail'])


@override_settings(
    STORAGES={
        'default': {
            'BACKEND': 'django.core.files.storage.FileSystemStorage',
        },
        'staticfiles': {
            'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage',
        },
    }
)
class FrontendViewsTests(TestCase):
    """Verify public dashboard rendering, login page rendering, and authenticated context."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username='dashboarduser', password='password123')

    def test_dashboard_renders_publicly_for_anonymous_user(self):
        self.assertEqual(reverse('dashboard'), '/')
        response = self.client.get(reverse('dashboard'))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTemplateUsed(response, 'tracker/dashboard.html')
        self.assertFalse(response.context['is_authenticated'])
        self.assertContains(response, 'data-authenticated="false"')
        self.assertContains(response, 'href="/accounts/login/"')
        self.assertContains(response, 'chartjs-adapter-date-fns')
        self.assertContains(response, 'id="graph-starting-value"')
        self.assertContains(response, 'id="toggle-sessions-btn"')
        # Logged-in only sections must NOT be rendered for anonymous visitors
        self.assertNotContains(response, 'id="manual-session-form"')
        self.assertNotContains(response, 'id="csv-upload-form"')
        self.assertNotContains(response, 'id="change-history-tbody"')
        self.assertNotContains(response, 'action="/accounts/logout/"')

    def test_login_page_renders_custom_template(self):
        response = self.client.get(reverse('login'))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTemplateUsed(response, 'registration/login.html')
        self.assertContains(response, "<title>Login | Linwood's Gambling Tracker</title>")
        self.assertContains(response, "Linwood's Gambling Tracker")
        self.assertContains(response, 'href="/"')
        self.assertContains(response, 'Back to Dashboard')
        self.assertContains(response, 'csrfmiddlewaretoken')

    def test_dashboard_renders_for_authenticated_user(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('dashboard'))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTemplateUsed(response, 'tracker/dashboard.html')
        self.assertTrue(response.context['is_authenticated'])
        self.assertEqual(response.context['username'], 'dashboarduser')
        self.assertContains(response, "<title>Linwood's Gambling Tracker</title>")
        self.assertContains(response, "<span>Linwood's Gambling Tracker</span>")
        self.assertContains(response, 'data-authenticated="true"')
        self.assertContains(response, 'Logged in as')
        self.assertContains(response, 'dashboarduser')
        self.assertContains(response, '/static/tracker/dashboard.js')
        self.assertContains(response, 'action="/accounts/logout/"')
        self.assertContains(response, 'csrfmiddlewaretoken')
        self.assertContains(response, 'id="manual-session-form"')
        self.assertContains(response, 'id="csv-upload-form"')
        self.assertContains(response, 'id="change-history-tbody"')

        # Verify exact visual section ordering
        html = response.content.decode('utf-8')
        section_order = [
            'aria-label="Financial Summary"',
            'aria-label="Cumulative Profit Graph"',
            'aria-label="Statistics by Location"',
            'aria-label="Recent Sessions"',
            'aria-label="Data Entry"',
            'aria-label="Data Change History"',
        ]
        positions = [html.index(marker) for marker in section_order]
        self.assertEqual(positions, sorted(positions))


class DeploymentReadinessTests(TestCase):
    """Verify production health check and idempotent superuser bootstrap command."""

    def test_health_check_returns_ok_without_database_queries(self):
        self.assertEqual(reverse('health-check'), '/health/')
        with self.assertNumQueries(0):
            response = self.client.get(reverse('health-check'))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json(), {'status': 'ok'})

    def test_create_initial_superuser_skips_when_env_vars_unset(self):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {}, clear=True):
            call_command('create_initial_superuser', stdout=out)
        self.assertIn('Skipping', out.getvalue())
        self.assertEqual(User.objects.count(), 0)

    def test_create_initial_superuser_creates_once_and_is_idempotent(self):
        env_vars = {
            'DJANGO_SUPERUSER_USERNAME': 'renderadmin',
            'DJANGO_SUPERUSER_EMAIL': 'admin@example.com',
            'DJANGO_SUPERUSER_PASSWORD': 'strong-test-password-123!',
        }

        first_out = io.StringIO()
        with mock.patch.dict(os.environ, env_vars, clear=False):
            call_command('create_initial_superuser', stdout=first_out)

        self.assertIn('Successfully created superuser', first_out.getvalue())
        created_user = User.objects.get(username='renderadmin')
        self.assertTrue(created_user.is_superuser)
        self.assertTrue(created_user.is_staff)
        self.assertEqual(created_user.email, 'admin@example.com')
        self.assertTrue(created_user.check_password('strong-test-password-123!'))

        # Running a second time must exit cleanly without error or duplicate creation.
        second_out = io.StringIO()
        with mock.patch.dict(os.environ, env_vars, clear=False):
            call_command('create_initial_superuser', stdout=second_out)

        self.assertIn('already exists', second_out.getvalue())
        self.assertEqual(User.objects.filter(username='renderadmin').count(), 1)
