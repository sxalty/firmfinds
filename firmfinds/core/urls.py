"""Small URL helpers shared by source selection and the contact checks."""

from urllib.parse import urlsplit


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


def domain_of(url: str) -> str:
    return host_of(url).removeprefix("www.")


def is_official(url: str, official_domain: str) -> bool:
    """True for the company's domain and its subdomains, not look-alikes."""
    domain = domain_of(url)
    return domain == official_domain or domain.endswith("." + official_domain)


def same_page(first: str, second: str) -> bool:
    """Compare URLs ignoring case, 'www.', and a trailing slash."""

    def key(url: str) -> str:
        return f"{domain_of(url)}{path_of(url.strip()).rstrip('/').lower()}"

    return key(first) == key(second)
