"""Small URL helpers shared by source selection and the contact checks."""

from urllib.parse import urlsplit


def domain_of(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host.removeprefix("www.")


def is_official(url: str, official_domain: str) -> bool:
    """True for the company's domain and its subdomains, not look-alikes."""
    domain = domain_of(url)
    return domain == official_domain or domain.endswith("." + official_domain)


def same_page(first: str, second: str) -> bool:
    """Compare URLs ignoring case, 'www.', and a trailing slash."""

    def key(url: str) -> str:
        parts = urlsplit(url.strip())
        return f"{domain_of(url)}{parts.path.rstrip('/').lower()}"

    return key(first) == key(second)
