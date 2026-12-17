from django.core.exceptions import ImproperlyConfigured

EMAIL_BACKENDS = {
    "resend": "email_logs.backends.LoggingResendEmailBackend",
    "smtp": "email_logs.backends.LoggingSMTPEmailBackend",
    "console": "email_logs.backends.LoggingConsoleEmailBackend",
}


def resolve_email_provider(provider, host, user, password):
    """An explicit EMAIL_PROVIDER wins; unset keeps the legacy inference."""
    if provider and provider.strip():
        name = provider.strip().lower()
        if name not in EMAIL_BACKENDS:
            raise ImproperlyConfigured(
                f"EMAIL_PROVIDER must be one of {', '.join(EMAIL_BACKENDS)}; got {provider!r}."
            )
        return name
    if user and password:
        return "resend"
    if host:
        return "smtp"
    return "console"


EMAIL_BACKEND_ALIASES = {
    "django.core.mail.backends.console.EmailBackend": EMAIL_BACKENDS["console"],
    "django.core.mail.backends.smtp.EmailBackend": EMAIL_BACKENDS["smtp"],
}


def resolve_effective_email_backend(override, provider, host, user, password):
    """GT's explicit backend wins; otherwise use upstream provider selection."""
    if override:
        backend = EMAIL_BACKEND_ALIASES.get(override, override)
        effective_provider = next(
            (name for name, value in EMAIL_BACKENDS.items() if value == backend),
            "custom",
        )
        return effective_provider, backend
    effective_provider = resolve_email_provider(provider, host, user, password)
    return effective_provider, EMAIL_BACKENDS[effective_provider]


def email_delivery_configured(backend, host, sender, resend_key, use_tls, use_ssl):
    """Report minimum settings for known backends, not actual delivery.

    Unknown backend behavior cannot be inferred and returns None.
    """
    if backend == EMAIL_BACKENDS["console"]:
        return False
    if backend not in (EMAIL_BACKENDS["smtp"], EMAIL_BACKENDS["resend"]):
        return None
    if not sender or not sender.strip():
        return False
    if backend == EMAIL_BACKENDS["smtp"]:
        return bool(host and host.strip()) and not (use_tls and use_ssl)
    return bool(resend_key and resend_key.strip())
