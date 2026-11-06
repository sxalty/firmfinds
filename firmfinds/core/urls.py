"""Small URL helpers shared by source selection and the contact checks."""

import re
from urllib.parse import urlsplit

# A public host name like "www.datadoghq.com". The repeat is possessive (++) so it can't
# backtrack: "a.a.a.…" thousands of times took over 2 seconds with a plain one (abuse
# review, 2026-10-23). Host names are at most 253 characters (RFC 1035).
PUBLIC_HOST = re.compile(r"(?:[a-z0-9-]{1,63}+\.)++[a-z]{2,63}+")
MAX_HOST_CHARS = 253


def is_public_host(host: str) -> bool:
    return len(host) <= MAX_HOST_CHARS and bool(PUBLIC_HOST.fullmatch(host))


def host_of(url: str) -> str:
    """The lowercase host name, or "" for an address that can't be read.

    Regression (property test): an address with a stray bracket, like "http://[oops",
    made Python's URL parser raise ValueError. Addresses come from web pages, the AI,
    and the website box, so one bad link could stop a step or the whole request."""
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def path_of(url: str) -> str:
    """The address's path, or "" for an address that can't be read."""
    try:
        return urlsplit(url).path
    except ValueError:
        return ""


def secure(url: str) -> str:
    """ "http://investors.duolingo.com/x" -> "https://investors.duolingo.com/x". Search
    results sometimes give plain http; the brief only links https (debug round,
    2026-10-27: 5 of Duolingo's 15 sources were dead links)."""
    return "https://" + url[len("http://") :] if url[:7].lower() == "http://" else url


def domain_of(url: str) -> str:
    """The host without a leading "www.", unless that is the whole name: "www.com" is a
    website of its own (found by the property test, 2026-10-30: is_official said
    https://www.com/about wasn't www.com's own page)."""
    host = host_of(url)
    without = host.removeprefix("www.")
    return without if "." in without else host


# Videos and social posts repeat figures in a title or caption, with no report behind them:
# Datadog's market cap came from a YouTube title (2026-11-05). Not for financial facts.
WEAK_FINANCIAL_HOSTS = (
    "facebook.com",
    "instagram.com",
    "linkedin.com",
    "reddit.com",
    "tiktok.com",
    "twitter.com",
    "x.com",
    "youtu.be",
    "youtube.com",
)
# Where official filings and companies' own results releases are published.
PRIMARY_FINANCIAL_HOSTS = ("businesswire.com", "globenewswire.com", "prnewswire.com", "sec.gov")


def on_host(url: str, hosts: tuple[str, ...]) -> bool:
    """True for one of these hosts and its subdomains, not look-alikes such as netflix.com."""
    host = host_of(url)
    return any(host == name or host.endswith(f".{name}") for name in hosts)


def is_weak_financial_source(url: str) -> bool:
    return on_host(url, WEAK_FINANCIAL_HOSTS)


def is_official(url: str, official_domain: str) -> bool:
    """True for the company's domain and its subdomains, not look-alikes."""
    domain = domain_of(url)
    return domain == official_domain or domain.endswith("." + official_domain)


def same_page(first: str, second: str) -> bool:
    """Compare URLs ignoring case, 'www.', and a trailing slash."""

    def key(url: str) -> str:
        return f"{domain_of(url)}{path_of(url.strip()).rstrip('/').lower()}"

    return key(first) == key(second)
