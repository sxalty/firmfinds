"""The server's own website visit can't be pointed inside a network (abuse review 2).

The website box, the lookup and the Discovery Expert all hand verify_website a host name.
A name that merely looks public ("127.0.0.1.nip.io", "metadata.google.internal") used to
be opened as-is, so a visitor or a planted web page could make the server probe its own
network. No real network is used: name lookups are faked and point at a local socket.
"""

import http.client
import io
import socket
import urllib.request

import pytest

from firmfinds.discovery import websites
from firmfinds.discovery.websites import (
    HTTPSOnlyRedirects,
    PrivateAddress,
    connect_to_public,
    is_public_address,
    verify_website,
)


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.1.2.3",
        "172.16.0.1",
        "192.168.1.1",
        "169.254.169.254",  # cloud metadata
        "100.64.0.1",  # carrier-grade NAT
        "0.0.0.0",
        "::1",
        "fe80::1%eth0",
        "fd00::1",
        "::ffff:127.0.0.1",
        "::ffff:169.254.169.254",
        "64:ff9b::7f00:1",  # NAT64 for 127.0.0.1
        "64:ff9b::a00:1",  # NAT64 for 10.0.0.1
        "::127.0.0.1",  # old IPv4-compatible form
        "2002:7f00:1::",  # 6to4 for 127.0.0.1
    ],
)
def test_internal_addresses_are_not_public(address):
    assert not is_public_address(address)


def test_a_nat64_address_for_a_public_ipv4_is_public():
    assert is_public_address("64:ff9b::808:808")  # 8.8.8.8 through a NAT64 gateway


def test_only_https_pages_are_opened():
    for url in ["http://acme.example", "file:///etc/passwd", "ftp://acme.example"]:
        with pytest.raises(PrivateAddress):
            websites.open_public_page(urllib.request.Request(url), timeout=1)


@pytest.mark.parametrize("address", ["93.184.215.14", "8.8.8.8", "2606:4700::6810:84e5"])
def test_internet_addresses_are_public(address):
    assert is_public_address(address)


@pytest.fixture
def local_listener():
    """A socket on localhost that records whether anyone connected to it."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    listener.setblocking(False)
    yield listener
    listener.close()


def connections_made(listener: socket.socket) -> int:
    count = 0
    while True:
        try:
            connection, _ = listener.accept()
        except BlockingIOError:
            return count
        connection.close()
        count += 1


def point_names_at(monkeypatch, port: int, ip: str = "127.0.0.1"):
    def getaddrinfo(host, _port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    monkeypatch.setattr(websites.socket, "getaddrinfo", getaddrinfo)


@pytest.mark.parametrize("name", ["127.0.0.1.nip.io", "localtest.me", "metadata.google.internal"])
def test_a_public_looking_name_for_an_internal_address_is_never_opened(
    monkeypatch, local_listener, name
):
    point_names_at(monkeypatch, local_listener.getsockname()[1])

    assert verify_website(name, "Acme").status == "unreachable"
    assert connections_made(local_listener) == 0


def test_the_check_happens_before_connecting(monkeypatch, local_listener):
    point_names_at(monkeypatch, local_listener.getsockname()[1])

    with pytest.raises(PrivateAddress):
        connect_to_public(("rebinding.example", 443), timeout=1)
    assert connections_made(local_listener) == 0


def test_a_redirect_away_from_https_is_refused():
    request = urllib.request.Request("https://acme.example")

    with pytest.raises(PrivateAddress):
        HTTPSOnlyRedirects().redirect_request(
            request,
            io.BytesIO(),
            302,
            "Found",
            http.client.HTTPMessage(),
            "http://169.254.169.254/latest/meta-data/",
        )


def test_https_redirects_are_still_followed():
    request = urllib.request.Request("https://abilitynetwork.com")

    followed = HTTPSOnlyRedirects().redirect_request(
        request, io.BytesIO(), 301, "Moved", http.client.HTTPMessage(), "https://www.inovalon.com/"
    )

    assert followed is not None and followed.full_url == "https://www.inovalon.com/"
