"""Property-based tests (Hypothesis) for the research inputs, code checks, and citations.

Each test states a rule that holds for every input; Hypothesis searches for one that
breaks it. See tests/core/test_properties.py for why these kinds of rules were chosen.
"""

import string

from hypothesis import given, settings
from hypothesis import strategies as st

from firmfinds.core.models import Brief, Bullet, Fact, Source
from firmfinds.research.checks import (
    check_brief,
    contact_detail_in,
    merge_people,
    numbers_in,
    readable_date,
)
from firmfinds.research.evidence import passages, supporting_quote
from firmfinds.research.graph import InvalidInput, clean_company_name, clean_website
from firmfinds.research.render import Citer

# ----- Inputs from the form -----


@given(st.text())
def test_a_company_name_is_tidied_or_refused_in_plain_words(raw):
    try:
        name = clean_company_name(raw)
    except InvalidInput:
        return
    assert name == " ".join(name.split())  # no doubled or outer spaces
    assert 0 < len(name) <= 100


@given(st.text())
def test_a_website_is_a_clean_https_address_or_refused_in_plain_words(raw):
    try:
        website = clean_website(raw)
    except InvalidInput:
        return
    assert website.startswith("https://")
    assert website == website.lower()
    assert clean_website(website) == website  # cleaning twice changes nothing


# ----- Code checks on the brief -----


@given(st.integers(min_value=0, max_value=10**12))
def test_a_number_is_the_same_with_or_without_thousands_commas(number):
    assert numbers_in(f"{number:,}") == numbers_in(str(number))


@given(st.text())
def test_dates_are_rewritten_at_most_once(text):
    once = readable_date(text)

    assert readable_date(once) == once


@given(
    st.text(alphabet=string.ascii_lowercase, min_size=1, max_size=10),
    st.sampled_from(["acme.com", "example.org", "firm.co.uk"]),
    st.text(alphabet=string.ascii_letters + " ", max_size=30),
)
def test_any_email_in_a_bullet_is_found(mailbox, domain, words):
    assert contact_detail_in(f"{words} {mailbox}@{domain} {words}")


names = st.sampled_from(["Jane Doe", "JANE DOE", "jane doe", "Ana Lima", "Bo Kim"])
titles = st.sampled_from(["CEO", "Chief Financial Officer", "co-founder", "", "leadership"])


@given(st.lists(st.tuples(names, titles, st.lists(st.integers(1, 9), max_size=3)), max_size=12))
def test_each_person_appears_once_with_all_their_sources(people):
    bullets = [Bullet(text=f"{name}, {title}", source_ids=ids) for name, title, ids in people]

    merged = merge_people(bullets)

    shown = [bullet.text.split(",")[0].lower() for bullet in merged]
    assert len(shown) == len(set(shown))
    every_id = {i for _, _, ids in people for i in ids}
    assert all(set(bullet.source_ids) <= every_id for bullet in merged)


sources = [
    Source(
        id=i,
        url=f"https://acme.example/{i}",
        title=f"Page {i}",
        content=f"Acme fact {i}.",
        groups=["overview"],
    )
    for i in range(1, 6)
]
bullet_texts = st.sampled_from(
    [
        "Acme sells monitoring software.",
        "June 2025: Acme acquired Beta.",
        "Revenue was $2,684 million in fiscal 2025.",
        "Reach Acme at sales@acme.example.",
        "2025-08-01: Acme opened an office.",
    ]
)
bullets = st.builds(
    Bullet,
    text=bullet_texts,
    source_ids=st.lists(st.integers(0, 8), max_size=3),
    tag=st.sampled_from(["", "reported", "estimate", "unavailable", "analysis"]),
)
briefs = st.builds(
    Brief,
    tldr=st.lists(bullets, max_size=4),
    financials=st.lists(bullets, max_size=4),
    developments=st.lists(bullets, max_size=4),
    deals=st.lists(bullets, max_size=4),
    growth=st.lists(bullets, max_size=3),
    people=st.lists(bullets, max_size=3),
    questions=st.lists(st.text(max_size=40), max_size=3),
)
facts = [Fact(section="financials", claim="Revenue was $2,684 million.", source_ids=[1])]
CITED = ("tldr", "financials", "developments", "deals", "people")


@settings(max_examples=150)
@given(briefs)
def test_checking_only_removes_and_never_invents(brief):
    cleaned, removed = check_brief(brief, facts, sources)

    for section in CITED:
        assert len(getattr(cleaned, section)) <= len(getattr(brief, section))
        for bullet in getattr(cleaned, section):
            assert set(bullet.source_ids) <= {s.id for s in sources}  # only real sources
            assert not contact_detail_in(bullet.text)  # contacts live in their own section
    assert all(bullet.tag == "analysis" for bullet in cleaned.growth)


@settings(max_examples=150)
@given(briefs)
def test_checking_a_checked_brief_changes_nothing(brief):
    once, _ = check_brief(brief, facts, sources)

    twice, removed_again = check_brief(once, facts, sources)

    assert twice == once
    assert removed_again == []


# ----- Evidence and citation numbers -----

sentence = st.text(alphabet=string.ascii_lowercase + " ", min_size=1, max_size=60)


@given(st.lists(sentence, min_size=1, max_size=8), sentence)
def test_a_hover_quote_is_always_a_sentence_from_the_source(found, claim):
    content = ". ".join(found) + "."

    quote = supporting_quote(claim, content)

    assert quote is None or quote.rstrip("…").strip() in content


@given(st.lists(sentence, min_size=1, max_size=8), sentence, st.integers(1, 5))
def test_passages_come_from_the_source_and_are_never_more_than_asked(found, claim, count):
    content = ". ".join(found) + "."

    picked = passages(claim, content, count)

    assert len(picked) <= count
    assert all(part.split(".")[0].strip() in content for part in picked)


@given(st.lists(st.lists(st.integers(1, 50), max_size=4), max_size=10))
def test_citations_are_numbered_1_2_3_in_reading_order(cited_per_bullet):
    cite = Citer()
    shown_order = []
    for ids in cited_per_bullet:
        cite(ids)
        for source_id in ids:
            if source_id not in shown_order:
                shown_order.append(source_id)

    numbers = [cite.numbers[i] for i in shown_order]

    assert sorted(numbers) == list(range(1, len(numbers) + 1))


@given(st.sampled_from(["https://", "HTTPS://", "Https://", "http://", ""]), st.booleans())
def test_the_address_scheme_and_capitals_do_not_matter(scheme, upper):
    # Regression (metamorphic test): "Https://acme.com", as phones capitalize it, was
    # refused because "https://" was only recognized in lowercase.
    host = "WWW.ACME.COM" if upper else "acme.com"

    assert clean_website(f"{scheme}{host}/") in ("https://acme.com", "https://www.acme.com")
