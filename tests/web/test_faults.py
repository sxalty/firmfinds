"""Unusual company names, typed on purpose, are refused or researched: never a server
error."""

import pytest

from tests.web.test_app import build, events, make_client, read_posting


@pytest.mark.parametrize(
    ("company", "status"),
    [
        ("A" * 10_000, 400),  # far too long
        ("   ", 400),  # only spaces
        ("Café ☕ 株式会社 \u200b", 200),  # accents, emoji, Japanese, a zero-width space
        ("<script>alert(1)</script><img src=x onerror=alert(2)>", 200),  # HTML in a name
    ],
)
def test_unusual_company_names_are_refused_or_researched_never_crash(company, status):
    _, client = make_client()

    response = build(client, read_posting(client), company=company)

    assert response.status_code == status
    if status == 200:
        # The page inserts only the sheet's html, so HTML typed as a name must arrive
        # there as harmless text (the raw name is only used for copying and file names).
        pack = next(data for kind, data in events(response) if kind == "pack")
        assert "<script>" not in pack["html"] and "<img" not in pack["html"]
