"""Regression coverage for malformed LiteLLM dispatch credentials."""

from django.test import SimpleTestCase

from billing.constants import UserWalletPreferenceTypeChoice
from core.services.dtos.dispatch_credentials_dto import (
    GatewayBaseURLUnavailable,
    ResolvedDispatchCredentials,
)


class DispatchCredentialsURLTests(SimpleTestCase):
    def test_gateway_missing_or_blank_url_fails_closed(self):
        for base_url in (None, "", " \t\n"):
            with self.subTest(base_url=base_url):
                credentials = ResolvedDispatchCredentials(
                    api_key="synthetic-never-echo",
                    base_url=base_url,
                    wallet_type=UserWalletPreferenceTypeChoice.LITELLM,
                )
                with self.assertRaises(GatewayBaseURLUnavailable) as caught:
                    _ = credentials.use_litellm_proxy
                self.assertIsInstance(caught.exception, ValueError)
                self.assertIn("group owner or administrator", str(caught.exception))
                self.assertNotIn("synthetic-never-echo", str(caught.exception))

    def test_valid_gateway_keeps_proxy_route(self):
        credentials = ResolvedDispatchCredentials(
            api_key="synthetic-only",
            base_url="https://gateway.invalid/v1",
            wallet_type=UserWalletPreferenceTypeChoice.LITELLM,
        )
        self.assertTrue(credentials.use_litellm_proxy)

    def test_native_wallets_remain_direct(self):
        for wallet_type in (
            UserWalletPreferenceTypeChoice.DARE,
            UserWalletPreferenceTypeChoice.BYO,
        ):
            for base_url in (None, "", " ", "https://gateway.invalid/v1"):
                with self.subTest(wallet_type=wallet_type, base_url=base_url):
                    credentials = ResolvedDispatchCredentials(
                        api_key="synthetic-only",
                        base_url=base_url,
                        wallet_type=wallet_type,
                    )
                    self.assertFalse(credentials.use_litellm_proxy)
