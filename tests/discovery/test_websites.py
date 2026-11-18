"""The website check, with fake web responses (no network)."""

import io
import urllib.error

import pytest

from firmfinds.discovery import websites
from firmfinds.discovery.websites import lands_elsewhere, verify_website


class FakeResponse(io.BytesIO):
    def __init__(self, page: str, final_url: str):
        super().__init__(page.encode())
        self.final_url = final_url

    def geturl(self) -> str:
        return self.final_url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def visit(monkeypatch, outcome):
    """outcome: (page, final_url) for a page that opens, or an exception to raise."""
    seen = []

    def urlopen(request, timeout):
        seen.append(request)
        if isinstance(outcome, Exception):
            raise outcome
        return FakeResponse(*outcome)

    monkeypatch.setattr(websites, "open_public_page", urlopen)
    return seen


def test_a_page_that_mentions_the_company_is_confirmed(monkeypatch):
    seen = visit(
        monkeypatch, ("<title>Datadog | Observability</title>", "https://www.datadoghq.com/")
    )

    assert verify_website("datadoghq.com", "Datadog").status == "confirmed"
    # Visits as a browser, because many sites refuse scripts (HTTP 403).
    assert "Mozilla" in seen[0].get_header("User-agent")


def test_a_page_that_doesnt_mention_the_company_is_not_confirmed(monkeypatch):
    visit(monkeypatch, ("<title>Datadog</title>", "https://www.datadoghq.com/"))

    assert verify_website("datadoghq.com", "VNG").status == "name_not_on_page"


def test_a_redirect_to_another_companys_site_is_reported(monkeypatch):
    visit(monkeypatch, ("<title>Inovalon</title>", "https://www.inovalon.com/"))

    result = verify_website("abilitynetwork.com", "Ability Network")

    assert (result.status, result.redirected_to) == ("redirected", "inovalon.com")


@pytest.mark.parametrize(
    "error, status",
    [
        # Meta answers every automated visit with 400 (2026-11-03).
        (urllib.error.HTTPError("https://a.example", 400, "Bad Request", {}, None), "blocked"),
        (urllib.error.HTTPError("https://a.example", 403, "Forbidden", {}, None), "blocked"),
        (urllib.error.HTTPError("https://a.example", 429, "Too many", {}, None), "blocked"),
        (urllib.error.HTTPError("https://a.example", 500, "Error", {}, None), "unreachable"),
        (TimeoutError("timed out"), "unreachable"),
    ],
)
def test_sites_that_refuse_or_fail_are_labeled(monkeypatch, error, status):
    visit(monkeypatch, error)

    assert verify_website("acme.example", "Acme").status == status


@pytest.mark.parametrize(
    ("site", "final", "moved"),
    [
        ("https://abilitynetwork.com", "https://www.inovalon.com/products/", True),
        ("https://vivial.net", "https://www.thryv.com", True),
        ("https://sportsengine.com", "https://www.sportsengine.com/", False),
        ("https://deskera.com", "https://www.deskera.co.uk", False),  # a country's site
        ("https://jamf.com", "https://www.jamf.com/en/", False),
    ],
)
def test_only_a_redirect_to_another_companys_domain_counts_as_moved(site, final, moved):
    assert lands_elsewhere(site, final) == moved
