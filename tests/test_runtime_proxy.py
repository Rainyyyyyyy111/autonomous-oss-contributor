import json
import socket
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from oss_contributor.runtime import proxy


def system_record(address):
    return (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, 443))


def test_public_system_answer_uses_no_external_resolver(monkeypatch):
    address = "151.101.0.223"
    monkeypatch.setattr(
        proxy.socket, "getaddrinfo", lambda *args, **kwargs: [system_record(address)]
    )
    fallback = Mock()
    monkeypatch.setattr(proxy, "resolve_public_ipv4", fallback)

    assert proxy.resolve_destinations("pypi.org") == [
        system_record(address)[:3] + ((address, 443),)
    ]
    fallback.assert_not_called()


def test_synthetic_system_answer_uses_verified_https_dns(monkeypatch):
    monkeypatch.setattr(
        proxy.socket, "getaddrinfo", lambda *args, **kwargs: [system_record("198.18.0.84")]
    )
    response = {
        "Status": 0,
        "Answer": [
            {"type": 5, "data": "cdn.example."},
            {"type": 1, "data": "192.168.0.10"},
            {"type": 1, "data": "224.0.0.1"},
            {"type": 1, "data": "151.101.0.223"},
        ],
    }
    connection = Mock()
    connection.getresponse.return_value = SimpleNamespace(
        status=200, read=lambda size: json.dumps(response).encode()
    )
    https = Mock(return_value=connection)
    monkeypatch.setattr(proxy.http.client, "HTTPSConnection", https)

    [(family, socktype, protocol, address)] = proxy.resolve_destinations("files.pythonhosted.org")
    assert (family, socktype, protocol) == (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP)
    assert address == ("151.101.0.223", 443)
    https.assert_called_once_with("1.1.1.1", timeout=5)
    connection.request.assert_called_once_with(
        "GET",
        "/dns-query?name=files.pythonhosted.org&type=A",
        headers={"Accept": "application/dns-json"},
    )
    connection.close.assert_called_once()


@pytest.mark.parametrize(
    "body",
    [
        b"not JSON",
        b'{"Status": 3}',
        b'{"Status": 0, "TC": true, "Answer": [{"type": 1, "data": "151.101.0.223"}]}',
        b'{"Status": 0, "Answer": [{"type": 1, "data": "127.0.0.1"}]}',
        b"x" * (proxy.DNS_RESPONSE_LIMIT + 1),
    ],
)
def test_failed_or_non_public_dns_fails_closed(monkeypatch, body):
    system_dns = Mock(side_effect=socket.gaierror("fixture DNS failed"))
    monkeypatch.setattr(proxy.socket, "getaddrinfo", system_dns)
    connection = Mock()
    connection.getresponse.return_value = SimpleNamespace(status=200, read=lambda size: body)
    monkeypatch.setattr(proxy.http.client, "HTTPSConnection", Mock(return_value=connection))
    handler = SimpleNamespace(path="pypi.org:443", send_error=Mock())

    proxy.Proxy.do_CONNECT(handler)

    handler.send_error.assert_called_once_with(502, "PyPI DNS returned no public address")
    connection.close.assert_called_once()


@pytest.mark.parametrize("destination", ["example.com:443", "1.1.1.1:443", "pypi.org:80"])
def test_disallowed_connect_is_rejected_before_dns(monkeypatch, destination):
    resolve = Mock()
    monkeypatch.setattr(proxy, "resolve_destinations", resolve)
    handler = SimpleNamespace(path=destination, send_error=Mock())

    proxy.Proxy.do_CONNECT(handler)

    handler.send_error.assert_called_once_with(403)
    resolve.assert_not_called()


def test_https_dns_caches_only_public_answers_until_ttl(monkeypatch):
    monkeypatch.setattr(proxy, "_dns_cache", {})
    now = [100.0]
    monkeypatch.setattr(proxy.time, "monotonic", lambda: now[0])
    connection = Mock()
    connection.getresponse.return_value = SimpleNamespace(
        status=200,
        read=lambda size: b'{"Status":0,"Answer":[{"type":1,"TTL":12,"data":"151.101.0.223"}]}',
    )
    https = Mock(return_value=connection)
    monkeypatch.setattr(proxy.http.client, "HTTPSConnection", https)
    assert proxy.resolve_public_ipv4("pypi.org") == ("151.101.0.223",)
    now[0] += 11
    assert proxy.resolve_public_ipv4("pypi.org") == ("151.101.0.223",)
    assert https.call_count == 1
    now[0] += 1
    assert proxy.resolve_public_ipv4("pypi.org") == ("151.101.0.223",)
    assert https.call_count == 2


def test_connect_tries_another_public_address_before_opening_tunnel(monkeypatch):
    first = Mock()
    first.connect.side_effect = TimeoutError
    second = Mock()
    monkeypatch.setattr(proxy.socket, "socket", Mock(side_effect=[first, second]))
    candidates = [
        system_record(address)[:3] + ((address, 443),)
        for address in ("151.101.0.223", "151.101.64.223")
    ]

    assert proxy.connect_destination(candidates) is second

    first.close.assert_called_once()
    second.connect.assert_called_once_with(("151.101.64.223", 443))


def test_configured_host_proxy_cannot_receive_a_forbidden_destination(monkeypatch):
    monkeypatch.setattr(proxy, "HOST_PROXY_PORT", 8080)
    connect = Mock()
    monkeypatch.setattr(proxy, "connect_host_proxy", connect)
    handler = SimpleNamespace(path="example.com:443", send_error=Mock())

    proxy.Proxy.do_CONNECT(handler)

    handler.send_error.assert_called_once_with(403)
    connect.assert_not_called()


def test_configured_host_proxy_refusal_keeps_installation_closed(monkeypatch):
    monkeypatch.setattr(proxy, "HOST_PROXY_PORT", 8080)
    direct = Mock()
    monkeypatch.setattr(proxy, "resolve_destinations", direct)
    connection = Mock()
    connection.connect.side_effect = OSError("upstream refused CONNECT")
    factory = Mock(return_value=connection)
    monkeypatch.setattr(proxy.http.client, "HTTPConnection", factory)
    handler = SimpleNamespace(path="pypi.org:443", send_error=Mock())

    proxy.Proxy.do_CONNECT(handler)

    factory.assert_called_once_with("host.docker.internal", 8080, timeout=10)
    connection.set_tunnel.assert_called_once_with("pypi.org", 443)
    connection.close.assert_called_once()
    handler.send_error.assert_called_once_with(502, "Could not connect to PyPI")
    direct.assert_not_called()


def test_host_proxy_returns_the_raw_connect_tunnel(monkeypatch):
    socket = object()
    connection = Mock(sock=socket)
    monkeypatch.setattr(proxy.http.client, "HTTPConnection", Mock(return_value=connection))

    assert proxy.connect_host_proxy("files.pythonhosted.org", 8080) is socket

    connection.set_tunnel.assert_called_once_with("files.pythonhosted.org", 443)
    connection.connect.assert_called_once()
    assert connection.sock is None
    connection.close.assert_called_once()
