"""Ordinary email verification on a disposable test database."""

from allauth.account.models import EmailAddress, EmailConfirmationHMAC
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from users.constants import AuthSourceChoice

User = get_user_model()


class VerificationClaimsTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.url = "/users/api/dj-rest-auth/registration/verify-email/"

    def verify(self, email, *, active, source=AuthSourceChoice.DARE):
        user = User.objects.create_user(
            email=email,
            password="synthetic-test-only",
            first_name="Sample",
            last_name="Researcher",
            is_active=active,
            auth_source=source,
        )
        address = EmailAddress.objects.create(
            user=user, email=email, primary=True, verified=False
        )
        key = EmailConfirmationHMAC.create(address).key
        response = self.client.post(self.url, {"key": key}, format="json")
        address.refresh_from_db()
        user.refresh_from_db()
        return response, address, user

    def test_active_dare_user_receives_shared_claims_in_both_tokens(self):
        response, address, user = self.verify("active@example.invalid", active=True)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(address.verified)
        self.assertTrue(user.is_active)
        self.assertEqual(response.data["detail"], "ok")
        self.assertFalse(response.data["approval_required"])
        self.assertNotIn("refresh", response.data)
        cookie = response.cookies[settings.REST_AUTH["JWT_AUTH_REFRESH_COOKIE"]]
        self.assertTrue(cookie["httponly"])
        refresh = RefreshToken(cookie.value)
        access = AccessToken(response.data["access"])
        self.assertEqual(refresh["name"], "Sample Researcher")
        self.assertEqual(access["name"], "Sample Researcher")
        self.assertEqual(refresh["email"], user.email)
        self.assertEqual(access["email"], user.email)

    def test_inactive_dare_user_verifies_without_token_issuance(self):
        response, address, user = self.verify("inactive@example.invalid", active=False)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(address.verified)
        self.assertFalse(user.is_active)
        self.assertNotIn(
            settings.REST_AUTH["JWT_AUTH_REFRESH_COOKIE"], response.cookies
        )
        self.assertNotIn("access", response.data)
        self.assertNotIn("refresh", response.data)

    def test_active_socratic_user_verifies_without_dare_tokens(self):
        response, address, _ = self.verify(
            "bot-user@example.invalid",
            active=True,
            source=AuthSourceChoice.SOCRATIC_BOTS,
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(address.verified)
        self.assertNotIn(
            settings.REST_AUTH["JWT_AUTH_REFRESH_COOKIE"], response.cookies
        )
        self.assertNotIn("access", response.data)
        self.assertNotIn("refresh", response.data)
