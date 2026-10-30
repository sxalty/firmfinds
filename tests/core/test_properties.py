"""Property-based tests (Hypothesis) for URLs and page text.

Each test states a rule that must hold for every input, and Hypothesis tries hundreds of
generated inputs (empty, huge, odd Unicode) looking for one that breaks it. Rules that
check "never crashes" and "the output only contains what was in the input" found the
most bugs in a study of 40 Python projects (Ravi and Coblenz, OOPSLA 2025).
"""

import string

from hypothesis import given
from hypothesis import strategies as st

from firmfinds.core.pages import readable_text
from firmfinds.core.urls import domain_of, is_official, same_page

label = st.text(alphabet=string.ascii_lowercase + string.digits, min_size=1, max_size=12)
domains = st.builds(lambda name, tld: f"{name}.{tld}", label, st.sampled_from(["com", "io", "vn"]))


@given(st.text())
def test_domain_of_never_crashes_and_is_lowercase_without_www(url):
    domain = domain_of(url)

    assert domain == domain.lower()
    # No leading "www.", unless that is the whole name, like "www.com".
    assert not domain.startswith("www.") or domain.count(".") == 1


@given(domains, label)
def test_subdomains_are_official_but_look_alikes_are_not(domain, other):
    assert is_official(f"https://{domain}/about", domain)
    assert is_official(f"https://{other}.{domain}", domain)
    assert not is_official(f"https://{domain}.evil-{other}.net", domain)
    assert not is_official(f"https://x{domain}", domain)


@given(domains, st.text(alphabet=string.ascii_lowercase + "/", max_size=20))
def test_same_page_ignores_case_www_and_trailing_slash(domain, path):
    first = f"https://{domain}/{path}"
    second = f"https://WWW.{domain.upper()}/{path.upper()}/"

    assert same_page(first, second)
    assert same_page(second, first)


plain_lines = st.lists(
    st.text(alphabet=string.ascii_letters + string.digits + " .,:@+-", max_size=120),
    max_size=40,
)


@given(plain_lines, st.integers(min_value=0, max_value=3000))
def test_page_text_only_keeps_lines_from_the_page_and_respects_the_limit(lines, limit):
    page = "\n".join(lines)

    text = readable_text(page, limit)

    assert len(text) <= limit
    kept = text[:limit].splitlines()
    original = {line.strip() for line in lines}
    # Every kept line is a line of the page (the last one may be cut at the limit).
    assert all(line in original for line in kept[:-1])


@given(plain_lines, st.integers(min_value=0, max_value=3000))
def test_a_higher_limit_only_adds_text_at_the_end(lines, limit):
    page = "\n".join(lines)

    assert readable_text(page, limit * 2).startswith(readable_text(page, limit))


@given(st.text())
def test_page_text_never_crashes_on_any_markdown(markdown):
    readable_text(markdown, 1000, page_url="https://example.com")


def test_unreadable_addresses_give_an_empty_domain_instead_of_crashing():
    # Regression: "http://[oops" raised ValueError inside Python's URL parser.
    for broken in ("http://[", "https://[::1", "http://a]b"):
        assert domain_of(broken) == ""
        assert not same_page(broken, "https://example.com")


def test_www_alone_is_a_name_not_a_prefix():
    # Regression (2026-10-30): Hypothesis found that https://www.com/about wasn't counted
    # as www.com's own page, since "www." was removed and left only "com".
    assert domain_of("https://www.com/about") == "www.com"
    assert is_official("https://www.com/about", "www.com")
    assert domain_of("https://www.datadoghq.com") == "datadoghq.com"

