"""Synthetic, loopback-only tests for custom model gateway transport."""

import datetime
import ipaddress
import os
import socket
import ssl
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import certifi
from asgiref.sync import async_to_sync
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from django.db import DatabaseError
from django.test import SimpleTestCase
from openai import APIConnectionError, APIStatusError

from conversations.models import LLM
from core.services.custom_llm_service import CustomLLMService


class _ModelsHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.requests += 1
        if getattr(self.server, "redirect_to", None):
            self.send_response(302)
            self.send_header("Location", self.server.redirect_to)
            self.end_headers()
            return
        body = b'{"data": [], "object": "list"}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("x-litellm-key-spend", "0.75")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


class SpinGatewayTransportTests(SimpleTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name(
            [x509.NameAttribute(NameOID.COMMON_NAME, "spin.pace.gatech.edu")]
        )
        now = datetime.datetime.now(datetime.timezone.utc)
        certificate = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=1))
            .not_valid_after(now + datetime.timedelta(hours=1))
            .add_extension(
                x509.BasicConstraints(ca=True, path_length=None), critical=True
            )
            .add_extension(
                x509.SubjectAlternativeName(
                    [
                        x509.DNSName("spin.pace.gatech.edu"),
                        x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                    ]
                ),
                critical=False,
            )
            .sign(key, hashes.SHA256())
        )
        self.ca_file = Path(directory.name, "cert.pem")
        private_key = Path(directory.name, "key.pem")
        self.ca_file.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
        private_key.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _ModelsHandler)
        self.server.requests = 0
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(self.ca_file), str(private_key))
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.original_lookup = socket.getaddrinfo
        self.llm = LLM(name="synthetic", identifier="synthetic", provider="custom")

    def lookup(self, host, *args, **kwargs):
        if host in (
            "spin.pace.gatech.edu",
            b"spin.pace.gatech.edu",
            "spin.pace.gatech.edu.",
            b"spin.pace.gatech.edu.",
        ):
            host = "127.0.0.1"
        elif host not in ("127.0.0.1", b"127.0.0.1", "localhost", b"localhost"):
            raise socket.gaierror("Synthetic test permits loopback only")
        return self.original_lookup(host, *args, **kwargs)

    def request(self, ca_file, host="spin.pace.gatech.edu", **kwargs):
        endpoint = f"https://{host}:{self.server.server_port}/v1"
        with patch.dict(
            os.environ,
            {
                "SSL_CERT_FILE": str(ca_file),
                "NO_PROXY": "spin.pace.gatech.edu,spin.pace.gatech.edu.",
                "no_proxy": "spin.pace.gatech.edu,spin.pace.gatech.edu.",
            },
        ), patch("socket.getaddrinfo", side_effect=self.lookup):
            service = CustomLLMService(
                self.llm, api_key="synthetic-only", base_url=endpoint, **kwargs
            )
            service.client.max_retries = 0
            try:
                response = async_to_sync(service.client.models.list)()
                return response, service._attribution()
            finally:
                async_to_sync(service.client.close)()

    def test_untrusted_certificate_is_rejected_before_request(self):
        with self.assertRaises(APIConnectionError) as error:
            self.request(certifi.where())
        self.assertIn("CERTIFICATE_VERIFY_FAILED", str(error.exception.__cause__))
        self.assertEqual(self.server.requests, 0)

    def test_trusted_gateway_reports_spend_and_preserves_attribution(self):
        with patch(
            "core.services.custom_llm_service.record_gateway_key_report"
        ) as record:
            response, attribution = self.request(
                self.ca_file,
                litellm_key_id="synthetic-key",
                gateway_user="synthetic-user",
            )
        self.assertEqual(response.data, [])
        self.assertEqual(self.server.requests, 1)
        self.assertEqual(attribution, {"user": "synthetic-user"})
        self.assertEqual(record.call_args.args[0], "synthetic-key")
        self.assertEqual(str(record.call_args.args[1].spend), "0.75")

    def test_spin_model_variants_keep_gateway_attribution(self):
        for model_name in ("gemma-4-26B", "gemma-4-26B-long"):
            with self.subTest(model_name=model_name):
                model = LLM(name=model_name, identifier=model_name, provider="custom")
                service = CustomLLMService(
                    model,
                    api_key="synthetic-only",
                    base_url="https://spin.pace.gatech.edu:4000/v1",
                    litellm_key_id="synthetic-key",
                    gateway_user="synthetic-user",
                )
                try:
                    self.assertEqual(service.model, model_name)
                    self.assertEqual(
                        service._build_chat_completion_params([], 10, 0.2)["user"],
                        "synthetic-user",
                    )
                    self.assertEqual(
                        len(service.client._client.event_hooks["response"]), 1
                    )
                finally:
                    async_to_sync(service.client.close)()

    def test_report_storage_failure_does_not_break_successful_response(self):
        with self.assertLogs("core.services.custom_llm_service", level="ERROR"), patch(
            "core.services.custom_llm_service.record_gateway_key_report",
            side_effect=DatabaseError("synthetic-only"),
        ):
            response, _ = self.request(self.ca_file, litellm_key_id="synthetic-key")
        self.assertEqual(response.data, [])
        self.assertEqual(self.server.requests, 1)

    def test_spin_http_and_trailing_dot_http_are_rejected(self):
        for host in ("spin.pace.gatech.edu", "SPIN.PACE.GATECH.EDU."):
            with self.subTest(host=host):
                with self.assertRaises(ValueError):
                    CustomLLMService(
                        self.llm, api_key="synthetic-only", base_url=f"http://{host}/v1"
                    )

    def test_trailing_dot_uses_verified_tls(self):
        with self.assertRaises(APIConnectionError):
            self.request(certifi.where(), host="spin.pace.gatech.edu.")
        self.assertEqual(self.server.requests, 0)
        response, _ = self.request(self.ca_file, host="spin.pace.gatech.edu.")
        self.assertEqual(response.data, [])
        self.assertEqual(self.server.requests, 1)

    def test_gateway_response_does_not_follow_cross_host_http_redirect(self):
        target = ThreadingHTTPServer(("127.0.0.1", 0), _ModelsHandler)
        target.requests = 0
        thread = threading.Thread(target=target.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(target.server_close)
        self.addCleanup(target.shutdown)
        self.server.redirect_to = f"http://127.0.0.1:{target.server_port}/v1/models"
        with self.assertRaises(APIStatusError):
            self.request(self.ca_file)
        self.assertEqual(self.server.requests, 1)
        self.assertEqual(target.requests, 0)
