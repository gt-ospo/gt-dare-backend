"""Synthetic-only checks of BCC handling and mail-log privacy."""

from unittest.mock import MagicMock, patch

from django.core.mail import EmailMessage, EmailMultiAlternatives
from django.test import SimpleTestCase, override_settings

from core.helpers.resend_email import send_email_via_resend
from email_logs.backends import LoggingResendEmailBackend, LoggingSMTPEmailBackend


@override_settings(EMAIL_REPLY_TO="reply@example.invalid")
class ResendBccTests(SimpleTestCase):
    def message(self, *, bcc=True, sensitive=False, html=False):
        klass = EmailMultiAlternatives if html else EmailMessage
        message = klass(
            subject="Synthetic subject",
            body="Synthetic body",
            from_email="sender@example.invalid",
            to=["to@example.invalid"],
            cc=["copy@example.invalid"],
            bcc=["hidden@example.invalid"] if bcc else [],
        )
        if html:
            message.attach_alternative("<p>Synthetic</p>", "text/html")
        if sensitive:
            message.dare_sensitive = True
        return message

    def test_provider_receives_separate_bcc_and_preserves_cc_and_html(self):
        for html in (False, True):
            with self.subTest(html=html), patch(
                "resend.Emails.send", return_value={"id": "synthetic"}
            ) as send:
                send_email_via_resend(self.message(html=html))
                params = send.call_args.args[0]
                self.assertEqual(params["to"], ["to@example.invalid"])
                self.assertEqual(params["cc"], ["copy@example.invalid"])
                self.assertEqual(params["bcc"], ["hidden@example.invalid"])
                self.assertNotIn("hidden@example.invalid", params["to"] + params["cc"])
                self.assertEqual(
                    params["html" if html else "text"],
                    "<p>Synthetic</p>" if html else "Synthetic body",
                )
        with patch("resend.Emails.send", return_value={"id": "synthetic"}) as send:
            send_email_via_resend(self.message(bcc=False))
            self.assertNotIn("bcc", send.call_args.args[0])

    def test_backend_success_preserves_to_cc_bcc_reply_and_sensitive_log(self):
        record = MagicMock()
        with patch(
            "email_logs.backends.EmailLog.objects.create", return_value=record
        ) as create, patch(
            "resend.Emails.send", return_value={"id": "synthetic"}
        ) as send:
            self.assertEqual(
                LoggingResendEmailBackend(fail_silently=False).send_messages(
                    [self.message(sensitive=True)]
                ),
                1,
            )
        self.assertEqual(send.call_args.args[0]["reply_to"], ["reply@example.invalid"])
        self.assertEqual(send.call_args.args[0]["bcc"], ["hidden@example.invalid"])
        self.assertEqual(create.call_args.kwargs["recipient"], "to@example.invalid")
        self.assertEqual(
            create.call_args.kwargs["body"],
            "[Sensitive access-request content omitted]",
        )
        self.assertEqual(record.status, "SENT")

    def test_bcc_provider_exception_is_not_persisted_for_resend_or_smtp(self):
        for backend, path in (
            (LoggingResendEmailBackend, "resend.Emails.send"),
            (
                LoggingSMTPEmailBackend,
                "django.core.mail.backends.smtp.EmailBackend.send_messages",
            ),
        ):
            with self.subTest(backend=backend.__name__):
                record = MagicMock()
                error = "synthetic provider error; hidden@example.invalid; hidden%40example.invalid"
                with patch(
                    "email_logs.backends.EmailLog.objects.create", return_value=record
                ) as create, patch(path, side_effect=RuntimeError(error)):
                    self.assertEqual(
                        backend(fail_silently=False).send_messages([self.message()]), 0
                    )
                self.assertEqual(record.status, "FAILED")
                self.assertEqual(record.error_message, "Mail provider failure")
                self.assertNotIn("hidden@example.invalid", str(create.call_args.kwargs))

    def test_non_bcc_error_detail_and_sensitive_handling_are_unchanged(self):
        for backend, path in (
            (LoggingResendEmailBackend, "resend.Emails.send"),
            (
                LoggingSMTPEmailBackend,
                "django.core.mail.backends.smtp.EmailBackend.send_messages",
            ),
        ):
            for sensitive in (False, True):
                with self.subTest(backend=backend.__name__, sensitive=sensitive):
                    record = MagicMock()
                    with patch(
                        "email_logs.backends.EmailLog.objects.create",
                        return_value=record,
                    ), patch(path, side_effect=RuntimeError("synthetic useful error")):
                        self.assertEqual(
                            backend(fail_silently=False).send_messages(
                                [self.message(bcc=False, sensitive=sensitive)]
                            ),
                            0,
                        )
                    self.assertEqual(
                        record.error_message,
                        (
                            "Mail provider failure"
                            if sensitive
                            else "synthetic useful error"
                        ),
                    )

    def test_mixed_batch_preserves_per_message_error_policy(self):
        hidden, ordinary = MagicMock(), MagicMock()
        with patch(
            "email_logs.backends.EmailLog.objects.create",
            side_effect=[hidden, ordinary],
        ), patch(
            "resend.Emails.send",
            side_effect=[
                RuntimeError("provider echoed hidden@example.invalid"),
                RuntimeError("synthetic ordinary error"),
            ],
        ):
            sent = LoggingResendEmailBackend(fail_silently=False).send_messages(
                [self.message(), self.message(bcc=False)]
            )
        self.assertEqual(sent, 0)
        self.assertEqual(hidden.error_message, "Mail provider failure")
        self.assertEqual(ordinary.error_message, "synthetic ordinary error")

    def test_fail_silently_does_not_store_bcc_exception(self):
        record = MagicMock()
        with patch(
            "email_logs.backends.EmailLog.objects.create", return_value=record
        ), patch(
            "resend.Emails.send",
            side_effect=RuntimeError("provider echoed hidden@example.invalid"),
        ):
            sent = LoggingResendEmailBackend(fail_silently=True).send_messages(
                [self.message()]
            )
        self.assertEqual(sent, 0)
        self.assertEqual(record.error_message, "Failed to send email (unknown error)")
