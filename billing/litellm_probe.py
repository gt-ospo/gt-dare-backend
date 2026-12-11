"""
Connection probe for LiteLLM proxy keys.

LiteLLM serves an OpenAI-compatible HTTP API at `<base>/v1/...`; the lightest
reachability + auth check is hitting `GET /v1/models`. An optional same-origin
metadata request identifies known non-chat modes. The gateway's `litellm_provider` names the upstream vendor, which says
nothing about how DARE reaches the model, and reading it as a transport was
a source of misrouting.
"""

from contextvars import ContextVar
from dataclasses import dataclass, field
import logging
from typing import List, Optional

import httpx
from django.utils.translation import gettext as _
from core.services.nrp_url_policy import NRPURLPolicyError, normalize_nrp_url


# Probe URLs and responses can contain credentials. HTTPX logs complete URLs and
# server-controlled reason phrases even at INFO. Restrict the filter to this
# synchronous probe context so unrelated HTTP traffic keeps its normal logs.
_probe_logging = ContextVar("litellm_probe_logging", default=False)


class _ProbeLogFilter(logging.Filter):
    def filter(self, record):
        if _probe_logging.get():
            record.msg = "LiteLLM gateway HTTP event (details omitted)"
            record.args = ()
            record.exc_info = None
            record.exc_text = None
            record.stack_info = None
        return True


_probe_log_filter = _ProbeLogFilter()


def _get_without_sensitive_logs(url, **kwargs):
    # HTTPcore logger filters must be installed on their emitting children:
    # ancestor logger filters are not consulted when records propagate.
    for name in (
        "httpx",
        "httpcore.connection",
        "httpcore.proxy",
        "httpcore.socks",
        "httpcore.http11",
        "httpcore.http2",
    ):
        logging.getLogger(name).addFilter(_probe_log_filter)
    token = _probe_logging.set(True)
    try:
        return httpx.get(url, **kwargs)
    finally:
        _probe_logging.reset(token)


@dataclass(frozen=True)
class ProbedModel:
    name: str
    supports_chat: Optional[bool] = None


@dataclass
class LiteLLMProbeResult:
    ok: bool
    models: List[ProbedModel] = field(default_factory=list)
    error: str = ""

    @property
    def model_names(self) -> List[str]:
        return [m.name for m in self.models]

    @property
    def chat_model_names(self) -> List[str]:
        return [
            model.name for model in self.models
            if getattr(model, "supports_chat", None) is not False
        ]


def _chat_modes(root: str, headers: dict, timeout: float) -> dict:
    """Read optional LiteLLM metadata. Unknown modes retain legacy behavior."""
    try:
        response = _get_without_sensitive_logs(
            root.removesuffix("/v1") + "/model/info",
            headers=headers,
            timeout=timeout,
            follow_redirects=False,
        )
        response.raise_for_status()
        entries = response.json().get("data", [])
        modes = {}
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            name = entry.get("model_name")
            info = entry.get("model_info")
            if isinstance(name, str) and isinstance(info, dict):
                modes.setdefault(name, set()).add(info.get("mode"))
        non_chat = {
            "embedding", "image_generation", "audio_transcription",
            "audio_speech", "moderation", "rerank",
        }
        return {name: False for name, values in modes.items() if values and values <= non_chat}
    except (httpx.HTTPError, ValueError, AttributeError, TypeError):
        return {}


def probe_litellm_connection(
    base_url: str, api_key: str, *, timeout: float = 10.0
) -> LiteLLMProbeResult:
    try:
        base_url, _is_nrp = normalize_nrp_url(base_url)
    except NRPURLPolicyError:
        return LiteLLMProbeResult(
            ok=False,
            error=_(
                "Check that the NRP base URL uses HTTPS and contains no credentials, query or fragment."
            ),
        )
    # OpenAI-SDK convention: `base_url` is the API root (typically ending in
    # `/v1`), and endpoint paths are appended directly. We mirror that here
    # so the probe URL matches what the dispatcher will hit. If the caller
    # didn't include `/v1`, we add it once — never double-append.
    root = base_url.rstrip("/")
    if not root.rstrip("/").endswith("/v1"):
        root = root + "/v1"
    url = root + "/models"
    headers = {"Authorization": f"Bearer {api_key}"}
    try:
        response = _get_without_sensitive_logs(url, headers=headers, timeout=timeout)
        response.raise_for_status()
        payload = response.json()
        entries = payload.get("data", []) if isinstance(payload, dict) else []
        chat_modes = _chat_modes(root, headers, min(timeout, 3.0))
        models = [
            ProbedModel(
                name=str(entry.get("id")),
                supports_chat=chat_modes.get(str(entry.get("id"))),
            )
            for entry in entries
            if isinstance(entry, dict) and entry.get("id")
        ]
        return LiteLLMProbeResult(ok=True, models=models)
    except httpx.HTTPStatusError as error:
        # A gateway can echo credentials or other sensitive data in its body.
        # Report the status and a useful category, never the response content.
        status = error.response.status_code
        messages = {
            401: _("Gateway authentication failed. Check the API key."),
            403: _("The gateway denied access to the model list."),
            404: _("Model list not found. Check the gateway base URL."),
            429: _("The gateway rate limit was reached. Try again later."),
        }
        message = messages.get(status)
        if message is None:
            message = (
                _("The gateway encountered an error. Try again later.")
                if status >= 500
                else _("The gateway rejected the model list request.")
            )
        return LiteLLMProbeResult(ok=False, error=f"HTTP {status}: {message}")
    except httpx.TimeoutException:
        return LiteLLMProbeResult(ok=False, error=_("The gateway request timed out."))
    except httpx.ConnectError:
        return LiteLLMProbeResult(
            ok=False,
            error=_("Could not connect to the gateway. Check the network and TLS settings."),
        )
    except httpx.RequestError:
        return LiteLLMProbeResult(ok=False, error=_("The gateway request failed."))
    except Exception:
        # Exception text can also contain request data; never return it to users.
        return LiteLLMProbeResult(
            ok=False, error=_("Could not read the gateway model list.")
        )
