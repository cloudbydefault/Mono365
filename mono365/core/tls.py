"""Native operating-system TLS trust for Python HTTPS clients."""

from __future__ import annotations

import logging
import ssl
from collections.abc import Iterable

logger = logging.getLogger(__name__)

SECURE_CONNECTION_CERT_MESSAGE = (
    "Secure connection to Microsoft could not be established because the "
    "certificate chain is not trusted by Python. Check the system/corporate "
    "certificate trust configuration."
)

_native_tls_configured = False


def configure_native_tls_trust() -> bool:
    """Inject the OS certificate store into Python SSL (idempotent)."""

    global _native_tls_configured
    if _native_tls_configured:
        return True
    try:
        import truststore

        truststore.inject_into_ssl()
    except Exception:
        logger.warning(
            "Could not configure native operating-system TLS trust; "
            "Python will continue using its default certificate verification.",
            exc_info=True,
        )
        return False
    _native_tls_configured = True
    logger.info("Configured native operating-system TLS trust for Python HTTPS.")
    return True


def reset_native_tls_trust_state_for_tests() -> None:
    """Reset idempotency flag for unit tests only."""

    global _native_tls_configured
    _native_tls_configured = False


def iter_exception_chain(error: BaseException) -> Iterable[BaseException]:
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        yield current
        seen.add(id(current))
        current = current.__cause__ or current.__context__


def is_ssl_certificate_verification_error(error: BaseException) -> bool:
    for item in iter_exception_chain(error):
        if isinstance(item, ssl.SSLCertVerificationError):
            return True
        if "certificate verify failed" in str(item).casefold():
            return True
    return False


def safe_graph_sign_in_message_for_exception(error: BaseException) -> str | None:
    if is_ssl_certificate_verification_error(error):
        return SECURE_CONNECTION_CERT_MESSAGE
    return None
