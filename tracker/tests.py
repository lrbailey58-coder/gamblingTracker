"""Unit and API integration tests for the Gambling Finance Tracker backend."""

from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from tracker.models import GamblingSession
from tracker.services import (
    calculate_cumulative_graph,
    calculate_dashboard_stats,
    get_semester_bounds,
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


class AnalyticsServiceTests(TestCase):
    """Verify dashboard analytics and cumulative profit graph calculations."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username='alice', password='password123')
        cls.other_user = User.objects.create_user(username='bob', password='password123')

    def test_dashboard_stats_empty(self):
        stats = calculate_dashboard_stats(self.user, reference_date=date(2026, 9, 1))
        self.assertEqual(
            stats['totals'],
            {
                'all_time_net': 0.0,
                'ytd_net': 0.0,
                'semester_net': 0.0,
                'session_count': 0,
                'win_percentage': 0.0,
            },
        )
        self.assertEqual(stats['location_stats'], [])

    def test_dashboard_stats_calculations_and_zero_result_handling(self):
        # Prior year session (All-Time only)
        GamblingSession.objects.create(
            user=self.user,
            date=date(2025, 11, 10),
            game='Poker',
            location='Home Game',
            result=Decimal('100.00'),
        )
        # Current year, Spring semester (All-Time + YTD, not Fall semester)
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
        # Another user's session (must be excluded)
        GamblingSession.objects.create(
            user=self.other_user,
            date=date(2026, 10, 5),
            game='Poker',
            location='Home Game',
            result=Decimal('999.00'),
        )

        stats = calculate_dashboard_stats(self.user, reference_date=date(2026, 10, 20))

        # 2 wins out of 4 total sessions (break-even counts in denominator, not wins) => 50.0%
        self.assertEqual(
            stats['totals'],
            {
                'all_time_net': 125.5,
                'ytd_net': 25.5,
                'semester_net': 75.5,
                'session_count': 4,
                'win_percentage': 50.0,
            },
        )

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

    def test_cumulative_graph_chronological_and_filtered(self):
        GamblingSession.objects.create(
            user=self.user,
            date=date(2026, 3, 10),
            game='Poker',
            location='Casino',
            result=Decimal('-25.00'),
        )
        GamblingSession.objects.create(
            user=self.user,
            date=date(2026, 1, 5),
            game='Poker',
            location='Home Game',
            result=Decimal('100.25'),
        )
        GamblingSession.objects.create(
            user=self.user,
            date=date(2026, 6, 1),
            game='Slots',
            location='Casino',
            result=Decimal('50.75'),
        )

        all_points = calculate_cumulative_graph(self.user)
        self.assertEqual(
            all_points,
            [
                {'date': '01/05/2026', 'session_result': 100.25, 'cumulative_total': 100.25},
                {'date': '03/10/2026', 'session_result': -25.0, 'cumulative_total': 75.25},
                {'date': '06/01/2026', 'session_result': 50.75, 'cumulative_total': 126.0},
            ],
        )

        filtered_points = calculate_cumulative_graph(
            self.user,
            start_date=date(2026, 2, 1),
            end_date=date(2026, 6, 1),
        )
        self.assertEqual(
            filtered_points,
            [
                {'date': '03/10/2026', 'session_result': -25.0, 'cumulative_total': -25.0},
                {'date': '06/01/2026', 'session_result': 50.75, 'cumulative_total': 25.75},
            ],
        )


class TrackerAPITests(APITestCase):
    """Integration tests for DRF endpoints, permissions, and CSV bulk import."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username='player1', password='password123')
        cls.other_user = User.objects.create_user(username='player2', password='password123')

    def test_auth_urls_are_wired(self):
        self.assertEqual(reverse('login'), '/accounts/login/')
        self.assertEqual(reverse('logout'), '/accounts/logout/')

    def test_endpoints_require_authentication(self):
        for url_name in ('session-list-create', 'dashboard-stats', 'cumulative-graph'):
            response = self.client.get(reverse(url_name))
            self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        import_response = self.client.post(reverse('import-csv'))
        self.assertEqual(import_response.status_code, status.HTTP_403_FORBIDDEN)

    def test_session_crud_and_date_formats(self):
        self.client.force_login(self.user)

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

        # Create using US date format (MM/DD/YYYY)
        create_us = self.client.post(
            reverse('session-list-create'),
            {
                'date': '04/10/2026',
                'game': 'Scratchoff',
                'location': 'Corner Store',
                'result': '-20.00',
            },
            format='json',
        )
        self.assertEqual(create_us.status_code, status.HTTP_201_CREATED)
        self.assertEqual(create_us.data['date'], '04/10/2026')

        # List is ordered newest-first (-date, -created_at)
        list_resp = self.client.get(reverse('session-list-create'))
        self.assertEqual(list_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(list_resp.data), 2)
        self.assertEqual(list_resp.data[0]['date'], '04/10/2026')
        self.assertEqual(list_resp.data[1]['date'], '04/01/2026')

        # Update via PUT
        update_resp = self.client.put(
            reverse('session-detail', args=[session_id]),
            {
                'date': '04/02/2026',
                'game': 'Poker',
                'location': 'Aria',
                'result': '200.50',
            },
            format='json',
        )
        self.assertEqual(update_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(update_resp.data['location'], 'Aria')
        self.assertEqual(update_resp.data['date'], '04/02/2026')

        # Another user cannot edit or delete player1's session
        self.client.force_login(self.other_user)
        forbidden_delete = self.client.delete(reverse('session-detail', args=[session_id]))
        self.assertEqual(forbidden_delete.status_code, status.HTTP_404_NOT_FOUND)

        # Owner can delete
        self.client.force_login(self.user)
        delete_resp = self.client.delete(reverse('session-detail', args=[session_id]))
        self.assertEqual(delete_resp.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(GamblingSession.objects.filter(pk=session_id).exists())

    def test_stats_and_graph_endpoints(self):
        self.client.force_login(self.user)
        GamblingSession.objects.create(
            user=self.user,
            date=date(2026, 1, 15),
            game='Poker',
            location='Online',
            result=Decimal('120.00'),
        )
        GamblingSession.objects.create(
            user=self.user,
            date=date(2026, 2, 20),
            game='Poker',
            location='Online',
            result=Decimal('-20.00'),
        )

        stats_resp = self.client.get(reverse('dashboard-stats'))
        self.assertEqual(stats_resp.status_code, status.HTTP_200_OK)
        self.assertIn('totals', stats_resp.data)
        self.assertIn('location_stats', stats_resp.data)
        self.assertEqual(stats_resp.data['totals']['all_time_net'], 100.0)

        graph_resp = self.client.get(
            reverse('cumulative-graph'),
            {'start_date': '2026-01-01', 'end_date': '2026-02-28'},
        )
        self.assertEqual(graph_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(graph_resp.data), 2)
        self.assertEqual(graph_resp.data[1]['cumulative_total'], 100.0)

        # Invalid date param returns 400
        bad_graph_resp = self.client.get(
            reverse('cumulative-graph'),
            {'start_date': '01/01/2026'},
        )
        self.assertEqual(bad_graph_resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_csv_import_valid_and_row_errors(self):
        self.client.force_login(self.user)

        csv_content = (
            '\ufeffDate,Game,Where,Result\n'
            '01/15/2026,Poker,Bellagio,"$1,250.50"\n'
            '02/01/2026,Scratchoff,Gas Station,-$40.00\n'
            '02/10/2026,Transfer to Spending Money,Bank,($100.00)\n'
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

        saved_results = list(
            GamblingSession.objects.filter(user=self.user)
            .order_by('date')
            .values_list('result', flat=True)
        )
        self.assertEqual(
            saved_results,
            [Decimal('1250.50'), Decimal('-40.00'), Decimal('-100.00')],
        )

    def test_csv_import_missing_headers_returns_400(self):
        self.client.force_login(self.user)
        bad_csv = b'Date,Game,Result\n01/01/2026,Poker,$10\n'
        upload = SimpleUploadedFile('bad.csv', bad_csv, content_type='text/csv')
        response = self.client.post(reverse('import-csv'), {'file': upload})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Where', response.data['detail'])


class FrontendViewsTests(TestCase):
    """Verify login page rendering, root dashboard routing, and auth protection."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username='dashboarduser', password='password123')

    def test_dashboard_redirects_anonymous_user_to_login(self):
        self.assertEqual(reverse('dashboard'), '/')
        response = self.client.get(reverse('dashboard'))
        self.assertRedirects(response, f"{reverse('login')}?next=/")

    def test_login_page_renders_custom_template(self):
        response = self.client.get(reverse('login'))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTemplateUsed(response, 'registration/login.html')
        self.assertContains(response, 'Gambling Finance Tracker')
        self.assertContains(response, 'csrfmiddlewaretoken')

    def test_dashboard_renders_for_authenticated_user(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('dashboard'))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTemplateUsed(response, 'tracker/dashboard.html')
        self.assertContains(response, 'dashboarduser')
        self.assertContains(response, '/static/tracker/dashboard.js')
        self.assertContains(response, 'action="/accounts/logout/"')
        self.assertContains(response, 'csrfmiddlewaretoken')

