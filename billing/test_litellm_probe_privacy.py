from unittest.mock import patch

import httpx
from django.test import SimpleTestCase

from billing.litellm_probe import probe_litellm_connection


class LiteLLMProbePrivacyTests(SimpleTestCase):
    marker = "synthetic-bearer-not-a-real-secret"

    def response_echoing_header(self, status):
        def reply(url, *, headers, **kwargs):
            return httpx.Response(
                status,
                request=httpx.Request("GET", url),
                text=f'upstream echoed {headers["Authorization"]}',
            )
        return reply

    def test_http_errors_keep_helpful_status_without_response_body(self):
        categories = {
            401: "authentication",
            403: "denied access",
            404: "base url",
            429: "rate limit",
            500: "gateway encountered an error",
            418: "rejected",
        }
        for status, expected in categories.items():
            with self.subTest(status=status):
                with patch("billing.litellm_probe.httpx.get", side_effect=self.response_echoing_header(status)):
                    result = probe_litellm_connection("https://gateway.invalid/v1", self.marker)
                self.assertFalse(result.ok)
                self.assertIn(f"HTTP {status}", result.error)
                self.assertIn(expected, result.error.lower())
                self.assertNotIn(self.marker, result.error)
                self.assertNotIn("upstream echoed", result.error)

    def test_request_exceptions_do_not_expose_exception_text(self):
        for exception, expected in [
            (httpx.ConnectTimeout(self.marker), "timed out"),
            (httpx.ConnectError(self.marker), "connect"),
            (httpx.ReadError(self.marker), "request failed"),
            (ValueError(self.marker), "could not read"),
            (RuntimeError(self.marker), "could not read"),
        ]:
            with self.subTest(exception=type(exception).__name__):
                with patch("billing.litellm_probe.httpx.get", side_effect=exception):
                    result = probe_litellm_connection("https://gateway.invalid/v1", self.marker)
                self.assertFalse(result.ok)
                self.assertIn(expected, result.error.lower())
                self.assertNotIn(self.marker, result.error)
