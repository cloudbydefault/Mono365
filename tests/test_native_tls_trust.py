"""Native operating-system TLS trust bootstrap and safe SSL error messaging."""

from __future__ import annotations

import ssl
import sys
import types
from pathlib import Path
from unittest.mock import patch

import pytest
import requests

from mono365.core.tls import (
    SECURE_CONNECTION_CERT_MESSAGE,
    configure_native_tls_trust,
    is_ssl_certificate_verification_error,
    reset_native_tls_trust_state_for_tests,
    safe_graph_sign_in_message_for_exception,
)
from mono365.graph.models import GraphConfiguration, GraphConnectionState
from mono365.graph.session import (
    UNEXPECTED_DEPLOYMENT_SIGN_IN_MESSAGE,
    GraphSessionService,
)
from tests.test_graph_session import FakeApp, Http, TENANT, CLIENT, _result


@pytest.fixture(autouse=True)
def _reset_tls_state() -> None:
    reset_native_tls_trust_state_for_tests()


def test_configure_native_tls_trust_calls_inject_once(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    fake_truststore = types.SimpleNamespace(
        inject_into_ssl=lambda: calls.append(1),
    )
    monkeypatch.setitem(sys.modules, "truststore", fake_truststore)
    assert configure_native_tls_trust() is True
    assert configure_native_tls_trust() is True
    assert calls == [1]


def test_configure_failure_does_not_disable_verification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken_inject() -> None:
        raise RuntimeError("native trust unavailable")

    fake_truststore = types.SimpleNamespace(inject_into_ssl=broken_inject)
    monkeypatch.setitem(sys.modules, "truststore", fake_truststore)
    assert configure_native_tls_trust() is False
    assert configure_native_tls_trust() is False


def test_app_main_initializes_tls_before_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    order: list[str] = []

    class StopBootstrap(Exception):
        pass

    monkeypatch.setattr(
        "mono365.app.configure_native_tls_trust",
        lambda: order.append("tls"),
    )

    def fake_paths() -> object:
        order.append("paths")
        raise StopBootstrap()

    monkeypatch.setattr("mono365.app.get_app_paths", fake_paths)

    from mono365.app import main

    with pytest.raises(StopBootstrap):
        main([])
    assert order == ["tls", "paths"]


def test_ssl_certificate_errors_map_to_safe_message() -> None:
    ssl_error = ssl.SSLCertVerificationError(
        "certificate verify failed: unable to get local issuer certificate"
    )
    assert is_ssl_certificate_verification_error(ssl_error)
    assert (
        safe_graph_sign_in_message_for_exception(ssl_error)
        == SECURE_CONNECTION_CERT_MESSAGE
    )
    wrapped = requests.exceptions.SSLError("HTTPSConnectionPool")
    wrapped.__cause__ = ssl_error
    assert is_ssl_certificate_verification_error(wrapped)
    assert (
        safe_graph_sign_in_message_for_exception(wrapped)
        == SECURE_CONNECTION_CERT_MESSAGE
    )


def test_deployment_connect_surfaces_ssl_message() -> None:
    class TlsBrokenApp(FakeApp):
        def acquire_token_interactive(self, **kwargs):
            raise ssl.SSLCertVerificationError(
                "certificate verify failed: unable to get local issuer certificate"
            )

    service = GraphSessionService(
        GraphConfiguration(TENANT, CLIENT),
        app_factory=lambda *_args, **_kwargs: TlsBrokenApp(_result()),
        http=Http(),
    )
    connection = service.connect()
    assert connection.state is GraphConnectionState.ERROR
    assert connection.safe_message == SECURE_CONNECTION_CERT_MESSAGE
    assert connection.safe_message != UNEXPECTED_DEPLOYMENT_SIGN_IN_MESSAGE


def test_no_insecure_tls_bypass_in_mono365_source() -> None:
    root = Path("mono365")
    forbidden = (
        "verify=False",
        "verify = False",
        "CERT_NONE",
        "check_hostname=False",
        "ssl._create_unverified_context",
    )
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for pattern in forbidden:
            assert pattern not in text, f"{pattern} found in {path}"
