"""Synthetic review of explicit verification and activation actions."""

from allauth.account.models import EmailAddress
from django.contrib.admin.sites import site
from django.contrib.messages import get_messages
from django.contrib.messages.storage.fallback import FallbackStorage
from django.contrib.auth import get_user_model
from django.test import RequestFactory
from users.access_request_constants import DeliveryKind, RequestState
from users.access_request_models import AccessRequest, AccessRequestDelivery
from users.test_exact_auth_conflict_review import ExactApprovalAndVerificationTests

User = get_user_model()


class TwoActionReview(ExactApprovalAndVerificationTests):
    def action(self, name, *users):
        request = RequestFactory().post("/")
        request.user = self.reviewer
        request.session = {}
        request._messages = FallbackStorage(request)
        with self.captureOnCommitCallbacks(execute=True):
            getattr(site._registry[User], name)(
                request, User.objects.filter(pk__in=[u.pk for u in users])
            )
        return [str(m) for m in get_messages(request)]

    def test_approved_verification_requires_explicit_activation_and_is_idempotent(self):
        self.register("two-action-approved@example.invalid")
        user = User.objects.get(email="two-action-approved@example.invalid")
        access = AccessRequest.objects.get(registered_user=user)
        self.decide(access, True)
        messages = self.action("mark_email_verified", user)
        user.refresh_from_db()
        access.refresh_from_db()
        self.assertTrue(EmailAddress.objects.get(user=user, email=user.email).verified)
        self.assertFalse(user.is_active)
        self.assertIsNone(access.activated_at)
        self.assertIn("does not activate", " ".join(messages).lower())
        self.action("mark_email_verified", user)
        user.refresh_from_db()
        self.assertFalse(user.is_active)
        self.action("activate_approved_verified_registrations", user)
        user.refresh_from_db()
        access.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertIsNotNone(access.activated_at)
        self.assertEqual(
            AccessRequestDelivery.objects.filter(
                request=access, kind=DeliveryKind.ACTIVATION
            ).count(),
            1,
        )
        self.action("activate_approved_verified_registrations", user)
        self.assertEqual(
            AccessRequestDelivery.objects.filter(
                request=access, kind=DeliveryKind.ACTIVATION
            ).count(),
            1,
        )
        login = self.client.post(
            "/users/api/dj-rest-auth/login/",
            {"email": user.email, "password": "synthetic-password-123"},
            format="json",
        )
        self.assertEqual(login.status_code, 200, login.data)

    def test_pending_and_declined_are_not_activated_by_either_action(self):
        for index, declined in enumerate((False, True)):
            email = f"two-action-{index}@example.invalid"
            self.register(email)
            user = User.objects.get(email=email)
            access = AccessRequest.objects.get(registered_user=user)
            if declined:
                self.decide(access, False)
            self.action("mark_email_verified", user)
            self.action("activate_approved_verified_registrations", user)
            user.refresh_from_db()
            access.refresh_from_db()
            self.assertFalse(user.is_active)
            self.assertIsNone(access.activated_at)
            self.assertEqual(
                access.status,
                RequestState.DECLINED if declined else RequestState.PENDING,
            )
            self.assertFalse(
                AccessRequestDelivery.objects.filter(
                    request=access, kind=DeliveryKind.ACTIVATION
                ).exists()
            )
            if not declined:
                self.decide(access, True)
                user.refresh_from_db()
                self.assertTrue(user.is_active)

    def test_verified_conflict_is_honest_and_not_activated(self):
        self.register("two-action-conflict@example.invalid")
        user = User.objects.get(email="two-action-conflict@example.invalid")
        access = AccessRequest.objects.get(registered_user=user)
        self.decide(access, True)
        other = User.objects.create_user(
            email="two-action-other@example.invalid", password="synthetic"
        )
        EmailAddress.objects.create(
            user=other, email=user.email, verified=True, primary=False
        )
        messages = self.action("mark_email_verified", user)
        self.action("activate_approved_verified_registrations", user)
        user.refresh_from_db()
        self.assertFalse(user.is_active)
        self.assertFalse(EmailAddress.objects.get(user=user, email=user.email).verified)
        self.assertIn("could not", " ".join(messages).lower())

    def test_previously_activated_then_disabled_stays_disabled(self):
        self.register("two-action-revoked@example.invalid")
        user = User.objects.get(email="two-action-revoked@example.invalid")
        access = AccessRequest.objects.get(registered_user=user)
        self.decide(access, True)
        self.verify(user)
        user.refresh_from_db()
        self.assertTrue(user.is_active)
        User.objects.filter(pk=user.pk).update(is_active=False)
        self.action("mark_email_verified", user)
        self.action("activate_approved_verified_registrations", user)
        user.refresh_from_db()
        self.assertFalse(user.is_active)

    def test_manual_disable_before_first_activation_requires_explicit_action(self):
        self.register("two-action-manual@example.invalid")
        user = User.objects.get(email="two-action-manual@example.invalid")
        access = AccessRequest.objects.get(registered_user=user)
        self.decide(access, True)
        User.objects.filter(pk=user.pk).update(is_active=False)
        self.action("mark_email_verified", user)
        user.refresh_from_db()
        self.assertFalse(user.is_active)
        self.action("activate_approved_verified_registrations", user)
        user.refresh_from_db()
        self.assertTrue(user.is_active)

    def test_legacy_no_request_roles_and_state_unchanged(self):
        user = User.objects.create_user(
            email="two-action-legacy@example.invalid",
            password="synthetic",
            is_active=True,
            is_staff=True,
        )
        self.action("mark_email_verified", user)
        self.action("activate_approved_verified_registrations", user)
        user.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertTrue(user.is_staff)
        self.assertTrue(EmailAddress.objects.get(user=user, email=user.email).verified)

    def test_normal_email_link_after_approval_still_activates(self):
        self.register("two-action-email@example.invalid")
        user = User.objects.get(email="two-action-email@example.invalid")
        access = AccessRequest.objects.get(registered_user=user)
        self.decide(access, True)
        self.verify(user)
        user.refresh_from_db()
        self.assertTrue(user.is_active)
