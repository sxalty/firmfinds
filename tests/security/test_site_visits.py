"""More ways to point the server's own page visits somewhere they shouldn't go, or hold
them open. The website box, the lookup, careers links, the
analysts' ReadPage tool, and the careers boards' and Wikipedia's JSON all end in
websites.open_public_page."""

import contextlib
import datetime
import socket
import ssl
import threading
import time
import urllib.request
from collections.abc import Callable

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from firmfinds.discovery import websites
from firmfinds.discovery.websites import (
    HTTPSOnlyRedirects,
    PrivateAddress,
    connect_to_public,
    homepage,
    open_public_page,
    verify_website,
)
from firmfinds.jobs import sources
from firmfinds.jobs.sources import BoardUnavailable
from firmfinds.research import wikipedia
from tests.security.conftest import connections_made


@pytest.mark.parametrize(
    "written",
    [
        "2130706433",  # 127.0.0.1 as one decimal number
        "0177.0.0.1",  # octal
        "0x7f.0.0.1",  # hex
        "0x7f000001",
        "127.1",
        "0251.0376.0251.0376",  # 169.254.169.254 in octal
        "0.0.0.0",
        "::1",
        "::ffff:127.0.0.1",
        "::ffff:7f00:1",
    ],
)
def test_loopback_and_metadata_written_oddly_are_never_connected_to(local_listener, written):
    with pytest.raises(OSError):
        connect_to_public((written, local_listener.getsockname()[1]), timeout=1)
    assert connections_made(local_listener) == 0


def test_job_boards_and_wikipedia_are_read_only_on_the_public_internet(monkeypatch, local_listener):
    # Regression: their JSON was read with plain urllib, which follows a redirect
    # anywhere, plain http and this network included. Their names point at a listener on
    # this laptop here, and nothing may connect to it.
    looked_up = []
    port = local_listener.getsockname()[1]

    def inside(host, *args, **kwargs):
        looked_up.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]

    monkeypatch.setattr(websites.socket, "getaddrinfo", inside)

    with pytest.raises(BoardUnavailable):
        sources.fetch_json("https://boards-api.greenhouse.io/v1/boards/acme/jobs/1")
    with pytest.raises(OSError, match="does not point to a public address"):
        wikipedia.fetch_json("https://www.wikidata.org/w/api.php?action=wbsearchentities")
    assert looked_up == ["boards-api.greenhouse.io", "www.wikidata.org"]
    assert connections_made(local_listener) == 0


def test_only_the_checked_address_is_connected_to(monkeypatch):
    """A name that answers with a private and a public address (or changes its answer,
    as in DNS rebinding) is connected to only at the public one it was checked for."""
    answers = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 443)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", 443)),
    ]
    monkeypatch.setattr(websites.socket, "getaddrinfo", lambda *a, **k: answers)
    tried = []

    def connect(self, address):
        tried.append(address)
        raise ConnectionRefusedError

    monkeypatch.setattr(socket.socket, "connect", connect)

    with pytest.raises(ConnectionRefusedError):
        connect_to_public(("rebinding.example", 443), timeout=1)
    assert tried == [("93.184.215.14", 443)]


@pytest.mark.parametrize(
    "url",
    [
        "https://acme.example:6379/",  # another service on the site's server
        "https://acme.example:22/",
        "https://user:pass@acme.example/",  # sign-in details in the address
        "https://acme.example@169.254.169.254/",
        "file:///etc/passwd",
        "gopher://127.0.0.1:6379/_INFO",
        "ftp://acme.example/",
        "http://acme.example/",
    ],
)
def test_odd_addresses_are_refused_before_any_lookup(monkeypatch, url):
    looked_up = []
    monkeypatch.setattr(websites.socket, "getaddrinfo", lambda *a, **k: looked_up.append(a))

    with pytest.raises(PrivateAddress):
        open_public_page(urllib.request.Request(url), timeout=1)
    assert looked_up == []


@pytest.mark.parametrize(
    "target",
    [
        "https://acme.example:8443/",
        "https://user:pass@acme.example/",
        "ftp://x.example/",
        "http://169.254.169.254/latest/meta-data/",  # off https, to the cloud's metadata
    ],
)
def test_a_redirect_to_another_port_or_with_sign_in_details_is_refused(target):
    import http.client
    import io

    with pytest.raises(PrivateAddress):
        HTTPSOnlyRedirects().redirect_request(
            urllib.request.Request("https://acme.example"),
            io.BytesIO(),
            302,
            "Found",
            http.client.HTTPMessage(),
            target,
        )


def test_the_website_box_drops_ports_and_sign_in_details():
    assert homepage("https://user:pass@acme.example:8443/x") == "https://acme.example"


# ----- A site that sends a byte every so often never trips a per-read timeout -----


def self_signed() -> tuple[bytes, bytes]:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "slow.example")])
    now = datetime.datetime.now(datetime.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("slow.example")]), False)
        .sign(key, hashes.SHA256())
    )
    return (
        certificate.public_bytes(serialization.Encoding.PEM),
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ),
    )


