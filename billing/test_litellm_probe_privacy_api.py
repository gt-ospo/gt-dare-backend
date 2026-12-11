from unittest.mock import patch

import httpx
from django.test import TestCase
from rest_framework.test import APIClient

from billing.models import GroupWallet
from billing.test_spend_caps import make_group_key, make_personal_key, make_user
from users.models import AccessCodeGroup


class LiteLLMProbePrivacyAPITests(TestCase):
    def setUp(self):
        self.owner = make_user("privacy-owner@example.invalid")
        self.group = AccessCodeGroup.objects.create(
            access_code="PRIVACY-GROUP", max_capacity=4, group_owner=self.owner
        )
        self.wallet = GroupWallet.objects.create(group=self.group)
        self.group_key = make_group_key(self.group, self.owner)
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    @staticmethod
    def echo_bearer(url, *, headers, **kwargs):
        return httpx.Response(
            401,
            request=httpx.Request("GET", url),
            text=f'upstream echoed {headers["Authorization"]}',
        )

    @patch("billing.litellm_probe.httpx.get")
    def test_group_response_and_log_do_not_contain_echoed_key(self, get):
        get.side_effect = self.echo_bearer
        marker = self.group_key.api_key  # synthetic fixture value only
        url = (
            f"/api/billing/group-wallets/{self.wallet.pk}/"
            f"gateway-keys/{self.group_key.pk}/models/"
        )
        with self.assertLogs("billing.litellm_models_service", level="WARNING") as logs:
            response = self.client.get(url)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(response.json()["ok"])
        self.assertIn("HTTP 401", response.json()["error"])
        self.assertNotIn(marker, response.json()["error"])
        self.assertFalse(any(marker in line for line in logs.output))
        self.assertTrue(any("HTTP 401" in line for line in logs.output))

    @patch("billing.litellm_probe.httpx.get")
    def test_personal_probes_do_not_return_echoed_key(self, get):
        get.side_effect = self.echo_bearer
        personal = make_personal_key(self.owner)
        cases = [
            (
                "/api/billing/wallets/litellm/test/",
                {"baseUrl": "https://gateway.example/v1", "apiKey": "synthetic-unsaved"},
                "synthetic-unsaved",
            ),
            (f"/api/billing/wallets/litellm/{personal.pk}/test/", {}, personal.api_key),
        ]
        for url, payload, marker in cases:
            with self.subTest(url=url):
                response = self.client.post(url, payload, format="json")
                self.assertEqual(response.status_code, 200, response.data)
                self.assertFalse(response.json()["ok"])
                self.assertIn("HTTP 401", response.json()["error"])
                self.assertNotIn(marker, response.json()["error"])

    @patch("billing.litellm_probe.httpx.get")
    def test_connection_error_text_is_not_returned_or_logged(self, get):
        marker = self.group_key.api_key  # synthetic fixture value only
        get.side_effect = httpx.ConnectError(f"synthetic failure {marker}")
        url = (
            f"/api/billing/group-wallets/{self.wallet.pk}/"
            f"gateway-keys/{self.group_key.pk}/models/"
        )
        with self.assertLogs("billing.litellm_models_service", level="WARNING") as logs:
            response = self.client.get(url)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(response.json()["ok"])
        self.assertIn("TLS", response.json()["error"])
        self.assertNotIn(marker, response.json()["error"])
        self.assertFalse(any(marker in line for line in logs.output))
