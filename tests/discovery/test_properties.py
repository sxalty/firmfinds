"""Property-based tests (Hypothesis) for homepages."""

from hypothesis import given
from hypothesis import strategies as st

from firmfinds.discovery.websites import homepage


@given(st.text(max_size=60))
def test_a_homepage_is_a_public_https_address_or_nothing(url):
    page = homepage(url)

    if page is not None:
        assert page.startswith("https://")
        assert homepage(page) == page
