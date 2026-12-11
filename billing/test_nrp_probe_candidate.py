"""Offline characterization of the exact preview gateway probe; synthetic key only."""

import json
import os
import socket
import ssl
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import httpx
from django.test import SimpleTestCase
from billing.litellm_probe import probe_litellm_connection


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):
        self.server.seen.append(self.path)
        if self.server.redirect_to and self.path.endswith("/models"):
            self.send_response(302)
            self.send_header("Location", self.server.redirect_to)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"data": [{"id": "synthetic-model"}]}).encode())


class ProbeBaseline(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.cert = os.path.join(cls.temp.name, "cert.pem")
        key = os.path.join(cls.temp.name, "key.pem")
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                "1",
                "-keyout",
                key,
                "-out",
                cls.cert,
                "-subj",
                "/CN=127.0.0.1",
                "-addext",
                "subjectAltName=IP:127.0.0.1,DNS:ellm.nrp-nautilus.io",
            ],
            check=True,
            capture_output=True,
        )
        cls.servers = []
        for tls in (False, True):
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            server.seen = []
            server.redirect_to = None
            if tls:
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                ctx.load_cert_chain(cls.cert, key)
                server.socket = ctx.wrap_socket(server.socket, server_side=True)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            cls.servers.append((server, thread))
        cls.http, cls.https = (entry[0] for entry in cls.servers)

    @classmethod
    def tearDownClass(cls):
        for server, thread in cls.servers:
            server.shutdown()
            thread.join()
            server.server_close()
        cls.temp.cleanup()

    def setUp(self):
        for server, _ in self.servers:
            server.seen.clear()
            server.redirect_to = None

    def url(self, server, scheme):
        return f"{scheme}://127.0.0.1:{server.server_port}/v1"

    def test_untrusted_certificate_rejected_before_http(self):
        with patch.dict(
            os.environ,
            {"SSL_CERT_FILE": "/etc/ssl/certs/ca-certificates.crt", "NO_PROXY": "*"},
        ):
            result = probe_litellm_connection(
                self.url(self.https, "https"), "synthetic-key"
            )
        self.assertFalse(result.ok)
        self.assertEqual(self.https.seen, [])
        self.assertNotIn("synthetic-key", result.error)

    def test_trusted_certificate_and_metadata(self):
        with patch.dict(os.environ, {"SSL_CERT_FILE": self.cert, "NO_PROXY": "*"}):
            result = probe_litellm_connection(
                self.url(self.https, "https"), "synthetic-key"
            )
        self.assertTrue(result.ok)
        self.assertEqual(result.model_names, ["synthetic-model"])
        self.assertEqual(self.https.seen, ["/v1/models", "/model/info"])

    def test_https_redirect_not_followed(self):
        self.https.redirect_to = self.url(self.http, "http") + "/capture"
        with patch.dict(os.environ, {"SSL_CERT_FILE": self.cert, "NO_PROXY": "*"}):
            result = probe_litellm_connection(
                self.url(self.https, "https"), "synthetic-key"
            )
        self.assertFalse(result.ok)
        self.assertEqual(self.http.seen, [])

    def test_nrp_hostname_uses_tls_verification_with_local_mapping(self):
        real_lookup = socket.getaddrinfo

        def loopback_only(host, port, *args, **kwargs):
            if host != "ellm.nrp-nautilus.io":
                raise AssertionError("unexpected hostname in offline test")
            return real_lookup("127.0.0.1", port, *args, **kwargs)

        url = f"https://ellm.nrp-nautilus.io:{self.https.server_port}/v1"
        with patch("socket.getaddrinfo", side_effect=loopback_only):
            with patch.dict(
                os.environ,
                {
                    "SSL_CERT_FILE": "/etc/ssl/certs/ca-certificates.crt",
                    "NO_PROXY": "*",
                },
            ):
                self.assertFalse(probe_litellm_connection(url, "synthetic-key").ok)
            self.assertEqual(self.https.seen, [])
            with patch.dict(os.environ, {"SSL_CERT_FILE": self.cert, "NO_PROXY": "*"}):
                self.assertTrue(probe_litellm_connection(url, "synthetic-key").ok)
        self.assertEqual(self.https.seen, ["/v1/models", "/model/info"])

    def test_plain_http_currently_allowed_characterization(self):
        # Existing generic-gateway behavior, NOT a recommendation to use HTTP for NRP.
        with patch.dict(os.environ, {"NO_PROXY": "*"}):
            result = probe_litellm_connection(
                self.url(self.http, "http"), "synthetic-key"
            )
        self.assertTrue(result.ok)
        self.assertEqual(self.http.seen, ["/v1/models", "/model/info"])

    def test_spin_style_gateway_request_is_unchanged(self):
        request = httpx.Request("GET", "https://spin.example.test/v1/models")
        responses = [
            httpx.Response(200, request=request, json={"data": [{"id": "chat"}]}),
            httpx.Response(200, request=request, json={"data": []}),
        ]
        with patch("billing.litellm_probe.httpx.get", side_effect=responses) as get:
            result = probe_litellm_connection(
                "https://spin.example.test:4000/v1", "synthetic-key"
            )
        self.assertTrue(result.ok)
        self.assertEqual(result.model_names, ["chat"])
        self.assertEqual(
            get.call_args_list[0].args[0], "https://spin.example.test:4000/v1/models"
        )
        self.assertEqual(
            get.call_args_list[1].args[0], "https://spin.example.test:4000/model/info"
        )
        self.assertFalse(get.call_args_list[1].kwargs["follow_redirects"])


