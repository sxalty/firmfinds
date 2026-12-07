"""Checks that a suggested company website opens and is really that company's site.

The website lookup's AI may suggest a homepage that no source shows, so we visit it and
look for the company's name on the page. Only public https sites are visited, never
IP addresses or local hosts, because the URL comes from untrusted web pages.

A public-looking name can still point inside a network ("127.0.0.1.nip.io",
"metadata.google.internal"), or a public site can redirect there. So the name is looked
up and only public internet addresses are connected to, on every redirect, and redirects
must stay on https.

Only plain https addresses are opened: the usual port, and no sign-in details in the
address. Each visit has one time limit for all of it, connecting, redirects, and reading:
a site that sends a byte every few seconds never trips a per-read timeout, and would hold
a brief's run, and its run slot, for as long as it liked.
"""

import contextlib
import http.client
import ipaddress
import re
import socket
import ssl
import threading
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from firmfinds.core.models import SiteResult
from firmfinds.core.urls import domain_of, host_of, is_public_host, site_domain

TIMEOUT_SECONDS = 6  # for each step: connecting, or waiting for the next bytes
MAX_VISIT_SECONDS = 15  # for the whole visit
MAX_BYTES = 300_000
# Many company sites refuse requests that don't look like a browser (HTTP 403), so the
# single homepage visit identifies as a common desktop browser, like a person clicking.
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0 Safari/537.36"
)
COMPANY_SUFFIXES = re.compile(r"\b(inc|llc|ltd|corp|corporation|co|company)\b\.?", re.IGNORECASE)


NAT64 = ipaddress.IPv6Network("64:ff9b::/96")
IPV4_COMPATIBLE = ipaddress.IPv6Network("::/96")


class PrivateAddress(OSError):
    """The site's name points to a loopback, private, or other non-public address."""


def is_public_address(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])  # drop an IPv6 zone like "%eth0"
    if isinstance(ip, ipaddress.IPv6Address) and (inner := embedded_ipv4(ip)):
        return inner.is_global and ip.is_global
    return ip.is_global


def embedded_ipv4(ip: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    """The IPv4 address inside a translation form: "::ffff:127.0.0.1" (mapped),
    "64:ff9b::7f00:1" (NAT64), "::127.0.0.1" (old compatible form), 6to4 and Teredo."""
    if ip.ipv4_mapped or ip.sixtofour:
        return ip.ipv4_mapped or ip.sixtofour
    if ip.teredo:
        return ip.teredo[1]
    if ip in NAT64 or ip in IPV4_COMPATIBLE:
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return None


def connect_to_public(address: tuple[str, int], timeout=None, _source_address=None):
    """socket.create_connection, but only to public addresses, checked before connecting.
    http.client always passes a source address (by position); we never pick one."""
    host, port = address
    addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    public = [found for found in addresses if is_public_address(str(found[4][0]))]
    if not public:
        raise PrivateAddress(f"{host} does not point to a public address")
    family, kind, protocol, _, ip_and_port = public[0]
    connection = socket.socket(family, kind, protocol)
    try:
        if timeout is not None:
            connection.settimeout(timeout)
        connection.connect(ip_and_port)
    except OSError:
        connection.close()
        raise
    if (watched := getattr(_visit, "connections", None)) is not None:
        watched.append(connection.dup())  # TLS takes over `connection`; a copy can cut it
        # Opened after the limit (a redirect to a host slow to answer): nothing would cut it.
        if _visit.cut.is_set():
            connection.close()
            raise TimeoutError("the site took too long")
    return connection


_visit = threading.local()


@contextlib.contextmanager
def time_limit(seconds: float) -> Iterator[None]:
    """Cuts every connection made in this block once `seconds` have passed, and then
    raises TimeoutError, whatever the site is still sending."""
    connections: list[socket.socket] = []
    cut = threading.Event()

    def cut_all() -> None:
        cut.set()
        for connection in list(connections):
            with contextlib.suppress(OSError):
                connection.shutdown(socket.SHUT_RDWR)

    timer = threading.Timer(seconds, cut_all)
    timer.daemon = True
    _visit.connections, _visit.cut = connections, cut
    timer.start()
    try:
        yield
    finally:
        timer.cancel()
        _visit.connections = None
        for connection in connections:
            connection.close()
        if cut.is_set():
            raise TimeoutError(f"the site took more than {seconds} seconds")


class PublicHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = connect_to_public


class PublicHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self) -> None:
        super().__init__()
        self.tls = ssl.create_default_context()

    def https_open(self, req):
        return self.do_open(PublicHTTPSConnection, req, context=self.tls)


