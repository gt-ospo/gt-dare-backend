"""Synthetic dispatch refusal; no providers or real accounts."""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from asgiref.sync import async_to_sync
from django.test import SimpleTestCase, TransactionTestCase

from billing.constants import LITELLM_SPEND_LIMIT_REACHED
from billing.exceptions import BotModelUnavailable, PaymentRequiredError
from billing.models import GroupWallet
from billing.test_spend_caps import activate, make_group_key, make_user, record_spend
from conversations.constants import ErrorCode
from conversations.services.message_coordinator import (
    BOT_OWNER_ALLOWANCE_USED,
    MessageCoordinator,
)
from feature_flags.models import FeatureFlag
from users.constants import AuthSourceChoice
from users.models import AccessCodeGroup


class PaymentMappingCompatibility(SimpleTestCase):
    def setUp(self):
        self.coordinator = MessageCoordinator.__new__(MessageCoordinator)
        self.coordinator.user = SimpleNamespace(pk=1)
        self.coordinator.conversation = SimpleNamespace(bot_id=None)
        self.coordinator.send_error = AsyncMock()
        self.descriptor = SimpleNamespace(
            provider="custom", litellm_model_ref="synthetic"
        )

    def precheck(self, error):
        with patch(
            "conversations.services.message_coordinator.get_chat_dispatch_credentials",
            new=AsyncMock(side_effect=error),
        ):
            return async_to_sync(self.coordinator._reject_if_undispatchable)(
                self.descriptor
            )

    def test_existing_personal_and_bot_allowance_messages_preserved(self):
        error = PaymentRequiredError(
            "synthetic allowance",
            code=LITELLM_SPEND_LIMIT_REACHED,
            details={"synthetic": "detail"},
        )
        self.assertTrue(self.precheck(error))
        self.coordinator.send_error.assert_awaited_once_with(
            ErrorCode.SPEND_LIMIT_REACHED,
            "synthetic allowance",
            {"synthetic": "detail"},
        )
        self.coordinator.send_error.reset_mock()
        self.coordinator.conversation.bot_id = 123
        self.assertTrue(self.precheck(error))
        self.coordinator.send_error.assert_awaited_once_with(
            ErrorCode.SPEND_LIMIT_REACHED,
            str(BOT_OWNER_ALLOWANCE_USED),
            {"synthetic": "detail"},
        )

    def test_unknown_payment_and_bot_unavailable_mapping_preserved(self):
        self.assertTrue(
            self.precheck(
                PaymentRequiredError("synthetic", code="UNRECOGNIZED", details={})
            )
        )
        self.coordinator.send_error.assert_awaited_once_with(
            ErrorCode.INSUFFICIENT_BALANCE, "synthetic", {}
        )
        self.coordinator.send_error.reset_mock()
        error = BotModelUnavailable("synthetic unavailable")
        self.assertTrue(self.precheck(error))
        self.coordinator.send_error.assert_awaited_once_with(
            ErrorCode.BOT_MODEL_UNAVAILABLE, str(error)
        )


class ActualSnapshotCap(TransactionTestCase):
    def test_actual_group_cap_during_capture_refuses_before_messages(self):
        # Earlier transaction tests can flush the migration's wallet flag.
        FeatureFlag.objects.update_or_create(
            key="enable_litellm_wallet", defaults={"default_enabled": True}
        )
        owner = make_user("owner@example.invalid")
        group = AccessCodeGroup.objects.create(
            access_code="SYNTHETIC-CAP", max_capacity=3
        )
        GroupWallet.objects.create(group=group, litellm_member_cap=Decimal("2"))
        key = make_group_key(group, owner)
        user = make_user("member@example.invalid", group)
        activate(user, key)
        record_spend(user, key, "2")
        descriptor = SimpleNamespace(
            is_synthetic=False,
            is_audio_transcriber=False,
            provider="custom",
            to_dispatch_handle=Mock(return_value=object()),
        )
        coordinator = MessageCoordinator.__new__(MessageCoordinator)
        coordinator.user = user
        coordinator.conversation = SimpleNamespace(
            id=5, source=AuthSourceChoice.DARE, bot_id=None, assessment_id=None
        )
        coordinator.send_error = AsyncMock()
        coordinator._ensemble_for_turn = AsyncMock(return_value=None)
        coordinator._get_descriptor = AsyncMock(return_value=descriptor)
        coordinator._reject_if_undispatchable = AsyncMock()
        coordinator.conversation_service = SimpleNamespace(create_message=AsyncMock())
        result = async_to_sync(coordinator.handle_new_message)({"message": "synthetic"})
        self.assertIsNone(result)
        args = coordinator.send_error.await_args.args
        self.assertEqual(args[0], ErrorCode.SPEND_LIMIT_REACHED)
        self.assertTrue(args[1])
        self.assertIsInstance(args[2], dict)
        coordinator._reject_if_undispatchable.assert_not_awaited()
        coordinator.conversation_service.create_message.assert_not_awaited()
