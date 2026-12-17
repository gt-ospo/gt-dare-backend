"""Display labels for shared gateways, without changing dispatch credentials."""

import unicodedata
from urllib.parse import urlsplit, urlunsplit

import httpx

from billing.constants import LiteLLMKeySourceChoice
from users.constants import RoleChoice


def _restricted_url_label(value):
    """Return only an origin and, when present, an ordinary `/v1` path.

    Userinfo, query, fragment and opaque path segments can all contain secrets.
    Ambiguous malformed values fail closed. This is a label only, not a URL to
    use for requests; the stored address and routing code are unchanged.
    """
    try:
        raw = str(value or "")
        if "\\" in raw or any(
            char.isspace() or unicodedata.category(char) == "Cc" for char in raw
        ):
            return ""
        parsed = urlsplit(raw)
        if any("@" in part for part in (parsed.path, parsed.query, parsed.fragment)):
            return ""
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.netloc
            or not parsed.hostname
        ):
            return ""
        parsed.port  # Validate port syntax and range before exposing authority.
        # Formatting controls can conceal or reorder credentials in a displayed
        # hostname. Context-valid IDNA joiners remain available for scripts that
        # need them.
        hostname = parsed.hostname
        joiners = ("\u200c", "\u200d")
        if any(
            unicodedata.category(char) == "Cf" and char not in joiners
            for char in hostname
        ):
            return ""
        host = parsed.netloc.rsplit("@", 1)[-1]
        # Encoded authority delimiters can disguise credentials in malformed
        # legacy URLs. Zone-ID IPv6 addresses also fail closed for display.
        if "%" in host:
            return ""
        # Validate every authority with the gateway client's IDNA parser, not
        # just names containing joiners. The original label remains unchanged.
        try:
            httpx.URL(f"https://{host}/")
        except (httpx.InvalidURL, ValueError, UnicodeError):
            return ""
        path = parsed.path if parsed.path in ("", "/", "/v1", "/v1/") else ""
        return urlunsplit((parsed.scheme, host, path, "", ""))
    except (TypeError, ValueError):
        return ""


def gateway_url_display_for_user(key, user):
    """Return (label, redacted) without widening the key visibility queryset.

    Nonowner members of a shared group key get a reduced label so userinfo,
    query, fragment or opaque paths are not exposed in the wallet response.
    Other key sources, group owners, Django superusers and platform
    superadmins retain prior output.
    """
    # This change covers only shared group keys. Personal and admin-assigned
    # individual keys retain their existing wallet response for now.
    if key.source != LiteLLMKeySourceChoice.ADMIN_GROUP:
        return key.base_url, False
    if (
        user.is_superuser
        or user.platform_role == RoleChoice.SUPERADMIN
        or (key.source_group is not None and key.source_group.group_owner_id == user.pk)
    ):
        return key.base_url, False
    label = _restricted_url_label(key.base_url)
    return label, label != key.base_url