class NRPProbePolicy(SimpleTestCase):
    def test_unsafe_nrp_variants_never_request(self):
        urls = [
            "http://ellm.nrp-nautilus.io/v1",
            "http://ELLM.NRP-NAUTILUS.IO./v1",
            "http://ellm。nrp-nautilus.io/v1",
            "https://ellm%2enrp-nautilus.io/v1",
            "https://user:secret@ellm.nrp-nautilus.io/v1",
            "https://ellm.nrp-nautilus.io/v1?token=secret",
            "https://ellm.nrp-nautilus.io/v1#secret",
            "https://ellm.nrp-nautilus.io:bad/v1",
        ]
        for url in urls:
            with self.subTest(url=url), patch(
                "billing.litellm_probe._get_without_sensitive_logs"
            ) as request:
                result = probe_litellm_connection(url, "synthetic-key")
                self.assertFalse(result.ok)
                request.assert_not_called()
                self.assertNotIn("secret", result.error)
                self.assertNotIn("synthetic-key", result.error)

    def test_https_nrp_variants_use_normalized_verified_client(self):
        for url in (
            "https://ellm.nrp-nautilus.io/v1",
            "https://ELLM.NRP-NAUTILUS.IO./v1",
            "https://ellm。nrp-nautilus.io/v1",
        ):
            with self.subTest(url=url):
                req = httpx.Request("GET", "https://ellm.nrp-nautilus.io/v1/models")
                responses = [
                    httpx.Response(200, request=req, json={"data": [{"id": "chat"}]}),
                    httpx.Response(200, request=req, json={"data": []}),
                ]
                with patch(
                    "billing.litellm_probe._get_without_sensitive_logs",
                    side_effect=responses,
                ) as get:
                    result = probe_litellm_connection(url, "synthetic-key")
                self.assertTrue(result.ok)
                self.assertEqual(
                    get.call_args_list[0].args[0],
                    "https://ellm.nrp-nautilus.io/v1/models",
                )
                self.assertNotIn("verify", get.call_args_list[0].kwargs)
                self.assertFalse(get.call_args_list[1].kwargs["follow_redirects"])

    def test_unrelated_http_gateway_remains_supported(self):
        req = httpx.Request("GET", "http://gateway.example.test/v1/models")
        responses = [
            httpx.Response(200, request=req, json={"data": []}),
            httpx.Response(200, request=req, json={"data": []}),
        ]
        with patch(
            "billing.litellm_probe._get_without_sensitive_logs", side_effect=responses
        ) as get:
            result = probe_litellm_connection(
                "http://gateway.example.test/v1", "synthetic-key"
            )
        self.assertTrue(result.ok)
        self.assertEqual(
            get.call_args_list[0].args[0], "http://gateway.example.test/v1/models"
        )
