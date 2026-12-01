"""Small URL helpers (core/urls.py) on examples; rules that hold for any address are in
test_properties.py."""

import pytest

from firmfinds.core.urls import site_domain


@pytest.mark.parametrize(
    "website, domain",
    [
        ("https://www.figma.com/about", "figma.com"),
        ("figma.com", "figma.com"),
        ("https://careers.datadoghq.com/", "careers.datadoghq.com"),
        ("", ""),
        ("http://[oops", ""),  # a broken address gives no domain, not an error
    ],
)
def test_a_websites_domain_reads_the_same_with_or_without_https(website, domain):
    assert site_domain(website) == domain
