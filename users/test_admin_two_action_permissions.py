"""Synthetic actual admin permission checks for two signup actions."""

from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.urls import reverse
from users.access_request_models import AccessRequest
from users.test_exact_auth_conflict_review import ExactApprovalAndVerificationTests

User = get_user_model()


class TwoActionPermissionTests(ExactApprovalAndVerificationTests):
    def setUp(self):
        super().setUp()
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
        self.register("target@example.invalid")
        self.target = User.objects.get(email="target@example.invalid")
        self.access = AccessRequest.objects.get(registered_user=self.target)
        self.decide(self.access, True)
        self.url = reverse("admin:users_user_changelist")

    def post_action(self, name):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(
                self.url,
                {
                    "action": name,
                    "_selected_action": [str(self.target.pk)],
                    "index": "0",
                },
            )

    def test_view_only_cannot_see_or_forge_either_action(self):
        self.client.force_login(self.viewer)
        page = self.client.get(self.url)
        self.assertEqual(page.status_code, 200)
        for action in (
            "mark_email_verified",
            "activate_approved_verified_registrations",
        ):
            self.assertNotContains(page, f'value="{action}"')
            self.post_action(action)
        self.target.refresh_from_db()
        self.access.refresh_from_db()
        self.assertFalse(self.target.is_active)
        self.assertIsNone(self.access.activated_at)
        self.assertFalse(
            EmailAddress.objects.get(user=self.target, email=self.target.email).verified
        )

    def test_change_user_can_see_and_run_both_actions(self):
        self.client.force_login(self.changer)
        page = self.client.get(self.url)
        self.assertEqual(page.status_code, 200)
        for action in (
            "mark_email_verified",
            "activate_approved_verified_registrations",
        ):
            self.assertContains(page, f'value="{action}"')
        self.post_action("mark_email_verified")
        self.target.refresh_from_db()
        self.assertFalse(self.target.is_active)
        self.assertTrue(
            EmailAddress.objects.get(user=self.target, email=self.target.email).verified
        )
        self.post_action("activate_approved_verified_registrations")
        self.target.refresh_from_db()
        self.assertTrue(self.target.is_active)
