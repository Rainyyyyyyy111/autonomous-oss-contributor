"""TLS CONNECT relay restricted to PyPI; deployed on an internal + egress network."""

import http.client
import http.server
import ipaddress
import json
import os
import select
import socket
import time

ALLOWED = {"pypi.org", "files.pythonhosted.org"}
HOST_PROXY_PORT = int(os.environ["OSS_PYPI_HOST_PROXY_PORT"]) if "OSS_PYPI_HOST_PROXY_PORT" in os.environ else None
DNS_RESOLVER = "1.1.1.1"
DNS_RESPONSE_LIMIT = 16_384
DNS_CACHE_MAX_SECONDS = 60
_dns_cache: dict[str, tuple[float, tuple[str, ...]]] = {}


def is_public_unicast(address):
    return address.is_global and not address.is_multicast


def resolve_public_ipv4(host):
    cached = _dns_cache.get(host)
    if cached is not None and time.monotonic() < cached[0]:
        return cached[1]

    # A numeric, certificate-verified HTTPS endpoint avoids the same DNS
    # interceptor. HTTPSConnection does not follow redirects or use proxy env vars.
    resolver = http.client.HTTPSConnection(DNS_RESOLVER, timeout=5)
    try:
        resolver.request(
            "GET", f"/dns-query?name={host}&type=A", headers={"Accept": "application/dns-json"}
        )
        response = resolver.getresponse()
        if response.status != 200:
            return ()
        body = response.read(DNS_RESPONSE_LIMIT + 1)
        if len(body) > DNS_RESPONSE_LIMIT:
            return ()
        data = json.loads(body)
    except (OSError, http.client.HTTPException, ValueError):
        return ()
    finally:
        resolver.close()

    if not isinstance(data, dict) or data.get("Status") != 0 or data.get("TC"):
        return ()
    answers = data.get("Answer")
    if not isinstance(answers, list):
        return ()
    addresses = []
    ttl = DNS_CACHE_MAX_SECONDS
    for record in answers:
        if not isinstance(record, dict) or record.get("type") != 1:
            continue
        value = record.get("data")
        if not isinstance(value, str):
            continue
        try:
            address = ipaddress.IPv4Address(value)
        except ipaddress.AddressValueError:
            continue
        if is_public_unicast(address):
            addresses.append(str(address))
            seconds = record.get("TTL")
            ttl = min(ttl, seconds) if type(seconds) is int else 0
    result = tuple(dict.fromkeys(addresses))
    if result and ttl > 0:
        _dns_cache[host] = (time.monotonic() + ttl, result)
    return result


def resolve_destinations(host):
    try:
        addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except socket.gaierror:
        addresses = []
    public = [
        (family, socktype, proto, address)
        for family, socktype, proto, _, address in addresses
        if is_public_unicast(ipaddress.ip_address(address[0]))
    ]
    if public:
        return public

    # Some TUN DNS interceptors return benchmark-range aliases for public hosts.
    # Resolve only approved PyPI names again and keep rejecting non-public answers.
    return [
        (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, (address, 443))
        for address in resolve_public_ipv4(host)
    ]


def connect_destination(destinations):
    deadline = time.monotonic() + 10
    for family, socktype, proto, address in destinations:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        upstream = None
        try:
            upstream = socket.socket(family, socktype, proto)
            upstream.settimeout(min(4, remaining))
            upstream.connect(address)
            return upstream
        except OSError:
            if upstream is not None:
                upstream.close()
    return None


def connect_host_proxy(host, port):
    connection = http.client.HTTPConnection("host.docker.internal", port, timeout=10)
    try:
        connection.set_tunnel(host, 443)
        connection.connect()
        tunnel = connection.sock
        connection.sock = None
        return tunnel
    except (OSError, http.client.HTTPException):
        return None
    finally:
        connection.close()


class Proxy(http.server.BaseHTTPRequestHandler):
    def do_CONNECT(self):
        host, _, port = self.path.rpartition(":")
        host = host.lower()
        if host not in ALLOWED or port != "443":
            self.send_error(403)
            return
        if HOST_PROXY_PORT is not None:
            upstream = connect_host_proxy(host, HOST_PROXY_PORT)
        else:
            destinations = resolve_destinations(host)
            if not destinations:
                self.send_error(502, "PyPI DNS returned no public address")
                return
            upstream = connect_destination(destinations)
        if upstream is None:
            self.send_error(502, "Could not connect to PyPI")
            return
        try:
            self.send_response(200)
            self.end_headers()
            self.connection.setblocking(False)
            upstream.setblocking(False)
            while True:
                readable, _, _ = select.select([self.connection, upstream], [], [], 30)
                if not readable:
                    break
                for source in readable:
                    try:
                        chunk = source.recv(65536)
                    except BlockingIOError:
                        continue
                    if not chunk:
                        return
                    target = upstream if source is self.connection else self.connection
                    target.settimeout(20)
                    target.sendall(chunk)
                    target.setblocking(False)
        except (OSError, TimeoutError):
            return
        finally:
            upstream.close()

    def log_message(self, *_args):
        pass


if __name__ == "__main__":
    http.server.ThreadingHTTPServer(("0.0.0.0", 8888), Proxy).serve_forever()