def is_plain_https(url: str) -> bool:
    """https, on the usual port, with no sign-in details ("https://user:pass@host")."""
    try:
        address = urlsplit(url)
        port = address.port
    except ValueError:
        return False
    return (
        address.scheme.lower() == "https"
        and port in (None, 443)
        and address.username is None
        and address.password is None
    )


class HTTPSOnlyRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not is_plain_https(newurl):
            raise PrivateAddress(f"refused a redirect away from plain https: {newurl}")
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        # Python reads a redirect's whole body, with no size limit, before following it:
        # closed first, it reads nothing, so a 302 with hundreds of megabytes can't take
        # the server past its memory.
        fp.close()
        return new


_PUBLIC_OPENER = urllib.request.build_opener(PublicHTTPSHandler, HTTPSOnlyRedirects)


def open_public_page(request: urllib.request.Request, timeout: float):
    """Open an https page that is on the public internet, following safe redirects."""
    if not is_plain_https(request.full_url):
        raise PrivateAddress(f"only plain https pages are opened: {request.full_url}")
    return _PUBLIC_OPENER.open(request, timeout=timeout)


def visit(request: urllib.request.Request, max_bytes: int) -> tuple[str, bytes]:
    """The page's address after redirects and up to `max_bytes` of it, within
    MAX_VISIT_SECONDS for everything."""
    with (
        time_limit(MAX_VISIT_SECONDS),
        open_public_page(request, TIMEOUT_SECONDS) as response,
    ):
        return response.geturl(), response.read(max_bytes)


def homepage(url: str) -> str | None:
    """'calabrio.com' -> 'https://calabrio.com'; 'http://www.calabrio.com/x' ->
    'https://www.calabrio.com'."""
    text = url.strip()
    if not re.match(r"^https?://", text, re.IGNORECASE):  # phones type "Https://"
        text = "https://" + text
    host = host_of(text)
    return f"https://{host}" if is_public_host(host) else None


def normalized(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower()).split())


def name_on_page(name: str, page: str) -> bool:
    """Whether the company's name (without 'Inc.' and the like) appears on the page."""
    key = normalized(COMPANY_SUFFIXES.sub("", name))
    page_text = normalized(page)
    return bool(key) and (key in page_text or key.replace(" ", "") in page_text)


# The part before a country's ending that isn't the owner's name: acme.co.uk, acme.com.br.
COUNTRY_SECOND_LEVELS = {"ac", "co", "com", "edu", "gov", "net", "org"}


def lands_elsewhere(site: str, final_url: str) -> bool:
    """Whether a homepage redirected to another company's domain (often an acquisition):
    abilitynetwork.com -> inovalon.com, but not deskera.com -> www.deskera.co.uk."""
    requested, final = domain_of(site), domain_of(final_url)
    brand = requested.split(".")[0]
    return not (final.endswith(requested) or requested.endswith(final) or brand in final)


def address_names(url: str) -> list[str]:
    """The parts of an address that name its owner: the first part and the domain.
    "about.meta.com" -> ["about", "meta"]; "shop.deskera.co.uk" -> ["shop", "deskera"]."""
    parts = site_domain(url).split(".")
    parts = parts[:-1]  # the ending: com, uk
    if len(parts) > 1 and parts[-1] in COUNTRY_SECOND_LEVELS:
        parts = parts[:-1]  # co.uk, com.br
    return [part.replace("-", "") for part in dict.fromkeys((parts[0], parts[-1]))] if parts else []


def name_words(name: str) -> list[str]:
    words = normalized(COMPANY_SUFFIXES.sub("", name)).split()
    return words[1:] if words[:1] == ["the"] and len(words) > 1 else words


