"""Synthetic admin GET/POST checks; no real accounts or wallet credit."""

from unittest.mock import patch
from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

User = get_user_model()
ACTIONS = ("disable_inactive_accounts", "mark_email_verified", "credit_selected_users")


class UserAdminActionPermissionsTests(TestCase):
    def setUp(self):
        self.viewer = User.objects.create_user(
            email="viewer@example.invalid", password="synthetic", is_staff=True
        )
        self.viewer.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="users", codename="view_user"
            )
        )
        self.changer = User.objects.create_user(
            email="changer@example.invalid", password="synthetic", is_staff=True
        )
        self.changer.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="users", codename="change_user"
            )
        )
        self.target = User.objects.create_user(
            email="target@example.invalid", password="synthetic", is_active=True
        )
        self.url = reverse("admin:users_user_changelist")

    def post_action(self, name):
        return self.client.post(
            self.url,
            {
                "action": name,
                "_selected_action": [str(self.target.pk)],
                "index": "0",
                "amount": "1.00",
                "note": "synthetic",
            },
        )

    def test_view_only_cannot_see_or_forge_mutating_actions(self):
        self.client.force_login(self.viewer)
        page = self.client.get(self.url)
        self.assertEqual(page.status_code, 200)
        for action in ACTIONS:
            self.assertNotContains(page, f'value="{action}"')
        with patch("users.admin.WalletService.add_topup") as credit:
            for action in ACTIONS:
                self.post_action(action)
        self.target.refresh_from_db()
        self.assertTrue(self.target.is_active)
        self.assertFalse(
            EmailAddress.objects.filter(
                user=self.target, email=self.target.email, verified=True
            ).exists()
        )
        credit.assert_not_called()

    def test_change_user_can_see_and_execute_the_actions(self):
        self.client.force_login(self.changer)
        page = self.client.get(self.url)
        self.assertEqual(page.status_code, 200)
        for action in ACTIONS:
            self.assertContains(page, f'value="{action}"')
        self.post_action("mark_email_verified")
        self.assertTrue(
            EmailAddress.objects.get(user=self.target, email=self.target.email).verified
        )
        with patch("users.admin.WalletService.add_topup") as credit:
            self.post_action("credit_selected_users")
        credit.assert_called_once()
        self.post_action("disable_inactive_accounts")
        self.target.refresh_from_db()
        self.assertFalse(self.target.is_active)
