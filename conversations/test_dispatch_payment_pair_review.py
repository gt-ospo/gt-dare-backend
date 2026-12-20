"""Synthetic coordinator checks for cap refusal during snapshot capture."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from asgiref.sync import async_to_sync
from django.test import SimpleTestCase

from billing.constants import LITELLM_SPEND_LIMIT_REACHED
from billing.exceptions import PaymentRequiredError
from conversations.constants import ErrorCode, ErrorMessage
from conversations.services.message_coordinator import MessageCoordinator
from core.services.api_key_service import ProviderKeyMissing
from users.constants import AuthSourceChoice


class PaymentCapturePairTests(SimpleTestCase):
    def setUp(self):
        self.coordinator = MessageCoordinator.__new__(MessageCoordinator)
        self.coordinator.user = SimpleNamespace(pk=1)
        self.enterContext(
            patch("assessments.services.lock.running_assessment_for", return_value=None)
        )
        self.coordinator.conversation = SimpleNamespace(
            id=5, source=AuthSourceChoice.DARE, bot_id=None, assessment_id=None
        )
        self.coordinator.send_error = AsyncMock()
        self.coordinator._ensemble_for_turn = AsyncMock(return_value=None)
        self.descriptor = SimpleNamespace(
            is_audio_transcriber=False, to_dispatch_handle=Mock(return_value=object())
        )
        self.coordinator._get_descriptor = AsyncMock(return_value=self.descriptor)
        self.coordinator._reject_if_undispatchable = AsyncMock()
        self.coordinator.conversation_service = SimpleNamespace(
            create_message=AsyncMock()
        )
        self.error = PaymentRequiredError(
            "synthetic allowance reached",
            code=LITELLM_SPEND_LIMIT_REACHED,
            details={"synthetic": "detail"},
        )

    def assert_refusal(self):
        self.coordinator.send_error.assert_awaited_once_with(
            ErrorCode.SPEND_LIMIT_REACHED,
            "synthetic allowance reached",
            {"synthetic": "detail"},
        )
        self.coordinator._reject_if_undispatchable.assert_not_awaited()
        self.coordinator.conversation_service.create_message.assert_not_awaited()

    def test_new_message_refuses_with_specific_cap_error_before_message_creation(self):
        with patch(
            "conversations.services.message_coordinator.capture_turn_dispatch",
            side_effect=self.error,
        ):
            result = async_to_sync(self.coordinator.handle_new_message)(
                {"message": "synthetic"}
            )
        self.assertIsNone(result)
        self.assert_refusal()

    def test_missing_provider_reports_actionable_error_before_creating_a_message(self):
        with patch(
            "conversations.services.message_coordinator.capture_turn_dispatch",
            side_effect=ProviderKeyMissing("technical provider details"),
        ):
            result = async_to_sync(self.coordinator.handle_new_message)(
                {"message": "synthetic"}
            )
        self.assertIsNone(result)
        self.coordinator.send_error.assert_awaited_once_with(
            ErrorCode.PROVIDER_NOT_CONFIGURED, ErrorMessage.PROVIDER_NOT_CONFIGURED
        )
        self.coordinator.conversation_service.create_message.assert_not_awaited()

    def test_regeneration_refuses_without_overwriting_message(self):
        message = SimpleNamespace(llm=None, message="existing synthetic answer")
        self.coordinator._get_preceding_user_message = AsyncMock(return_value=object())
        self.coordinator._prepare_regeneration_data = AsyncMock(
            return_value=(object(), {})
        )
        self.coordinator._clear_regeneration_run_state = AsyncMock()
        with patch(
            "conversations.services.message_coordinator.get_ai_message_by_id",
            new=AsyncMock(return_value=message),
        ), patch(
            "conversations.services.message_coordinator.LLMDescriptor.from_message",
            return_value=None,
        ), patch(
            "conversations.services.message_coordinator.capture_turn_dispatch",
            side_effect=self.error,
        ):
            result = async_to_sync(self.coordinator.handle_regenerate_response)(
                {"message_id": 8, "message": "synthetic"}
            )
        self.assertIsNone(result)
        self.assertEqual(message.message, "existing synthetic answer")
        self.coordinator._clear_regeneration_run_state.assert_not_awaited()
        self.assert_refusal()