def name_in_address(name: str, url: str) -> bool:
    """Whether the website's name holds the company's: one of its words (3+ letters), all
    of it run together, or its initials (3+). "SpotOn" -> meetoptima.com is not; "Zero
    Hash" -> zerohash.com, "Kin Insurance" -> kin.com, "International Business Machines"
    -> ibm.com, "The Federal Savings Bank" -> fsbnow.com, and "Meta" -> about.meta.com are."""
    words = name_words(name)
    if not words:
        return False
    joined, initials = "".join(words), "".join(word[0] for word in words)
    return any(
        label
        and (
            any(len(word) >= 3 and word in label for word in words)
            or joined in label
            or label in joined
            or (len(initials) >= 3 and label.startswith(initials))
        )
        for label in address_names(url)
    )


def name_is_address(name: str, url: str) -> bool:
    """Whether the address is exactly the company's name or one of its words: meta.com for
    "Meta", but metalsfocus.com merely holds it."""
    words = name_words(name)
    labels = address_names(url)
    return "".join(words) in labels or any(len(word) >= 3 and word in labels for word in words)


def verify_website(url: str | None, name: str) -> SiteResult:
    if not url or not (site := homepage(url)):
        return SiteResult(status="missing")
    request = urllib.request.Request(site, headers={"User-Agent": BROWSER_USER_AGENT})
    try:
        final_url, body = visit(request, MAX_BYTES)
        page = body.decode("utf-8", errors="ignore")
    except urllib.error.HTTPError as error:
        # 400/401/403/429: the site exists but refuses automated visits (Meta answers
        # every automated visit with 400).
        blocked = error.code in (400, 401, 403, 429)
        return SiteResult(status="blocked" if blocked else "unreachable")
    except Exception:
        return SiteResult(status="unreachable")
    if lands_elsewhere(site, final_url):
        return SiteResult(status="redirected", redirected_to=domain_of(final_url))
    return SiteResult(status="confirmed" if name_on_page(name, page) else "name_not_on_page")


# ----- Reading other sites' pages as FirmFinds (careers pages, research pages) -----

ROBOT_NAME = "FirmFinds"
ROBOT_USER_AGENT = "FirmFinds/1.0 (+https://firmfinds.com)"
MAX_PAGE_BYTES = 1_000_000
STAY_AWAY = ["User-agent: *", "Disallow: /"]

GetText = Callable[[str], tuple[str, str]]  # url -> (address after redirects, text)


def get_text(url: str) -> tuple[str, str]:
    """A public https page's text, asked for as FirmFinds."""
    request = urllib.request.Request(url, headers={"User-Agent": ROBOT_USER_AGENT})
    final_url, body = visit(request, MAX_PAGE_BYTES)
    return final_url, body.decode("utf-8", errors="ignore")


class SiteReader:
    """Reads at most `max_pages` pages, each only if its site's robots.txt allows it."""

    def __init__(self, get: "GetText | None" = None, max_pages: int = 6):
        self.get = get or get_text
        self.pages_left = max_pages
        self.robots: dict[str, RobotFileParser] = {}

    def allowed(self, url: str) -> bool:
        origin = f"https://{host_of(url)}"
        if origin not in self.robots:
            rules = RobotFileParser()
            try:
                rules.parse(self.get(f"{origin}/robots.txt")[1].splitlines())
            except urllib.error.HTTPError as error:
                # As robots.txt asks: none (404) allows everything; a refusal allows nothing.
                missing = 400 <= error.code < 500 and error.code not in (401, 403)
                rules.parse([] if missing else STAY_AWAY)
            except Exception:
                rules.parse(STAY_AWAY)  # rules we couldn't read: stay away
            self.robots[origin] = rules
        return self.robots[origin].can_fetch(ROBOT_NAME, url)

    def read(self, url: str) -> tuple[str, str] | None:
        if self.pages_left <= 0 or not self.allowed(url):
            return None
        self.pages_left -= 1
        try:
            return self.get(url)
        except Exception:
            return None
