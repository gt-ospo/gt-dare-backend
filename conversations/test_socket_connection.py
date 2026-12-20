"""Synthetic same-user HTTP and namespace connection regression tests."""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import jwt
import socketio
from allauth.account.models import EmailAddress
from asgiref.sync import async_to_sync
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, TransactionTestCase, override_settings
from rest_framework_simplejwt.tokens import RefreshToken

from conversations.namespaces.chat import ChatNamespace
from conversations.namespaces.workflow import WorkflowNamespace


@override_settings(
    SECRET_KEY="synthetic-legacy-key-only-for-this-test",
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
)
class OrdinarySocketConnectionTests(TransactionTestCase):
    """No real network, remote user, group/approval policy or account transitions."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            email="socket-regression@example.invalid",
            password="synthetic-password",
            is_active=True,
        )
        EmailAddress.objects.create(
            user=self.user, email=self.user.email, verified=True, primary=True
        )
        self.client = Client()

    def _exercise_connection(self, namespace_class, module, token):
        async def connect():
            namespace = namespace_class()
            with patch(
                f"conversations.namespaces.{module}.sio.enter_room",
                new_callable=AsyncMock,
            ) as enter:
                self.assertTrue(
                    await namespace.on_connect("synthetic-sid", {}, {"token": token})
                )
                self.assertEqual(
                    namespace.sessions["synthetic-sid"]["user"].pk, self.user.pk
                )
                room = (
                    f'{"user" if module == "chat" else "workflow_user"}_{self.user.pk}'
                )
                enter.assert_awaited_once_with(
                    "synthetic-sid", room, namespace=f"/{module}"
                )
                with patch.object(
                    socketio.AsyncNamespace,
                    "trigger_event",
                    new_callable=AsyncMock,
                    return_value={"synthetic": "ok"},
                ) as parent:
                    self.assertEqual(
                        await namespace.trigger_event(
                            "synthetic_event", "synthetic-sid", {}
                        ),
                        {"synthetic": "ok"},
                    )
                    parent.assert_awaited_once()

        async_to_sync(connect)()

    def test_http_login_and_refresh_connect_same_user(self):
        login = self.client.post(
            "/users/api/dj-rest-auth/login/",
            data={"email": self.user.email, "password": "synthetic-password"},
            content_type="application/json",
        )
        self.assertEqual(login.status_code, 200)
        tokens = login.json()
        self.assertTrue(tokens.get("access"))
        cookie = settings.REST_AUTH["JWT_AUTH_REFRESH_COOKIE"]
        self.assertTrue(login.cookies[cookie]["httponly"])
        self.assertFalse(tokens.get("refresh"))
        refreshed = self.client.post(
            "/users/api/dj-rest-auth/token/refresh/",
            data={},
            content_type="application/json",
        )
        self.assertEqual(refreshed.status_code, 200)
        self.assertNotEqual(
            login.cookies[cookie].value, refreshed.cookies[cookie].value
        )
        for token in (tokens["access"], refreshed.json()["access"]):
            claims = jwt.decode(
                token,
                settings.SIMPLE_JWT["SIGNING_KEY"],
                algorithms=["HS256"],
                audience="dare",
            )
            self.assertEqual(claims["email"], self.user.email)
            for namespace, module in (
                (ChatNamespace, "chat"),
                (WorkflowNamespace, "workflow"),
            ):
                with self.subTest(module=module):
                    self._exercise_connection(namespace, module, token)

    def test_invalid_expired_refresh_and_old_format_are_refused(self):
        self.assertNotEqual(settings.SIMPLE_JWT["SIGNING_KEY"], settings.SECRET_KEY)
        refresh = RefreshToken.for_user(self.user)
        expired = refresh.access_token
        expired.set_exp(from_time=datetime.now(timezone.utc) - timedelta(days=2))
        old = jwt.encode(
            {
                "user_id": self.user.pk,
                "token_type": "access",
                "exp": datetime.now(timezone.utc) + timedelta(minutes=10),
            },
            settings.SECRET_KEY,
            algorithm="HS256",
        )

        async def reject(namespace_class, token):
            with self.assertRaises(socketio.exceptions.ConnectionRefusedError):
                await namespace_class().on_connect(
                    "synthetic-sid", {}, {"token": token}
                )

        for token in ("malformed", str(expired), str(refresh), old):
            for namespace in (ChatNamespace, WorkflowNamespace):
                with self.subTest(namespace=namespace.__name__):
                    async_to_sync(reject)(namespace, token)

    def test_missing_auth_is_refused(self):
        async def reject(namespace_class):
            with self.assertRaises(socketio.exceptions.ConnectionRefusedError):
                await namespace_class().on_connect("synthetic-sid", {}, None)

        for namespace in (ChatNamespace, WorkflowNamespace):
            with self.subTest(namespace=namespace.__name__):
                async_to_sync(reject)(namespace)
