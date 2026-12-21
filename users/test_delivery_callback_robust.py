"""Exercise the signup commit hooks and worker with in-memory mail."""

import traceback
from datetime import timedelta
from unittest.mock import call, patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.db import DatabaseError, transaction
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from users.access_request_constants import (
    DELIVERY_STALE_MINUTES,
    DeliveryKind,
    DeliveryState,
)
from users.access_request_models import AccessRequest, AccessRequestPolicy
from users.services.access_request_service import queue_delivery
from users.tasks import deliver_access_request


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    EMAIL_DELIVERY_CONFIGURED=True,
)
class ReviewCallbackTests(TransactionTestCase):
    def setUp(self):
        self.reviewers = [
            get_user_model().objects.create_superuser(
                email=f"{name}@example.invalid", password="synthetic"
            )
            for name in ("one", "two")
        ]
        policy = AccessRequestPolicy.objects.create(
            enabled=True,
            admin_base_url="https://admin.example.invalid",
            registration_url="https://app.example.invalid/register",
        )
        policy.reviewers.add(*self.reviewers)
        self.item = AccessRequest.objects.create(
            email="applicant@example.invalid", name="Applicant"
        )
        queue = patch("users.services.access_request_service.django_rq.get_queue")
        self.enqueue = queue.start().return_value.enqueue
        self.addCleanup(queue.stop)

    def queue_review(self, reviewer):
        return queue_delivery(self.item, DeliveryKind.REVIEW, reviewer.email, reviewer)

    def test_queue_failure_keeps_second_reviewer_and_redacts_details(self):
        self.enqueue.side_effect = [RuntimeError("private queue detail"), None]
        with self.assertLogs(
            "users.services.access_request_service", "WARNING"
        ) as logs:
            with transaction.atomic():
                first, second = map(self.queue_review, self.reviewers)
                self.enqueue.assert_not_called()
        task = "users.tasks.deliver_access_request"
        self.assertEqual(
            self.enqueue.call_args_list,
            [
                call(task, first.pk, job_timeout=60),
                call(task, second.pk, job_timeout=60),
            ],
        )
        first.refresh_from_db()
        self.assertEqual(first.state, DeliveryState.FAILED)
        self.assertEqual(first.failure_reason, "mail_queue_error")
        self.assertNotIn("private queue detail", " ".join(logs.output))
        self.assertTrue(deliver_access_request(second.pk))
        self.assertEqual(mail.outbox[0].to, [self.reviewers[1].email])

    def test_failure_recording_an_outage_does_not_block_the_next_job(self):
        with patch(
            "users.services.access_request_service.enqueue_delivery",
            side_effect=[DatabaseError("private database detail"), True],
        ) as queue, self.assertLogs(
            "users.services.access_request_service", "ERROR"
        ) as logs:
            with transaction.atomic():
                first, second = map(self.queue_review, self.reviewers)
        self.assertEqual(queue.call_args_list, [call(first.pk), call(second.pk)])
        self.assertNotIn("private database detail", " ".join(logs.output))
        self.assertEqual(self.item.deliveries.count(), 2)

    def test_duplicate_queue_does_not_send_twice(self):
        with transaction.atomic():
            first = self.queue_review(self.reviewers[0])
            second = self.queue_review(self.reviewers[0])
        self.assertEqual(first.pk, second.pk)
        self.enqueue.assert_called_once()

    def test_interrupted_claim_can_be_retried_only_after_stale_timeout(self):
        first, second = map(self.queue_review, self.reviewers)
        with patch(
            "users.services.access_request_service.mail_for",
            side_effect=RuntimeError("private transport detail"),
        ):
            try:
                deliver_access_request(first.pk)
            except RuntimeError:
                message = traceback.format_exc()
            else:
                self.fail("An interrupted job must be visible to RQ")
        self.assertIn(f"delivery {first.pk} interrupted", message)
        self.assertNotIn("private transport detail", message)
        first.refresh_from_db()
        self.assertEqual(first.state, DeliveryState.SENDING)
        self.assertFalse(deliver_access_request(first.pk))
        self.assertTrue(deliver_access_request(second.pk))
        first.attempted_at = timezone.now() - timedelta(
            minutes=DELIVERY_STALE_MINUTES + 1
        )
        first.save(update_fields=["attempted_at"])
        self.assertTrue(deliver_access_request(first.pk))
        first.refresh_from_db()
        self.assertEqual(first.state, DeliveryState.SENT)
        self.assertEqual(
            [msg.to for msg in mail.outbox],
            [[r.email] for r in reversed(self.reviewers)],
        )
