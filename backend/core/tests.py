from rest_framework.test import APITestCase
from rest_framework import status


class HealthCheckTests(APITestCase):

    def test_health_check_returns_200(self):
        response = self.client.get('/api/health/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_health_check_v1_returns_200(self):
        response = self.client.get('/api/v1/health/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_health_check_returns_expected_body(self):
        response = self.client.get('/api/v1/health/')
        self.assertEqual(response.data['status'], 'ok')
        self.assertIn('message', response.data)

    def test_health_check_is_public(self):
        """L'endpoint de santé ne nécessite pas d'authentification."""
        response = self.client.get('/api/v1/health/')
        self.assertNotIn(
            response.status_code,
            [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN],
        )
