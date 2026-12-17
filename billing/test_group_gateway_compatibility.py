from types import SimpleNamespace
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from billing.litellm_key_service import background_model_options, set_background_model
from billing.litellm_probe import LiteLLMProbeResult, ProbedModel
from billing.models import GroupWallet, LiteLLMKey
from billing.test_spend_caps import make_group_key, make_user
from users.models import AccessCodeGroup


class GroupGatewayCompatibilityTests(TestCase):
    def setUp(self):
        self.owner = make_user("owner-gateway-test@example.invalid")
        self.group = AccessCodeGroup.objects.create(
            access_code="GATEWAY-TEST", max_capacity=50, group_owner=self.owner
        )
        self.wallet = GroupWallet.objects.create(group=self.group)
        self.key = make_group_key(self.group, self.owner)
        self.member = make_user("member-gateway-test@example.invalid", self.group)
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    def models_url(self, key):
        return (
            f"/api/billing/group-wallets/{self.wallet.pk}/"
            f"gateway-keys/{key.pk}/models/"
        )

    def key_url(self, key):
        return f"/api/billing/group-wallets/{self.wallet.pk}/gateway-keys/{key.pk}/"

    @patch("billing.litellm_models_service.probe_litellm_connection")
    def test_chat_subset_preserves_full_catalog_and_legacy_unknown(self, probe):
        probe.return_value = LiteLLMProbeResult(
            ok=True,
            models=[
                ProbedModel("gemma-4-26B"),
                ProbedModel("gemma-4-26B-long"),
                ProbedModel("embeddinggemma-2", supports_chat=False),
                ProbedModel("Nemotron-3.5-Embed-8B", supports_chat=False),
                SimpleNamespace(name="legacy-unknown"),
            ],
        )
        response = self.client.get(self.models_url(self.key))
        self.assertEqual(response.status_code, 200, response.data)
        body = response.json()
        self.assertTrue(body["ok"])
        self.assertEqual(len(body["models"]), 5)
        self.assertEqual(
            set(body["chatModels"]),
            {"gemma-4-26B", "gemma-4-26B-long", "legacy-unknown"},
        )
        self.assertNotIn("embeddinggemma-2", body["recommendedModels"])
        rejected = self.client.patch(
            self.key_url(self.key),
            {"backgroundModel": "embeddinggemma-2"},
            format="json",
        )
        self.assertEqual(rejected.status_code, 400)
        accepted = self.client.patch(
            self.key_url(self.key),
            {"backgroundModel": "legacy-unknown"},
            format="json",
        )
        self.assertEqual(accepted.status_code, 200, accepted.data)
        self.key.refresh_from_db()
        self.assertEqual(self.key.background_model, "legacy-unknown")

    @patch("billing.litellm_models_service.probe_litellm_connection")
    def test_embedding_only_and_failed_probe_are_safe(self, probe):
        probe.return_value = LiteLLMProbeResult(
            ok=True, models=[ProbedModel("embeddinggemma-2", supports_chat=False)]
        )
        response = self.client.get(self.models_url(self.key))
        self.assertEqual(response.status_code, 200, response.data)
        body = response.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["models"], ["embeddinggemma-2"])
        self.assertEqual(body["chatModels"], [])
        cache.clear()
        probe.return_value = LiteLLMProbeResult(ok=False, error="synthetic outage")
        response = self.client.get(self.models_url(self.key))
        self.assertEqual(response.status_code, 200, response.data)
        body = response.json()
        self.assertFalse(body["ok"])
        self.assertEqual(body["models"], [])
        self.assertEqual(body["chatModels"], [])
        self.assertEqual(body["error"], "synthetic outage")

    @patch("billing.litellm_models_service.list_models")
    def test_existing_selection_survives_an_unavailable_gateway(self, probe):
        self.key.background_model = "old-nonchat"
        self.key.save(update_fields=["background_model", "updated_at"])
        response = self.client.patch(
            self.key_url(self.key),
            {"backgroundModel": "old-nonchat"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.key.refresh_from_db()
        self.assertEqual(self.key.background_model, "old-nonchat")
        probe.assert_not_called()

    @patch("billing.litellm_models_service.list_models")
    def test_old_cached_models_remain_available(self, probe):
        probe.return_value = SimpleNamespace(
            models=[SimpleNamespace(name="legacy-unknown")], error=None
        )
        self.assertEqual(
            background_model_options(self.key).chat_models, ["legacy-unknown"]
        )

    @patch("billing.litellm_models_service.probe_litellm_connection")
    def test_owner_cannot_access_another_groups_key(self, probe):
        other_owner = make_user("other-gateway-test@example.invalid")
        other_group = AccessCodeGroup.objects.create(
            access_code="OTHER-GATEWAY", max_capacity=5, group_owner=other_owner
        )
        foreign = make_group_key(other_group, other_owner)
        self.assertEqual(self.client.get(self.models_url(foreign)).status_code, 404)
        probe.assert_not_called()

    @patch("billing.litellm_models_service.probe_litellm_connection")
    def test_member_cannot_list_or_change_group_model(self, probe):
        original = self.key.background_model
        self.client.force_authenticate(self.member)
        self.assertEqual(self.client.get(self.models_url(self.key)).status_code, 404)
        response = self.client.patch(
            self.key_url(self.key), {"backgroundModel": "chat"}, format="json"
        )
        self.assertEqual(response.status_code, 404)
        self.key.refresh_from_db()
        self.assertEqual(self.key.background_model, original)
        probe.assert_not_called()

    @patch("billing.litellm_models_service.probe_litellm_connection")
    def test_superuser_can_list_and_change_group_model(self, probe):
        admin = make_user("superuser-gateway-test@example.invalid")
        admin.is_superuser = True
        admin.save(update_fields=["is_superuser"])
        self.client.force_authenticate(admin)
        probe.return_value = LiteLLMProbeResult(ok=True, models=[ProbedModel("chat")])
        self.assertEqual(self.client.get(self.models_url(self.key)).status_code, 200)
        response = self.client.patch(
            self.key_url(self.key), {"backgroundModel": "chat"}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.key.refresh_from_db()
        self.assertEqual(self.key.background_model, "chat")

    @patch("billing.litellm_models_service.probe_litellm_connection")
    def test_signed_out_user_cannot_list_or_change_group_model(self, probe):
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(self.models_url(self.key)).status_code, 401)
        response = self.client.patch(
            self.key_url(self.key), {"backgroundModel": "chat"}, format="json"
        )
        self.assertEqual(response.status_code, 401)
        probe.assert_not_called()

    @patch("billing.litellm_models_service.probe_litellm_connection")
    def test_empty_roster_never_exposes_models(self, probe):
        probe.return_value = LiteLLMProbeResult(ok=True, models=[])
        response = self.client.get(self.models_url(self.key))
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.json()["models"], [])
        self.assertEqual(response.json()["chatModels"], [])

    @patch("billing.litellm_models_service.list_models")
    def test_unchanged_stale_snapshot_does_not_override_newer_db_value(self, probe):
        self.key.background_model = "old"
        self.key.save(update_fields=["background_model", "updated_at"])
        stale = LiteLLMKey.objects.get(pk=self.key.pk)
        LiteLLMKey.objects.filter(pk=self.key.pk).update(background_model="new")
        result = set_background_model(stale, "old")
        self.assertEqual(result.background_model, "old")
        self.key.refresh_from_db()
        self.assertEqual(self.key.background_model, "new")
        probe.assert_not_called()
