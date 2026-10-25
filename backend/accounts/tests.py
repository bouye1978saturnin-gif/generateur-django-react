from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status

User = get_user_model()

REGISTER_URL = '/api/v1/auth/register/'
LOGIN_URL    = '/api/v1/auth/login/'
REFRESH_URL  = '/api/v1/auth/token/refresh/'
LOGOUT_URL   = '/api/v1/auth/logout/'
ME_URL       = '/api/v1/auth/me/'

VALID_USER = {
    'email': 'test@example.com',
    'username': 'testuser',
    'password': 'securepass123',
}


class RegisterTests(APITestCase):

    def test_register_success(self):
        response = self.client.post(REGISTER_URL, VALID_USER)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn('access', response.data)
        self.assertIn('refresh', response.data)
        self.assertEqual(response.data['user']['email'], VALID_USER['email'])

    def test_register_creates_user_in_database(self):
        self.client.post(REGISTER_URL, VALID_USER)
        self.assertTrue(User.objects.filter(email=VALID_USER['email']).exists())

    def test_register_password_not_returned(self):
        response = self.client.post(REGISTER_URL, VALID_USER)
        self.assertNotIn('password', response.data.get('user', {}))

    def test_register_duplicate_email_fails(self):
        self.client.post(REGISTER_URL, VALID_USER)
        response = self.client.post(REGISTER_URL, VALID_USER)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_register_short_password_fails(self):
        data = {**VALID_USER, 'password': '1234'}
        response = self.client.post(REGISTER_URL, data)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_register_missing_email_fails(self):
        data = {'username': 'testuser', 'password': 'securepass123'}
        response = self.client.post(REGISTER_URL, data)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class LoginTests(APITestCase):

    def setUp(self):
        User.objects.create_user(
            email=VALID_USER['email'],
            username=VALID_USER['username'],
            password=VALID_USER['password'],
        )

    def test_login_success(self):
        response = self.client.post(LOGIN_URL, {
            'email': VALID_USER['email'],
            'password': VALID_USER['password'],
        })
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('access', response.data)
        self.assertIn('refresh', response.data)

    def test_login_wrong_password_fails(self):
        response = self.client.post(LOGIN_URL, {
            'email': VALID_USER['email'],
            'password': 'wrongpassword',
        })
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_login_unknown_email_fails(self):
        response = self.client.post(LOGIN_URL, {
            'email': 'nobody@example.com',
            'password': 'securepass123',
        })
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


class TokenRefreshTests(APITestCase):

    def setUp(self):
        User.objects.create_user(
            email=VALID_USER['email'],
            username=VALID_USER['username'],
            password=VALID_USER['password'],
        )
        login = self.client.post(LOGIN_URL, {
            'email': VALID_USER['email'],
            'password': VALID_USER['password'],
        })
        self.refresh_token = login.data['refresh']

    def test_refresh_returns_new_access_token(self):
        response = self.client.post(REFRESH_URL, {'refresh': self.refresh_token})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('access', response.data)

    def test_refresh_with_invalid_token_fails(self):
        response = self.client.post(REFRESH_URL, {'refresh': 'invalid.token.here'})
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


class MeTests(APITestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            email=VALID_USER['email'],
            username=VALID_USER['username'],
            password=VALID_USER['password'],
        )
        login = self.client.post(LOGIN_URL, {
            'email': VALID_USER['email'],
            'password': VALID_USER['password'],
        })
        self.access_token = login.data['access']
        self.refresh_token = login.data['refresh']

    def _auth(self):
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.access_token}')

    def test_me_returns_profile(self):
        self._auth()
        response = self.client.get(ME_URL)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['email'], VALID_USER['email'])
        self.assertEqual(response.data['username'], VALID_USER['username'])

    def test_me_unauthenticated_returns_401(self):
        response = self.client.get(ME_URL)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_me_patch_updates_profile(self):
        self._auth()
        response = self.client.patch(ME_URL, {'first_name': 'Saturnin'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['first_name'], 'Saturnin')

    def test_me_patch_cannot_change_email(self):
        self._auth()
        self.client.patch(ME_URL, {'email': 'hacker@example.com'})
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, VALID_USER['email'])


class LogoutTests(APITestCase):

    def setUp(self):
        User.objects.create_user(
            email=VALID_USER['email'],
            username=VALID_USER['username'],
            password=VALID_USER['password'],
        )
        login = self.client.post(LOGIN_URL, {
            'email': VALID_USER['email'],
            'password': VALID_USER['password'],
        })
        self.access_token = login.data['access']
        self.refresh_token = login.data['refresh']
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.access_token}')

    def test_logout_success(self):
        response = self.client.post(LOGOUT_URL, {'refresh': self.refresh_token})
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_logout_blacklists_refresh_token(self):
        self.client.post(LOGOUT_URL, {'refresh': self.refresh_token})
        self.client.credentials()
        response = self.client.post(REFRESH_URL, {'refresh': self.refresh_token})
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_logout_without_refresh_token_fails(self):
        response = self.client.post(LOGOUT_URL, {})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_logout_unauthenticated_fails(self):
        self.client.credentials()
        response = self.client.post(LOGOUT_URL, {'refresh': self.refresh_token})
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
