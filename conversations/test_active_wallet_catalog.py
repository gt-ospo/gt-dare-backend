from unittest.mock import patch

from django.test import TestCase
from rest_framework.test import APIClient

from api_keys.models import UserProviderAPIKey
from billing.constants import UserWalletPreferenceTypeChoice as Wallet
from billing.wallet_router import ResolvedWallet
from config import env
from conversations.models import LLM, ProviderAPIKey
from conversations.services import llm_filter_service as service
from core.services.api_key_service import get_all_configured_providers
from users.models import User


class ActiveWalletCatalogTests(TestCase):
    def setUp(self):
        self.enterContext(
            patch.multiple(env, OPENAI_API_KEY="", CLAUDE_API_KEY="", GEMINI_API_KEY="")
        )
        self.user = User.objects.create_user(email="user@example.test", password="test")
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.rows = {
            provider: LLM.objects.create(
                name="Example", identifier="test-" + provider, provider=provider
            )
            for provider in ("claude", "openai", "gemini", "custom", "llama")
        }
        self.base = LLM.objects.filter(identifier__startswith="test-")
        ProviderAPIKey.active_objects.create(provider="custom", api_key="test-local")

    def catalog(self):
        response = self.client.get("/api/llms/?wallet_scope=active")
        self.assertEqual(response.status_code, 200)
        catalog = response.data
        self.assertNotIn("test-local", str(catalog))
        self.assertEqual(
            sorted({m["provider"] for m in catalog["models"]}),
            catalog["wallet"]["providers"],
        )
        return {
            m["provider"]
            for m in catalog["models"]
            if m["identifier"].startswith("test-")
        }

    def test_picker_preserves_local_and_history(self):
        self.assertEqual(self.catalog(), {"custom", "llama"})
        history = self.client.get("/api/llms/all_models/")
        self.assertEqual(history.status_code, 200)
        self.assertIn("test-gemini", str(history.data))
        self.assertEqual(self.base.count(), 5)

    def test_vertex_models_do_not_need_platform_api_keys(self):
        with patch.object(env, "VERTEX_PROVIDERS", {"gemini", "claude"}):
            self.assertEqual(self.catalog(), {"custom", "llama", "gemini", "claude"})

    def test_database_and_environment_follow_configuration(self):
        key = ProviderAPIKey.active_objects.create(
            provider="openai", api_key="synthetic"
        )
        with patch.object(env, "GEMINI_API_KEY", "configured"):
            self.assertEqual(self.catalog(), {"custom", "llama", "openai", "gemini"})
            key.disable()
            self.assertEqual(self.catalog(), {"custom", "llama", "gemini"})
        self.assertEqual(self.catalog(), {"custom", "llama"})

    def test_presence_query_avoids_decrypting_secrets_and_excludes_blank_rows(self):
        ProviderAPIKey.active_objects.create(provider="openai", api_key="")
        ProviderAPIKey.active_objects.create(
            provider="claude", api_key="removed", is_deleted=True
        )
        with patch(
            "core.fields.decrypt_value", side_effect=AssertionError
        ), self.assertNumQueries(1):
            self.assertEqual(set(get_all_configured_providers()), {"custom", "llama"})

    def test_group_restriction_kept(self):
        items, meta = service.filter_for_active_wallet(
            self.user, self.base.filter(provider="gemini")
        )
        self.assertTrue(meta.is_empty)
        self.assertEqual(items, [])

    def test_personal_key_independent_of_deployment(self):
        UserProviderAPIKey._base_manager.update_or_create(
            user=self.user, provider="gemini", defaults={"api_key": "personal"}
        )
        with patch.object(
            service,
            "resolve_active_wallet",
            return_value=ResolvedWallet(type=Wallet.BYO),
        ):
            self.assertEqual(self.catalog(), {"gemini"})

    def test_litellm_does_not_require_system_credentials(self):
        with patch.object(
            service,
            "resolve_active_wallet",
            return_value=ResolvedWallet(type=Wallet.LITELLM),
        ), patch.object(
            service, "get_all_configured_providers", side_effect=AssertionError
        ):
            _, meta = service.filter_for_active_wallet(self.user, self.base)
        self.assertEqual(meta.type, Wallet.LITELLM)
