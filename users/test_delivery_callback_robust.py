"""Actual Django commit hooks with synthetic delivery records and send function."""
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.db import transaction
from django.test import TransactionTestCase
from users.access_request_constants import DeliveryKind
from users.access_request_models import AccessRequest, AccessRequestDelivery
from users.services.access_request_service import queue_delivery

class ReviewCallbackTests(TransactionTestCase):

    def setUp(self):
        self.user = get_user_model().objects.create_user(email='synthetic@example.invalid', password='synthetic')
        self.item = AccessRequest.objects.create(email='applicant@example.invalid', name='Synthetic')

    def test_unexpected_first_failure_does_not_block_second_or_expose_details(self):

        def send(delivery_id):
            if AccessRequestDelivery.objects.get(pk=delivery_id).recipient == 'one@example.invalid':
                raise RuntimeError('synthetic-secret-detail')
            return True
        with patch('users.services.access_request_service.deliver', side_effect=send) as deliver, self.assertLogs('users.services.access_request_service', level='ERROR') as logs:
            with transaction.atomic():
                first = queue_delivery(self.item, DeliveryKind.REVIEW, 'one@example.invalid')
                second = queue_delivery(self.item, DeliveryKind.REVIEW, 'two@example.invalid')
        self.assertEqual([c.args[0] for c in deliver.call_args_list], [first.pk, second.pk])
        self.assertEqual(AccessRequestDelivery.objects.count(), 2)
        self.assertNotIn('synthetic-secret-detail', ' '.join(logs.output))

    def test_duplicate_queue_does_not_send_twice(self):
        with patch('users.services.access_request_service.deliver', return_value=True) as deliver:
            with transaction.atomic():
                first = queue_delivery(self.item, DeliveryKind.REVIEW, 'one@example.invalid')
                second = queue_delivery(self.item, DeliveryKind.REVIEW, 'one@example.invalid')
        self.assertEqual(first.pk, second.pk)
        deliver.assert_called_once_with(first.pk)

    def test_claimed_failed_delivery_can_be_retried_after_stale_timeout(self):
        from datetime import timedelta
        from django.core import mail
        from django.test import override_settings
        from django.utils import timezone
        from users.access_request_constants import DeliveryState
        from users.access_request_models import AccessRequestPolicy
        from users.services.access_request_service import deliver, mail_for
        U = get_user_model()
        one = U.objects.create_superuser(email='reviewer-one@example.invalid', password='synthetic')
        two = U.objects.create_superuser(email='reviewer-two@example.invalid', password='synthetic')
        policy = AccessRequestPolicy.objects.create(enabled=True, admin_base_url='https://admin.example.invalid', registration_url='https://dare.example.invalid/register')
        policy.reviewers.add(one, two)

        def render(delivery, active_policy):
            if delivery.recipient == one.email:
                raise RuntimeError('synthetic-secret-detail')
            return mail_for(delivery, active_policy)
        with override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend'), patch('users.services.access_request_service.mail_for', side_effect=render), self.assertLogs('users.services.access_request_service', level='ERROR') as logs:
            with transaction.atomic():
                first = queue_delivery(self.item, DeliveryKind.REVIEW, one.email, one)
                second = queue_delivery(self.item, DeliveryKind.REVIEW, two.email, two)
            self.assertNotIn('synthetic-secret-detail', ' '.join(logs.output))
            first.refresh_from_db()
            second.refresh_from_db()
            self.assertEqual(first.state, DeliveryState.SENDING)
            self.assertEqual(second.state, DeliveryState.SENT)
            self.assertEqual(len(mail.outbox), 1)
            self.assertEqual(mail.outbox[0].to, [two.email])
            self.assertFalse(deliver(first.pk))
            self.assertEqual(len(mail.outbox), 1)
        first.attempted_at = timezone.now() - timedelta(minutes=6)
        first.save(update_fields=['attempted_at'])
        with override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend'):
            self.assertTrue(deliver(first.pk))
            first.refresh_from_db()
            self.assertEqual(first.state, DeliveryState.SENT)
            self.assertEqual(len(mail.outbox), 2)
