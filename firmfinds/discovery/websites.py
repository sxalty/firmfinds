"""Checks that a suggested company website opens and is really that company's site.

The Discovery Expert may suggest a homepage that no source shows, so we visit it and
look for the company's name on the page. Only public https sites are visited, never
IP addresses or local hosts, because the URL comes from untrusted web pages.
"""

import re
import urllib.error
import urllib.request

from firmfinds.core.models import SiteResult
from firmfinds.core.urls import domain_of, host_of

TIMEOUT_SECONDS = 6
MAX_BYTES = 300_000
PUBLIC_HOST = re.compile(r"([a-z0-9-]+\.)+[a-z]{2,}")
# Many company sites refuse requests that don't look like a browser (HTTP 403), so the
# single homepage visit identifies as a common desktop browser, like a person clicking.
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0 Safari/537.36"
)
COMPANY_SUFFIXES = re.compile(r"\b(inc|llc|ltd|corp|corporation|co|company)\b\.?", re.IGNORECASE)


def homepage(url: str) -> str | None:
    """'calabrio.com' or 'http://www.calabrio.com/x' -> 'https://www.calabrio.com'."""
    text = url.strip()
    if not re.match(r"^https?://", text, re.IGNORECASE):  # phones type "Https://"
        text = "https://" + text
    host = host_of(text)
    return f"https://{host}" if PUBLIC_HOST.fullmatch(host) else None


def normalized(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower()).split())


def name_on_page(name: str, page: str) -> bool:
    """Whether the company's name (without 'Inc.' and the like) appears on the page."""
    key = normalized(COMPANY_SUFFIXES.sub("", name))
    page_text = normalized(page)
    return bool(key) and (key in page_text or key.replace(" ", "") in page_text)


def lands_elsewhere(site: str, final_url: str) -> bool:
    """Whether a homepage redirected to another company's domain (often an acquisition):
    abilitynetwork.com -> inovalon.com, but not deskera.com -> www.deskera.co.uk."""
    requested, final = domain_of(site), domain_of(final_url)
    brand = requested.split(".")[0]
    return not (final.endswith(requested) or requested.endswith(final) or brand in final)


def verify_website(url: str | None, name: str) -> SiteResult:
    if not url or not (site := homepage(url)):
        return SiteResult(status="missing")
    request = urllib.request.Request(site, headers={"User-Agent": BROWSER_USER_AGENT})
    try:
        # Safe to open: homepage() only returns public https addresses (see its checks).
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # nosec B310
            page = response.read(MAX_BYTES).decode("utf-8", errors="ignore")
            final_url = response.geturl()
    except urllib.error.HTTPError as error:
        # 401/403/429: the site exists but refuses automated visits.
        blocked = error.code in (401, 403, 429)
        return SiteResult(status="blocked" if blocked else "unreachable")
    except Exception:
        return SiteResult(status="unreachable")
    if lands_elsewhere(site, final_url):
        return SiteResult(status="redirected", redirected_to=domain_of(final_url))
    return SiteResult(status="confirmed" if name_on_page(name, page) else "name_not_on_page")
