"""The list in db/known_websites.sql, checked offline: every row is well formed, and the
companies people type most give the site a person would expect. The live check (sites
open, an AI judge, a search for doubtful ones) is evals/known_websites.py."""

import re
from pathlib import Path

import pytest

from firmfinds.discovery.known_websites import known_name_key

SEED = Path(__file__).parents[2] / "db" / "known_websites.sql"
ROW = re.compile(r"^  \('((?:[^']|'')*)', '((?:[^']|'')*)', '((?:[^']|'')*)'\),?$", re.MULTILINE)
ROWS = [tuple(part.replace("''", "'") for part in row) for row in ROW.findall(SEED.read_text())]
BY_KEY = {key: website for key, _, website in ROWS}

# Written by hand, not taken from the list: what a person expects for each name.
EXPECTED = {
    "Meta": "meta.com",
    "Meta Platforms": "meta.com",
    "Facebook": "facebook.com",
    "Instagram": "instagram.com",
    "WhatsApp": "whatsapp.com",
    "Apple": "apple.com",
    "Apple Inc.": "apple.com",
    "Amazon": "amazon.com",
    "Netflix": "netflix.com",
    "Google": "google.com",
    "Alphabet": "abc.xyz",
    "YouTube": "youtube.com",
    "Microsoft": "microsoft.com",
    "LinkedIn": "linkedin.com",
    "GitHub": "github.com",
    "Nvidia": "nvidia.com",
    "Tesla": "tesla.com",
    "Tesla, Inc.": "tesla.com",
    "Intel": "intel.com",
    "Oracle": "oracle.com",
    "Salesforce": "salesforce.com",
    "Adobe": "adobe.com",
    "Uber": "uber.com",
    "Airbnb": "airbnb.com",
    "Datadog": "datadoghq.com",
    "Walmart": "walmart.com",
    "Visa": "visa.com",
    "Home Depot": "homedepot.com",
    "The Home Depot": "homedepot.com",
    "OpenAI": "openai.com",
    "Anthropic": "anthropic.com",
    "Samsung": "samsung.com",
    "Toyota": "toyota.com",
    "Sony": "sony.com",
    "Spotify": "spotify.com",
    "TikTok": "tiktok.com",
    "Stripe": "stripe.com",
    "Shopify": "shopify.com",
    "SpaceX": "spacex.com",
    "Twitter": "x.com",
    "Dell": "dell.com",
}


def test_the_list_was_read_whole():
    assert len(ROWS) == SEED.read_text().count("\n  (")
    assert len(ROWS) >= 500


def test_no_name_appears_twice():
    keys = [key for key, _, _ in ROWS]
    assert len(keys) == len(set(keys))


@pytest.mark.parametrize(("key", "company", "website"), ROWS, ids=[row[0] for row in ROWS])
def test_every_row_is_well_formed(key, company, website):
    assert re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", website)  # a bare domain, no https://
    assert not website.startswith("www.")
    assert company.strip() == company and company
    assert key == known_name_key(key)  # the key can be reached by typing it
    assert known_name_key(company) == key  # and by typing the company's name


@pytest.mark.parametrize(("typed", "website"), EXPECTED.items())
def test_a_popular_name_gives_the_expected_site(typed, website):
    assert BY_KEY.get(known_name_key(typed)) == website
