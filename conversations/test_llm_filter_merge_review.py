from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from billing.litellm_models_service import CachedProbe
from billing.litellm_probe import ProbedModel
from conversations.services import llm_filter_service as service
from core.services.dtos.llm_descriptor_dto import (
    litellm_picker_id,
    split_litellm_picker_id,
)


class ModelFilterMergeTests(SimpleTestCase):
    def result(self, models, stale=False):
        key = SimpleNamespace(pk="key-7", label="Synthetic")
        with patch(
            "conversations.services.llm_filter_service.litellm_models_service.list_models",
            return_value=CachedProbe(models, stale, None),
        ):
            return service._filter_for_litellm(key)

    def test_mixed_metadata_id_roundtrip_and_upstream_capabilities(self):
        models = [
            ProbedModel("vendor:chat:v1", True),
            ProbedModel("embed", False),
            ProbedModel("unknown", None),
            SimpleNamespace(name="old-cache"),
        ]
        with patch(
            "conversations.services.llm_filter_service.gateway_web_search",
            side_effect=lambda name: "synthetic" if name == "vendor:chat:v1" else None,
        ):
            entries, meta = self.result(models, stale=True)
        self.assertEqual(
            [entry["name"] for entry in entries],
            ["vendor:chat:v1", "unknown", "old-cache"],
        )
        first = entries[0]
        self.assertEqual(first["id"], litellm_picker_id("key-7", "vendor:chat:v1"))
        self.assertEqual(split_litellm_picker_id(first["id"]), ("key-7", "vendor:chat:v1"))
        self.assertEqual(first["identifier"], "vendor:chat:v1")
        self.assertEqual(first["provider"], "custom")
        self.assertTrue(first["supports_web_search"])
        self.assertTrue(meta.supports_web_search)
        self.assertTrue(meta.stale_probe)
        self.assertFalse(meta.is_empty)
        self.assertFalse(meta.supports_image_generation)
        self.assertFalse(meta.supports_audio_transcription)
        self.assertFalse(meta.supports_structured_output)
        self.assertEqual(meta.providers, ["custom"])

    def test_no_chat_models_and_failed_or_missing_key_remain_distinct(self):
        entries, meta = self.result([ProbedModel("embed", False)], stale=True)
        self.assertEqual(entries, [])
        self.assertTrue(meta.is_empty)
        self.assertIsNone(meta.empty_reason)
        self.assertTrue(meta.stale_probe)
        self.assertFalse(meta.supports_web_search)
        _, empty = self.result([])
        self.assertEqual(empty.empty_reason, service.EMPTY_PROBE_FAILED)
        _, missing = service._filter_for_litellm(None)
        self.assertEqual(missing.empty_reason, service.EMPTY_TARGET_KEY_DELETED)

    def test_scope_and_picker_parsers_keep_upstream_contract(self):
        self.assertEqual(service.parse_scope("active").kind, "active")
        self.assertIsNone(service.parse_scope("bot:new").bot_id)
        self.assertEqual(service.parse_scope("bot:12").bot_id, 12)
        for invalid in ("", "bogus", "bot:nope", "bot:1:2"):
            self.assertIsNone(service.parse_scope(invalid))
        for invalid in ("litellm::name", "litellm:key:", "name"):
            self.assertIsNone(split_litellm_picker_id(invalid))
        self.assertEqual(
            split_litellm_picker_id("litellm:k:part:rest"), ("k", "part:rest")
        )

    def test_saved_sponsored_reference_uses_string_parser_and_sponsor(self):
        key = SimpleNamespace(pk="key-7", label="Team")
        ref = "litellm:key-7:vendor:chat:v1"
        with patch(
            "conversations.services.llm_filter_service.sponsored_litellm_key",
            return_value=key,
        ):
            entry = service._saved_entry(SimpleNamespace(), SimpleNamespace(), None, ref)
        self.assertEqual(entry["id"], ref)
        self.assertEqual(entry["name"], "vendor:chat:v1")
        self.assertEqual(entry["paid_by"], service.PAID_BY_OWNER)
        self.assertEqual(entry["sponsor_key_label"], "Team")
