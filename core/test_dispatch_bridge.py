"""Regressions for model routing and its per-turn wallet snapshot."""

from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from asgiref.sync import async_to_sync
from django.test import TestCase

from billing.constants import (
    LITELLM_SPEND_LIMIT_REACHED,
    UserWalletPreferenceTypeChoice,
)
from billing.exceptions import PaymentRequiredError
from billing.gateway_report import gateway_user_id
from billing.models import GroupWallet
from billing.test_spend_caps import (
    make_group_key,
    make_personal_key,
    make_user,
    record_spend,
)
from core.services.dtos import LLMQueryRequest, ResolvedDispatchCredentials
from core.services.dtos.llm_descriptor_dto import LLMDescriptor
from core.services.llm_service import LLMService
from core.services.turn_dispatch_snapshot import (
    TurnDispatchSnapshot,
    capture_turn_dispatch,
)
from feature_flags.models import FeatureFlag
from users.models import AccessCodeGroup


class DispatchBridgeTests(TestCase):
    def setUp(self):
        self.user = make_user("dispatch-bridge@example.invalid")
        self.key = make_personal_key(self.user)
        FeatureFlag.objects.update_or_create(
            key="enable_litellm_wallet", defaults={"default_enabled": True}
        )
        self.descriptor = LLMDescriptor.from_litellm(
            self.key, "synthetic-model", "custom"
        )
        self.snapshot = capture_turn_dispatch(self.user, self.descriptor)
        self.model = self.descriptor.to_dispatch_handle()
        self.message = SimpleNamespace(
            _dispatch_snapshot=self.snapshot,
            litellm_key_id=self.key.pk,
            litellm_model_name="synthetic-model",
        )
        self.request = LLMQueryRequest(
            message="Synthetic request",
            user=self.user,
            llm=self.model,
            message_obj=self.message,
        )
        self.service = LLMService.__new__(LLMService)

    def test_selected_gateway_snapshot_preserves_resolver_attribution(self):
        self.assertEqual(
            str(self.snapshot.credentials.litellm_key_id), str(self.key.pk)
        )
        self.assertEqual(
            self.snapshot.credentials.gateway_user, gateway_user_id(self.user)
        )
        self.assertNotIn(self.key.api_key, repr(self.snapshot))
        self.service._resolve_llm = AsyncMock(return_value=self.model)
        self.service._code_sandbox_scope = Mock(return_value=None)
        self.service._build_messages_for_request = AsyncMock(return_value=[])
        self.service._process_media_files = AsyncMock(return_value=[])
        self.service.tool_fetcher = SimpleNamespace(
            get_all_tools=AsyncMock(return_value=[])
        )
        self.service._append_web_tools = Mock(return_value=[])
        provider = object()
        with patch(
            "core.services.llm_service.CustomLLMService", return_value=provider
        ) as factory:
            prepared = async_to_sync(self.service.prepare_chat)(self.request)
        factory.assert_called_once()
        self.assertEqual(factory.call_args.kwargs["litellm_key_id"], str(self.key.pk))
        self.assertEqual(
            factory.call_args.kwargs["gateway_user"], gateway_user_id(self.user)
        )
        self.service._code_sandbox_scope.assert_called_once_with(self.request, provider)
        self.assertIs(prepared.ai_service, provider)

    def test_mismatched_or_unbound_snapshot_is_rejected_before_provider_creation(self):
        unbound = TurnDispatchSnapshot(
            ResolvedDispatchCredentials(api_key="synthetic-only")
        )
        cases = (
            (
                SimpleNamespace(pk=self.user.pk + 1),
                self.model,
                self.snapshot,
                self.key.pk,
                "synthetic-model",
            ),
            (
                self.user,
                SimpleNamespace(provider="custom", identifier="other"),
                self.snapshot,
                self.key.pk,
                "synthetic-model",
            ),
            (
                self.user,
                SimpleNamespace(provider="openai", identifier="synthetic-model"),
                self.snapshot,
                self.key.pk,
                "synthetic-model",
            ),
            (self.user, self.model, self.snapshot, self.key.pk, "other"),
            (self.user, self.model, unbound, self.key.pk, "synthetic-model"),
        )
        for user, model, snapshot, key_id, model_name in cases:
            with self.subTest(
                user=user, model=model, snapshot=snapshot, model_name=model_name
            ):
                message = SimpleNamespace(
                    _dispatch_snapshot=snapshot,
                    litellm_key_id=key_id,
                    litellm_model_name=model_name,
                )
                request = replace(
                    self.request, user=user, llm=model, message_obj=message
                )
                with patch("core.services.llm_service.CustomLLMService") as factory:
                    with self.assertRaises(ValueError):
                        async_to_sync(self.service._get_request_ai_service)(
                            model, request
                        )
                    factory.assert_not_called()

    def test_bot_without_snapshot_uses_bot_resolver(self):
        conversation = SimpleNamespace(bot_id=42, user=None)
        request = LLMQueryRequest(
            message="Synthetic bot request",
            conversation=conversation,
            message_obj=self.message,
        )
        del self.message._dispatch_snapshot
        creds = ResolvedDispatchCredentials(
            api_key="synthetic-bot",
            base_url="https://example.invalid/v1",
            wallet_type=UserWalletPreferenceTypeChoice.LITELLM,
            litellm_key_id=str(self.key.pk),
            gateway_user="synthetic-owner",
        )
        with patch(
            "core.services.llm_service.get_chat_dispatch_credentials",
            new=AsyncMock(return_value=creds),
        ) as resolve, patch("core.services.llm_service.CustomLLMService") as factory:
            async_to_sync(self.service._get_request_ai_service)(self.model, request)
        resolve.assert_awaited_once_with(
            "custom",
            None,
            bot_id=42,
            litellm_model_ref=self.descriptor.litellm_model_ref,
        )
        self.assertEqual(factory.call_args.kwargs["gateway_user"], "synthetic-owner")

    def test_native_snapshot_keeps_legacy_positional_factory(self):
        model = SimpleNamespace(provider="openai", identifier="synthetic-native")
        creds = ResolvedDispatchCredentials(
            api_key="synthetic-native-key",
            wallet_type=UserWalletPreferenceTypeChoice.DARE,
        )
        descriptor = SimpleNamespace(
            is_synthetic=False, provider=model.provider, identifier=model.identifier
        )
        with patch(
            "core.services.turn_dispatch_snapshot.get_dispatch_credentials_for_user_sync",
            return_value=creds,
        ):
            snapshot = capture_turn_dispatch(self.user, descriptor)
        with patch("core.services.llm_service.OpenAIService") as native, patch(
            "core.services.llm_service.CustomLLMService"
        ) as custom:
            async_to_sync(self.service._get_ai_service)(model, self.user, snapshot)
        native.assert_called_once_with(llm=model, api_key="synthetic-native-key")
        custom.assert_not_called()

    def test_setup_failure_closes_client_and_preserves_original_error(self):
        provider = SimpleNamespace(
            close=AsyncMock(side_effect=RuntimeError("synthetic close error"))
        )
        self.service._resolve_llm = AsyncMock(return_value=self.model)
        self.service._code_sandbox_scope = Mock(
            side_effect=RuntimeError("synthetic setup failure")
        )
        with patch(
            "core.services.llm_service.CustomLLMService", return_value=provider
        ), patch("core.services.llm_service.logger.warning") as log:
            with self.assertRaisesRegex(RuntimeError, "synthetic setup failure"):
                async_to_sync(self.service.prepare_chat)(self.request)
        provider.close.assert_awaited_once()
        self.assertNotIn("synthetic close error", str(log.call_args))

    def test_group_gateway_attribution_and_spend_limit(self):
        group = AccessCodeGroup.objects.create(
            access_code="SYNTHETIC-BRIDGE", max_capacity=8
        )
        GroupWallet.objects.create(group=group, litellm_member_cap=Decimal("2"))
        key = make_group_key(group, self.user)
        member = make_user("dispatch-member@example.invalid", group)
        descriptor = LLMDescriptor.from_litellm(key, "synthetic-model", "custom")
        record_spend(member, key, "1")
        creds = capture_turn_dispatch(member, descriptor).credentials
        self.assertEqual(str(creds.litellm_key_id), str(key.pk))
        self.assertEqual(creds.gateway_user, gateway_user_id(member))
        record_spend(member, key, "2")
        with self.assertRaises(PaymentRequiredError) as raised:
            capture_turn_dispatch(member, descriptor)
        self.assertEqual(raised.exception.code, LITELLM_SPEND_LIMIT_REACHED)