def local_site(tmp_path, monkeypatch, answer) -> Callable[[], None]:
    """An https site on localhost, standing in for a public one: every address resolves
    to it and address checks are off. `answer(tls)` answers each connection; the
    returned function stops the site."""
    certificate, key = self_signed()
    (tmp_path / "cert.pem").write_bytes(certificate)
    (tmp_path / "key.pem").write_bytes(key)
    server_tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_tls.load_cert_chain(tmp_path / "cert.pem", tmp_path / "key.pem")
    listener = socket.create_server(("127.0.0.1", 0))

    def serve_one(connection):
        with (
            contextlib.suppress(OSError),
            server_tls.wrap_socket(connection, server_side=True) as tls,
        ):
            answer(tls)

    def serve():
        while True:
            try:
                connection, _ = listener.accept()
            except OSError:
                return
            threading.Thread(target=serve_one, args=(connection,), daemon=True).start()

    threading.Thread(target=serve, daemon=True).start()
    port = listener.getsockname()[1]
    monkeypatch.setattr(
        websites.socket,
        "getaddrinfo",
        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))],
    )
    monkeypatch.setattr(websites, "is_public_address", lambda _: True)
    client_tls = ssl.create_default_context(cafile=tmp_path / "cert.pem")
    handler = next(
        h for h in websites._PUBLIC_OPENER.handlers if isinstance(h, websites.PublicHTTPSHandler)
    )
    monkeypatch.setattr(handler, "tls", client_tls)
    return listener.close


@pytest.fixture
def trickling_site(tmp_path, monkeypatch):
    """A site that answers its headers one byte every 50 ms, forever (a "slowloris"
    reply)."""
    stop = threading.Event()

    def answer(tls):
        tls.recv(4096)
        tls.sendall(b"HTTP/1.1 200 OK\r\nX-Slow: ")
        while not stop.is_set():
            tls.sendall(b"a")
            time.sleep(0.05)

    close = local_site(tmp_path, monkeypatch, answer)
    monkeypatch.setattr(websites, "MAX_VISIT_SECONDS", 1)
    yield
    stop.set()
    close()


def within_seconds(seconds: float, visit) -> object:
    """visit()'s result or error, failing the test if it is still waiting after `seconds`
    (in a thread, so a visit that never ends can't hang the test run)."""
    results: list[object] = []

    def run():
        try:
            results.append(visit())
        except Exception as error:
            results.append(error)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(timeout=seconds)
    assert not thread.is_alive(), f"the visit was still waiting after {seconds} seconds"
    return results[0]


def test_a_site_that_trickles_its_answer_is_given_up_on(trickling_site):
    result = within_seconds(5, lambda: verify_website("slow.example", "Acme"))

    assert getattr(result, "status", None) == "unreachable"


def test_a_trickling_page_read_as_firmfinds_is_given_up_on(trickling_site):
    result = within_seconds(5, lambda: websites.get_text("https://slow.example/careers"))

    assert isinstance(result, OSError)


@pytest.mark.parametrize(
    "read", [sources.fetch_json, wikipedia.fetch_json], ids=["a careers board", "Wikipedia"]
)
def test_a_trickling_json_answer_is_given_up_on(trickling_site, read):
    # Regression: careers boards and Wikipedia were read without visit()'s
    # time limit, so an answer sent a byte at a time held the run as long as it lasted.
    result = within_seconds(5, lambda: read("https://slow.example/api"))

    assert isinstance(result, BoardUnavailable | TimeoutError)


def test_a_connection_opened_after_the_visits_time_limit_is_cut_at_once(monkeypatch):
    # Regression: the limit cut only the connections open when it fired, so a redirect
    # just before it, to a host slow to answer, opened one nothing cut; a site trickling
    # its answer then held the visit, and a brief's run slot, for as long as it liked.
    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    monkeypatch.setattr(
        websites.socket,
        "getaddrinfo",
        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))],
    )
    monkeypatch.setattr(websites, "is_public_address", lambda _: True)

    refused = []
    with contextlib.suppress(TimeoutError), websites.time_limit(0.05):
        time.sleep(0.2)  # the limit passes while the site's name is being looked up
        try:
            connect_to_public(("slow.example", 443), timeout=1)
        except TimeoutError:
            refused.append(True)
    listener.close()

    assert refused  # refused as it opened, not left to the end of the visit


REDIRECT_BODY_MB = 50


@pytest.fixture
def redirect_with_huge_body(tmp_path, monkeypatch):
    """A site whose homepage redirects to /home with 50 MB after the redirect's headers;
    /home names Acme. Yields how many bytes of that body the site managed to send."""
    sent = [0]
    megabyte = b"a" * (1 << 20)

    def answer(tls):
        path = tls.recv(4096).split(b" ")[1]
        if path != b"/":
            page = b"<html><body><p>Acme makes things.</p></body></html>"
            tls.sendall(
                b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\n"
                + f"Content-Length: {len(page)}\r\n\r\n".encode()
                + page
            )
            return
        tls.sendall(
            b"HTTP/1.1 302 Found\r\nLocation: https://slow.example/home\r\n"
            b"Content-Type: text/html\r\nConnection: close\r\n\r\n"
        )
        for _ in range(REDIRECT_BODY_MB):
            tls.sendall(megabyte)
            sent[0] += len(megabyte)

    close = local_site(tmp_path, monkeypatch, answer)
    yield sent
    close()


def test_a_redirects_own_body_is_never_read(redirect_with_huge_body):
    """Regression: Python's redirect handling read a redirect's whole body, with no size
    limit, before following it: a site answering with a 302 and hundreds of megabytes
    could take the server past Render's 512 MB."""
    result = within_seconds(10, lambda: verify_website("slow.example", "Acme"))

    assert getattr(result, "status", None) == "confirmed"  # the redirect is still followed
    time.sleep(0.5)  # the site's last writes fail once the visit has hung up
    assert redirect_with_huge_body[0] < REDIRECT_BODY_MB * (1 << 20) / 5
