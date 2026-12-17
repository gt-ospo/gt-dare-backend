"""Synthetic Django admin checks for access-code-group credit permission."""

from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from users.models import AccessCodeGroup

User = get_user_model()


class GroupCreditPermissionsTests(TestCase):
    def setUp(self):
        self.viewer = User.objects.create_user(
            email="group-viewer@example.invalid", password="synthetic", is_staff=True
        )
        self.viewer.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="users", codename="view_accesscodegroup"
            )
        )
        self.changer = User.objects.create_user(
            email="group-changer@example.invalid", password="synthetic", is_staff=True
        )
        self.changer.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="users", codename="change_accesscodegroup"
            )
        )
        self.group = AccessCodeGroup.objects.create(
            access_code="SYNTHETIC-CODE", max_capacity=3, group_owner=self.viewer
        )
        self.member = User.objects.create_user(
            email="group-member@example.invalid",
            password="synthetic",
            access_code_group=self.group,
        )
        self.url = reverse("admin:users_accesscodegroup_changelist")

    def post_action(self):
        return self.client.post(
            self.url,
            {
                "action": "credit_groups_users",
                "_selected_action": [str(self.group.pk)],
                "index": "0",
                "amount": "1.00",
                "note": "synthetic",
            },
        )

    def test_view_only_owner_cannot_see_or_forge_group_credit(self):
        self.client.force_login(self.viewer)
        page = self.client.get(self.url)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'value="credit_groups_users"')
        with patch("users.admin.WalletService.add_topup") as credit:
            self.post_action()
        credit.assert_not_called()

    def test_change_authorized_staff_can_see_and_run_group_credit(self):
        self.client.force_login(self.changer)
        page = self.client.get(self.url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'value="credit_groups_users"')
        with patch("users.admin.WalletService.add_topup") as credit:
            self.post_action()
        credit.assert_called_once()
        self.assertEqual(credit.call_args.args[0].pk, self.member.pk)
