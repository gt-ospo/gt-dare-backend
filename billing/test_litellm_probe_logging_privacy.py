import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import httpx
from django.test import SimpleTestCase

from billing.litellm_probe import probe_litellm_connection


class CaptureLogs(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []
        self.setFormatter(logging.Formatter("%(name)s %(levelname)s %(message)s"))

    def emit(self, record):
        self.lines.append(self.format(record))


class LiteLLMProbeLoggingPrivacyTests(SimpleTestCase):
    def setUp(self):
        self.capture = CaptureLogs()
        self.root = logging.getLogger()
        self.old_root_level = self.root.level
        self.root.setLevel(logging.DEBUG)
        self.root.addHandler(self.capture)
        self.names = ["httpx", "httpcore.connection", "httpcore.proxy", "httpcore.socks", "httpcore.http11", "httpcore.http2"]
        self.old_levels = {name: logging.getLogger(name).level for name in self.names}
        for name in self.names:
            logging.getLogger(name).setLevel(logging.DEBUG)

    def tearDown(self):
        self.root.removeHandler(self.capture)
        self.root.setLevel(self.old_root_level)
        for name, level in self.old_levels.items():
            logging.getLogger(name).setLevel(level)

    def test_query_reason_and_traceback_do_not_leak_but_unrelated_request_logs(self):
        query_marker = "synthetic-query-secret"
        reason_marker = "synthetic-bearer-reason"
        unrelated_marker = "synthetic-unrelated-query"
        entered = threading.Event()
        release = threading.Event()
        urls = []

        def guarded_transport(request):
            urls.append(str(request.url))
            entered.set()
            if not release.wait(5):
                raise RuntimeError("synthetic synchronization timeout")
            try:
                raise ValueError(f"synthetic exception {reason_marker}")
            except ValueError:
                logging.getLogger("httpcore.http11").error(
                    "synthetic debug %s", reason_marker, exc_info=True, stack_info=True
                )
            return httpx.Response(
                401, request=request,
                extensions={"reason_phrase": request.headers["authorization"].encode()},
            )

        guarded = httpx.Client(transport=httpx.MockTransport(guarded_transport))
        unrelated = httpx.Client(
            transport=httpx.MockTransport(lambda request: httpx.Response(200, request=request))
        )
        base = f"https://gateway.invalid/v1?token={query_marker}"
        try:
            with patch("billing.litellm_probe.httpx.get", side_effect=guarded.get):
                with ThreadPoolExecutor(max_workers=1) as pool:
                    future = pool.submit(probe_litellm_connection, base, reason_marker)
                    self.assertTrue(entered.wait(5))
                    unrelated.get(f"https://other.invalid/v1?token={unrelated_marker}")
                    release.set()
                    result = future.result(timeout=5)
        finally:
            release.set()
            guarded.close()
            unrelated.close()
        self.assertFalse(result.ok)
        self.assertIn("HTTP 401", result.error)
        # The existing URL construction is deliberately unchanged by log redaction.
        self.assertEqual(urls, [base + "/v1/models"])
        logs = "\n".join(self.capture.lines)
        self.assertNotIn(query_marker, logs)
        self.assertNotIn(reason_marker, logs)
        self.assertNotIn("Traceback", logs)
        self.assertIn(unrelated_marker, logs)
        self.assertIn("details omitted", logs)

    def test_successful_models_and_optional_metadata_error_do_not_log_bearer(self):
        marker = "synthetic-metadata-bearer"
        requests = []
        def transport(request):
            requests.append(str(request.url))
            if request.url.path.endswith("/models"):
                return httpx.Response(200, request=request, json={"data": [{"id": "chat"}]})
            return httpx.Response(
                401, request=request,
                extensions={"reason_phrase": request.headers["authorization"].encode()},
            )
        client = httpx.Client(transport=httpx.MockTransport(transport))
        try:
            with patch("billing.litellm_probe.httpx.get", side_effect=client.get):
                result = probe_litellm_connection("https://gateway.invalid/v1", marker)
        finally:
            client.close()
        self.assertTrue(result.ok)
        self.assertEqual(result.model_names, ["chat"])
        self.assertEqual(requests, ["https://gateway.invalid/v1/models", "https://gateway.invalid/model/info"])
        self.assertNotIn(marker, "\n".join(self.capture.lines))

    def test_existing_url_validation_accepts_query_and_userinfo(self):
        from billing.api.serializers import (
            LiteLLMKeyCreateSerializer,
            LiteLLMTestRequestSerializer,
        )

        for base in (
            "https://gateway.example/v1?token=synthetic-query",
            "https://synthetic-user:synthetic-password@gateway.example/v1",
        ):
            for serializer_class in (LiteLLMTestRequestSerializer, LiteLLMKeyCreateSerializer):
                with self.subTest(base=base, serializer=serializer_class.__name__):
                    serializer = serializer_class(
                        data={"base_url": base, "api_key": "synthetic-api-key", "label": "Synthetic"}
                    )
                    self.assertTrue(serializer.is_valid(), serializer.errors)
                    self.assertEqual(serializer.validated_data["base_url"], base)
