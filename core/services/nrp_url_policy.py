"""NRP's documented LLM endpoint is always authenticated over HTTPS."""

from urllib.parse import unquote, urlsplit, urlunsplit


class NRPURLPolicyError(ValueError):
    pass


def normalize_nrp_url(endpoint):
    try:
        parts = urlsplit(endpoint)
        host = parts.hostname or ""
    except ValueError:
        # Preserve legacy non-NRP handling for malformed URLs. HTTP clients
        # still reject malformed authorities before a request is sent.
        return endpoint, False
    # Match IDNA/DNS-equivalent dot spellings before deciding transport policy.
    # Percent escapes are not accepted for NRP, even when a client might decode them.
    decoded = unquote(unquote(host))
    try:
        dots_normalized = decoded.translate(
            str.maketrans({"\u3002": ".", "\uff0e": ".", "\uff61": "."})
        ).rstrip(".")
        canonical_host = dots_normalized.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return endpoint, False
    if canonical_host != "ellm.nrp-nautilus.io":
        return endpoint, False
    if "%" in host:
        raise NRPURLPolicyError("The NRP hostname must not contain percent escapes.")
    if parts.scheme != "https":
        raise NRPURLPolicyError("The NRP connection must use HTTPS.")
    if (
        parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
    ):
        raise NRPURLPolicyError(
            "The NRP base URL must not contain credentials, a query, or a fragment."
        )
    try:
        port = parts.port
    except ValueError:
        raise NRPURLPolicyError("The NRP base URL has an invalid port.") from None
    authority = "ellm.nrp-nautilus.io" + (f":{port}" if port is not None else "")
    return urlunsplit(("https", authority, parts.path, "", "")), True
