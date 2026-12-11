"""Verify Resend reviewer copies without sending mail."""
from unittest.mock import patch

from django.core.mail import EmailMessage, EmailMultiAlternatives
from django.test import SimpleTestCase

from core.helpers.resend_email import send_email_via_resend


class ResendReviewerCCTests(SimpleTestCase):
    def send(self, message):
        with patch("resend.Emails.send", return_value={"id": "synthetic"}) as send:
            self.assertEqual(send_email_via_resend(message), {"id": "synthetic"})
            return send.call_args.args[0]

    def test_text_with_cc_and_reply_to(self):
        params = self.send(
            EmailMessage(
                subject="Subject",
                body="Body",
                from_email="from@example.test",
                to=["to@example.test"],
                cc=["cc@example.test"],
                reply_to=["reply@example.test"],
            )
        )
        self.assertEqual(params["from"], "from@example.test")
        self.assertEqual(params["to"], ["to@example.test"])
        self.assertEqual(params["subject"], "Subject")
        self.assertEqual(params["text"], "Body")
        self.assertEqual(params["cc"], ["cc@example.test"])
        self.assertEqual(params["reply_to"], ["reply@example.test"])

    def test_html_alternative_and_reply_header(self):
        message = EmailMultiAlternatives(
            subject="Subject",
            body="plain",
            from_email="from@example.test",
            to=["to@example.test"],
            cc=["review@example.test"],
            headers={"Reply-To": "reply@example.test"},
        )
        message.attach_alternative("<b>HTML</b>", "text/html")
        params = self.send(message)
        self.assertEqual(params["to"], ["to@example.test"])
        self.assertEqual(params["html"], "<b>HTML</b>")
        self.assertEqual(params["cc"], ["review@example.test"])
        self.assertEqual(params["reply_to"], "reply@example.test")

    def test_message_without_cc(self):
        params = self.send(
            EmailMessage(
                subject="S",
                body="B",
                from_email="from@example.test",
                to=["to@example.test"],
            )
        )
        self.assertEqual(params["to"], ["to@example.test"])
        self.assertEqual(params["text"], "B")
        self.assertNotIn("cc", params)
