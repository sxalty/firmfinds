from datetime import date

import pytest

from firmfinds.core.models import Brief, Bullet, CompanyChannel, Fact, PersonContact, Source
from firmfinds.core.pages import readable_text
from firmfinds.research.checks import (
    check_brief,
    check_contacts,
    check_financial_summary,
    country_regions,
    facts_with_strong_sources,
    lead_with_newest_revenue,
    missing_headlines,
    phone_region,
    published_phones,
    published_team_emails,
    readable_date,
)

SOURCE = Source(
    id=1,
    url="https://acme.example",
    title="Acme",
    groups=["overview"],
    content="Acme launched Acme AI in May 2025. It bought Beta in March 2019 and acquired "
    "Beta, a data tool, on August 1, 2025. It launched Acme Agents on June 9, 2026, and "
    "acquired Gamma for $20 million in April 2025. Launched on 2026-06-09 with cash flow.",
)
FACT = Fact(section="financials", claim="Revenue was $10 million in 2025.", source_ids=[1])


def brief_with(**sections) -> Brief:
    empty = {
        name: []
        for name in ("tldr", "financials", "developments", "deals", "growth", "people", "questions")
    }
    return Brief(**(empty | sections))


def test_reported_label_is_removed_outside_financials():
    # Regression: the writer labeled Recent developments bullets "Reported".
    brief = brief_with(
        developments=[Bullet(text="May 2025: Launched Acme AI.", source_ids=[1], tag="reported")],
        financials=[Bullet(text="Revenue: $10 million (2025).", source_ids=[1], tag="reported")],
    )

    cleaned, removed = check_brief(brief, [FACT], [SOURCE])

    assert cleaned.developments[0].tag == ""
    assert cleaned.financials[0].tag == "reported"
    assert removed == []


def test_outdated_and_conflicting_labels_are_kept_anywhere():
    brief = brief_with(
        deals=[Bullet(text="March 2019: Bought Beta.", source_ids=[1], tag="outdated")]
    )

    cleaned, _ = check_brief(brief, [FACT], [SOURCE])

    assert cleaned.deals[0].tag == "outdated"


# ----- Contact details -----

CONTACT_PAGE = Source(
    id=5,
    url="https://acme.example/contact",
    title="Contact",
    groups=["people"],
    content="Jane Doe, CEO: jane.doe@acme.example. Partnerships: partners@acme.example. "
    + "x" * 400
    + " Press: media@acme.example",
)
PROFILE = Source(
    id=9,
    url="https://www.linkedin.com/in/janedoe",
    title="Jane Doe - CEO - Acme | LinkedIn",
    groups=["people"],
    content="Jane Doe. CEO at Acme.",
)


def contacts_after_check(contacts=(), channels=()):
    return check_contacts(list(contacts), list(channels), [CONTACT_PAGE, PROFILE], "acme.example")


def test_email_printed_next_to_the_persons_name_is_kept():
    kept, _, removed = contacts_after_check(
        [PersonContact(name="Jane Doe", email="jane.doe@acme.example", source_ids=[5])]
    )

    assert kept[0].email == "jane.doe@acme.example"
    assert removed == []


def test_guessed_email_is_removed_without_repeating_it():
    kept, _, removed = contacts_after_check(
        [PersonContact(name="Sam Roe", email="sam.roe@acme.example", source_ids=[5])]
    )

    assert kept == []
    assert removed == ["contacts: an email for Sam Roe not shown in its sources"]


def test_someone_elses_email_is_not_attributed_to_a_person():
    # Jane Doe's email is in the source, but nowhere near "Roe", so it isn't Sam Roe's.
    # (A team mailbox like media@ would be refused earlier and not test this; a fake-bug
    # run showed that.)
    kept, _, removed = contacts_after_check(
        [PersonContact(name="Sam Roe", email="jane.doe@acme.example", source_ids=[5])]
    )

    assert kept == []
    assert removed == ["contacts: an email for Sam Roe not shown in its sources"]


def test_channel_emails_must_be_published_on_the_company_domain():
    _, kept, removed = contacts_after_check(
        channels=[
            CompanyChannel(
                channel="partnerships", label="Email", value="partners@acme.example", source_ids=[5]
            ),
            CompanyChannel(
                channel="sales", label="Fake", value="sales@evil.example", source_ids=[5]
            ),
        ]
    )

    assert [c.value for c in kept] == ["partners@acme.example"]
    assert removed == ["channels: the sales contact, not shown on the company's site"]


def test_press_emails_and_page_links_are_left_out_quietly():
    # Emails and phone numbers, not websites; press@ reaches journalists, not buyers.
    _, kept, removed = contacts_after_check(
        channels=[
            CompanyChannel(
                channel="sales", label="Press", value="media@acme.example", source_ids=[5]
            ),
            CompanyChannel(
                channel="sales", label="Page", value="https://acme.example/contact", source_ids=[5]
            ),
        ]
    )

    assert kept == []
    assert removed == []


def test_phone_numbers_on_the_company_site_are_kept_in_one_format():
    official = Source(
        id=6,
        url="https://acme.example/contact-us",
        title="Contact us",
        groups=["people"],
        content="Sales: +1 612.517.2100. Headquarters: (202) 776-2070. Partners\n"
        "866 329-4466 ext. 2",
    )
    directory = Source(
        id=7,
        url="https://directory.example/acme",
        title="Acme phone",
        groups=["people"],
        content="Acme: +1 312 555 0199",
    )
    _, kept, removed = check_contacts(
        [],
        [
            CompanyChannel(channel="sales", label="Sales", value="612-517-2100", source_ids=[6]),
            CompanyChannel(channel="general", label="Main", value="(202) 776-2070", source_ids=[6]),
            CompanyChannel(
                channel="general", label="Other", value="+1 312 555 0199", source_ids=[7]
            ),
            CompanyChannel(channel="sales", label="Typo", value="123-45", source_ids=[6]),
            CompanyChannel(
                channel="partnerships",
                label="Partners",
                value="866 329-4466 ext. 2",
                source_ids=[6],
            ),
        ],
        [official, directory],
        "acme.example",
    )

    assert [c.value for c in kept] == [
        "+1 612 517 2100",
        "+1 202 776 2070",
        "+1 866 329 4466 (press 2 when it answers)",
    ]
    assert removed == ["channels: the general contact, not shown on the company's site"]


def test_writer_text_with_an_email_or_phone_is_removed_but_figures_and_dates_are_not():
    brief = brief_with(
        people=[
            Bullet(text="Jane Doe, CEO, jane@acme.example", source_ids=[1]),
            Bullet(text="Sam Roe, CTO, +1 (212) 555-0147", source_ids=[1]),
        ],
        developments=[
            Bullet(text="Launched on 2026-06-09 with $1,050 million in cash flow.", source_ids=[1])
        ],
    )

    cash_flow = Fact(section="developments", claim="$1,050 million in cash flow.", source_ids=[1])

    cleaned, removed = check_brief(brief, [FACT, cash_flow], [SOURCE])

    assert cleaned.people == []
    assert len(cleaned.developments) == 1
    assert removed == ["people: a bullet containing an email or phone number"] * 2


def test_contact_without_a_name_is_removed():
    # Regression: an empty name gave an empty surname, which matched any text, so the
    # email was kept and then shown on the first People line.
    kept, _, removed = contacts_after_check(
        [PersonContact(name=" ", email="jane.doe@acme.example", source_ids=[5])]
    )

    assert kept == []
    assert removed == ["contacts: an email with no person's name"]


def test_the_same_person_is_listed_once_with_all_titles_and_sources():
    # Regression (the Zalo brief): two facts about one founder became two People lines.
    brief = brief_with(
        people=[
            Bullet(text="Vương Quang Khải, executive Vice President of VNG", source_ids=[7]),
            Bullet(text="Vương Quang Khải, title not found in sources", source_ids=[1, 7]),
            Bullet(text="Jane Doe, CEO", source_ids=[1]),
            Bullet(text="Jane Doe, Co-founder", source_ids=[1]),
            Bullet(text="Sam Roe, title not found in sources", source_ids=[1]),
        ]
    )
    sources = [SOURCE, Source(id=7, url="https://vng.example", title="VNG", groups=["people"])]

    cleaned, _ = check_brief(brief, [FACT], sources)

    assert [(b.text, b.source_ids) for b in cleaned.people] == [
        ("Vương Quang Khải, executive Vice President of VNG", [1, 7]),
        ("Jane Doe, CEO; Co-founder", [1]),
    ]


def test_people_without_a_real_title_are_left_out():
    # Regression (Datadog brief): the brief called Adam Blitzer "leadership". No
    # blank lines in People to know; show a title or leave the person out.
    brief = brief_with(
        people=[
            Bullet(text="Adam Blitzer, leadership", source_ids=[1]),
            Bullet(text="Jane Doe, Head of Leadership Development", source_ids=[1]),
        ]
    )

    cleaned, _ = check_brief(brief, [FACT], [SOURCE])

    assert [b.text for b in cleaned.people] == ["Jane Doe, Head of Leadership Development"]


def test_developments_and_deals_without_a_year_are_left_out():
    # Undated deals read as generated rather than informative.
    brief = brief_with(
        developments=[
            Bullet(text="Launched Acme AI.", source_ids=[1]),
            Bullet(text="June 9, 2026: Launched Acme Agents.", source_ids=[1]),
        ],
        deals=[
            Bullet(text="Acquired Beta, a data tool.", source_ids=[1]),
            Bullet(text="April 2025: Acquired Gamma for $20 million.", source_ids=[1]),
        ],
    )

    cleaned, removed = check_brief(brief, [FACT], [SOURCE])

    assert [b.text for b in cleaned.developments] == ["June 9, 2026: Launched Acme Agents."]
    assert [b.text for b in cleaned.deals] == ["April 2025: Acquired Gamma for $20 million."]
    assert removed == []


def test_a_team_mailbox_is_never_a_persons_email():
    # Regression (Datadog brief): press@ was attached to the CEO as his email.
    kept, _, removed = contacts_after_check(
        [PersonContact(name="Jane Doe", email="media@acme.example", source_ids=[5])]
    )

    assert kept == []
    assert removed == []


def test_team_emails_on_the_company_site_are_found_by_code():
    # Regression (Datadog brief): the contact page printed info@datadoghq.com, but the
    # analyst didn't record it.
    contact = Source(
        id=5,
        url="https://acme.example/contact",
        title="Contact",
        groups=["people"],
        content="Inquiries: info@acme.example. Partners: partners@acme.example. "
        "Press: press@acme.example. Jane: jane.doe@acme.example.",
    )
    elsewhere = Source(
        id=6,
        url="https://directory.example/acme",
        title="Directory",
        groups=["people"],
        content="sales@acme.example",
    )
    already = CompanyChannel(
        channel="partnerships", label="Partner team", value="partners@acme.example", source_ids=[5]
    )

    found = published_team_emails([contact, elsewhere], "acme.example", [already])

    assert [(c.channel, c.value) for c in found] == [("general", "info@acme.example")]


def test_titles_in_capitals_are_shown_in_normal_case():
    brief = brief_with(
        people=[
            Bullet(text="David Obstler, CHIEF FINANCIAL OFFICER", source_ids=[1]),
            Bullet(text="Olivier Pomel, CEO & CO-FOUNDER", source_ids=[1]),
            Bullet(text="Jane Doe, EVP, Operations", source_ids=[1]),
        ]
    )

    cleaned, _ = check_brief(brief, [FACT], [SOURCE])

    assert [b.text for b in cleaned.people] == [
        "David Obstler, Chief Financial Officer",
        "Olivier Pomel, CEO & Co-Founder",
        "Jane Doe, EVP, Operations",
    ]


@pytest.mark.parametrize(
    "domain, printed, shown",
    [
        ("acme.com.vn", "+84 28 3962 3888", "+84 28 3962 3888"),
        ("acme.com.vn", "(028) 3962 3888", "+84 28 3962 3888"),
        ("acme.vn", "0912 345 678", "+84 912 345 678"),
        ("vng.com.vn", "(8428) - 3962 3888", "+84 28 3962 3888"),  # VNG's own homepage
        ("acme.ca", "+1 416-555-0199", "+1 416 555 0199"),
        ("acme.ca", "(604) 555-0142", "+1 604 555 0142"),
        ("acme.co.uk", "+44 20 7946 0958", "+44 20 7946 0958"),
        ("acme.co.uk", "+44 (0)20 7946 0958", "+44 20 7946 0958"),
        ("acme.co.uk", "020 7946 0958", "+44 20 7946 0958"),
        ("acme.co.uk", "07911 123456", "+44 7911 123456"),
        ("acme.de", "+49 30 12345678", "+49 30 12345678"),
        ("acme.de", "+49 (0)30 1234567", "+49 30 1234567"),
        ("acme.de", "030 1234567", "+49 30 1234567"),
        ("acme.fr", "01 42 68 53 00", "+33 1 42 68 53 00"),
        ("acme.nl", "+31 20 123 4567", "+31 20 123 4567"),
        ("acme.es", "+34 912 345 678", "+34 912 34 56 78"),
        ("acme.it", "+39 06 1234 5678", "+39 06 1234 5678"),
        ("acme.ie", "+353 1 234 5678", "+353 1 234 5678"),
        ("acme.dk", "+45 32 12 34 56", "+45 32 12 34 56"),
        ("acme.com", "+44 20 7946 0958", "+44 20 7946 0958"),
    ],
)
def test_phone_numbers_from_other_countries_survive_every_step(domain, printed, shown):
    # Regression (the owner asked to test Vietnam, Canada, England, and EU countries): local
    # numbers were read as US numbers and dropped; "+44 (0)20 7946 0958" became the US
    # number +1 (207) 946 0958; "+49 30 12345678" was cut short; the page cleaner
    # dropped French, German, and Irish lines.
    page = readable_text(f"* [Home](/)\nCall us\n{printed}\n", limit=6000)
    contact = Source(
        id=1, url=f"https://{domain}/contact", title="Contact", groups=["people"], content=page
    )
    channel = CompanyChannel(channel="general", label="Main", value=printed, source_ids=[1])

    _, kept, removed = check_contacts([], [channel], [contact], domain)

    assert [c.value for c in kept] == [shown]
    assert removed == []


@pytest.mark.parametrize(
    "domain, region",
    [
        ("vng.com.vn", "VN"),
        ("acme.co.uk", "GB"),
        ("acme.de", "DE"),
        ("acme.com", "US"),
        ("acme.eu", "US"),
        ("acme.io", "US"),
        ("acme.ai", "US"),
    ],
)
def test_local_numbers_are_read_in_the_websites_country(domain, region):
    assert phone_region(domain) == region


def test_phone_lines_on_the_company_site_are_found_and_sorted_by_their_label():
    # Phone numbers matter as much as emails. Regression (Datadog brief): the main
    # line appeared in some runs and not others, depending on the model.
    contact = Source(
        id=4,
        url="https://acme.co.uk/contact",
        title="Contact",
        groups=["people"],
        content="Call us\n020 7946 0958\nSales\n020 7946 0959 ext. 2\n"
        "Partner enquiries: +44 20 7946 0960\nFax: 020 7946 0961\nSupport\n020 7946 0962\n"
        "## Sydney\n+61 2 9262 1443\n## Toll-free\n0800 123 4567",
    )
    directory = Source(
        id=5,
        url="https://directory.example/acme",
        title="Directory",
        groups=["people"],
        content="Acme: 020 7946 0963",
    )
    already = CompanyChannel(
        channel="general", label="Main", value="+44 20 7946 0958", source_ids=[4]
    )

    found = published_phones([contact, directory], "acme.co.uk", [already])

    assert [(c.channel, c.label, c.value) for c in found] == [
        ("sales", "Sales line", "+44 20 7946 0959 (press 2 when it answers)"),
        ("partnerships", "Partner line", "+44 20 7946 0960"),
        # Offices are named by country, as companies often list one per country.
        ("general", "Phone (Australia)", "+61 2 9262 1443"),
        ("general", "Toll-free line", "+44 800 123 4567"),
    ]


def test_source_numbers_typed_into_the_text_become_citations():
    # Regression (Telkom Indonesia brief): "[10]" in the text looked like a figure no fact
    # supports, so four true financial results were removed.
    fact = Fact(section="financials", claim="2024 revenue was Rp149,967 billion.", source_ids=[1])
    brief = brief_with(
        financials=[Bullet(text="2024 revenue was Rp149,967 billion [1].", tag="reported")],
        tldr=[Bullet(text="Telkom sells broadband [1, 7].", source_ids=[])],
    )
    sources = [SOURCE, Source(id=7, url="https://b.example", title="B", groups=["overview"])]

    cleaned, removed = check_brief(brief, [fact], sources)

    assert [(b.text, b.source_ids) for b in cleaned.financials] == [
        ("2024 revenue was Rp149,967 billion.", [1])
    ]
    assert cleaned.tldr[0].source_ids == [1, 7]
    assert removed == []


def test_numeric_dates_are_written_in_words():
    # Regression (VNG, Lightspeed briefs): "2025-08-01: …" next to "April 23, 2025: …".
    brief = brief_with(deals=[Bullet(text="2025-08-01: Acquired Beta.", source_ids=[1])])

    cleaned, _ = check_brief(brief, [FACT], [SOURCE])

    assert cleaned.deals[0].text == "August 1, 2025: Acquired Beta."


def test_titles_are_tidied_without_breaking_acronyms_and_vague_ones_are_left_out():
    brief = brief_with(
        people=[
            Bullet(text="Le Hong Minh, chairman and chief executive officer", source_ids=[1]),
            Bullet(text="Jonathan Bean, Executive Vice President, EMEA", source_ids=[1]),
            Bullet(text="Nguyen Le Thanh, key person at VNG Corporation", source_ids=[1]),
        ]
    )

    cleaned, _ = check_brief(brief, [FACT], [SOURCE])

    assert [b.text for b in cleaned.people] == [
        "Le Hong Minh, Chairman and Chief Executive Officer",
        "Jonathan Bean, Executive Vice President, EMEA",
    ]


def test_channels_are_checked_against_every_page_and_filed_by_their_label():
    contact = Source(
        id=4,
        url="https://acme.co.id/contact",
        title="Contact",
        groups=["people"],
        content="Partners: partners@acme.co.id. HR: hr-support@acme.co.id. "
        "Partner WhatsApp: +62 821 1407 0007",
    )
    channels = [
        # Regression (Lightspeed): a real email dropped because the analyst cited a page
        # that doesn't print it.
        CompanyChannel(
            channel="partnerships", label="Partners", value="partners@acme.co.id", source_ids=[1]
        ),
        # Regression (Sinch): an HR mailbox shown as a contact.
        CompanyChannel(
            channel="general", label="HR", value="hr-support@acme.co.id", source_ids=[4]
        ),
        # Regression (Telkom Indonesia): a partner line filed under Main contact.
        CompanyChannel(
            channel="general", label="Partner WhatsApp", value="+62 821 1407 0007", source_ids=[4]
        ),
    ]

    _, kept, removed = check_contacts([], channels, [SOURCE, contact], "acme.co.id")

    assert [(c.channel, c.value, c.source_ids) for c in kept] == [
        ("partnerships", "partners@acme.co.id", [4]),
        ("partnerships", "+62 821 1407 0007", [4]),
    ]
    assert removed == []


def test_short_hotlines_are_found_next_to_the_word_hotline():
    # Known limit from the 2026-10-16 tests: Fawry prints its 5-digit hotline "19021",
    # which the phone scanner skipped. A hotline only rings inside its country, so it is
    # shown as printed, named by country, and only when "hotline" is written next to it.
    home = Source(
        id=2,
        url="https://fawry.com",
        title="Fawry",
        groups=["overview"],
        content="Fawry, Egypt's leading payments company, founded 2008.\n"
        "Call our hotline: 19021\nOffices in Cairo since 2024.",
    )

    found = published_phones([home], "fawry.com", [])

    assert [(c.channel, c.label, c.value) for c in found] == [
        ("general", "Hotline (Egypt)", "19021")
    ]


def test_a_hotline_in_a_country_without_a_sample_number_is_named_by_its_code(monkeypatch):
    # Found by the type checker (2026-11-01): the country's name comes from the phone
    # library's sample number, which a few regions lack; the hotline used to crash then.
    # Country names are built once from sample numbers (country_regions); build them
    # first, or every later test would lose them (random test order found this).
    country_regions()
    monkeypatch.setattr("phonenumbers.example_number", lambda region: None)
    home = Source(
        id=2,
        url="https://fawry.com",
        title="Fawry",
        groups=["overview"],
        content="Fawry, Egypt's leading payments company.\nCall our hotline: 19021",
    )

    found = published_phones([home], "fawry.com", [])

    assert [(c.label, c.value) for c in found] == [("Hotline (EG)", "19021")]


def test_a_call_center_number_is_a_hotline_too():
    # The owner, checking fawry.com: it prints "Call Center: 16421", which only "hotline" missed.
    home = Source(
        id=2,
        url="https://fawry.com",
        title="Fawry",
        groups=["overview"],
        content="Fawry, Egypt's leading payments company.\nCall Center: 16421",
    )

    found = published_phones([home], "fawry.com", [])

    assert [(c.label, c.value) for c in found] == [("Call center (Egypt)", "16421")]


def test_years_and_unknown_short_numbers_are_not_hotlines():
    # Without "hotline" next to it, or a country to dial it in, a short number is left out.
    home = Source(
        id=2,
        url="https://acme.com",
        title="Acme",
        groups=["overview"],
        content="Founded 2024. Hotline: 19021. Serving 2,000 customers.",
    )

    assert published_phones([home], "acme.com", []) == []


def test_phone_numbers_are_only_taken_from_contact_pages_and_the_homepage():
    # Regression (Lightspeed): its "Find a Lightspeed Expert" page lists resellers' numbers.
    experts = Source(
        id=8,
        url="https://acme.com/experts",
        title="Experts",
        groups=["people"],
        content="Partner reseller BV\n+31 85 048 0200",
    )
    home = Source(
        id=1,
        url="https://acme.com",
        title="Home",
        groups=["people"],
        content="Call us\n+1 514 907 1801",
    )

    found = published_phones([experts, home], "acme.com", [])

    assert [c.value for c in found] == ["+1 514 907 1801"]


def test_a_dated_item_whose_year_is_not_in_its_source_is_left_out():
    # Regression (VNG brief): the source said "reported by Nikkei Asia on May 15" with no
    # year; the brief said "May 15, 2026" in one run and 2025 in another.
    article = Source(
        id=5,
        url="https://news.example/vng",
        title="VNG news",
        groups=["news_deals"],
        published_date="Mon, 08 Jun 2026 02:00:51 GMT",
        content="VNG partners with Nvidia, according to a report by Nikkei Asia on May 15. "
        "Shareholders met at the annual meeting.",
    )
    brief = brief_with(
        deals=[Bullet(text="May 15, 2026: VNG partnered with Nvidia.", source_ids=[5])],
        developments=[
            # Dated with the article's own date, or a few days before it: kept.
            Bullet(text="June 8, 2026: Shareholders met.", source_ids=[5]),
            Bullet(text="2026-06-05: Shareholders met.", source_ids=[5]),
        ],
    )

    cleaned, _ = check_brief(brief, [FACT], [article])

    assert cleaned.deals == []
    assert [b.text for b in cleaned.developments] == [
        "June 8, 2026: Shareholders met.",
        "June 5, 2026: Shareholders met.",
    ]


@pytest.mark.parametrize(
    "written, shown",
    [
        ("2025-08-01: Acquired Beta.", "August 1, 2025: Acquired Beta."),
        ("15/09/2026: Acquired Beta.", "September 15, 2026: Acquired Beta."),
        ("12-12-2025: Acquired Beta.", "December 12, 2025: Acquired Beta."),
        ("05/06/2026: Acquired Beta.", "05/06/2026: Acquired Beta."),  # May 6 or June 5?
    ],
)
def test_numeric_dates_become_words_unless_they_read_both_ways(written, shown):
    assert readable_date(written) == shown


def test_a_country_named_before_a_number_says_how_to_read_it():
    # Regression (Foodics, Saudi Arabia, on foodics.com): "United Arab Emirates
    # 8003663427" was shown as the US toll-free number +1 800 366 3427.
    home = Source(
        id=1,
        url="https://foodics.com",
        title="Foodics",
        groups=["people"],
        content="Saudi Arabia\u00a0 8001000119 | United Arab Emirates\u00a0 8003663427 | "
        "Egypt 15796\nCall +965 2220 4000 in Kuwait",
    )

    found = published_phones([home], "foodics.com", [])

    assert [(c.label, c.value) for c in found] == [
        ("Phone (Saudi Arabia)", "+966 800 100 0119"),
        ("Phone (United Arab Emirates)", "+971 800 3663427"),
        ("Phone (Kuwait)", "+965 2220 4000"),
    ]


def test_a_number_of_unknown_country_on_a_com_site_is_left_out_not_guessed():
    # The page shows other countries' codes, so a bare number could be from any of them.
    home = Source(
        id=1,
        url="https://acme.com",
        title="Acme",
        groups=["people"],
        content="Dubai office +971 4 361 6637\nCall us\n800 366 3427",
    )

    found = published_phones([home], "acme.com", [])

    assert [c.value for c in found] == ["+971 4 361 6637"]


def test_an_analyst_number_is_read_in_the_country_its_label_names():
    home = Source(
        id=1,
        url="https://foodics.com",
        title="Foodics",
        groups=["people"],
        content="United Arab Emirates 8003663427",
    )
    channel = CompanyChannel(
        channel="general", label="UAE line", value="8003663427", source_ids=[1]
    )

    _, kept, _ = check_contacts([], [channel], [home], "foodics.com")

    assert [c.value for c in kept] == ["+971 800 3663427"]


def test_the_same_person_in_different_capitals_is_listed_once():
    # Found by a fake-bug run: "JANE DOE" and "Jane Doe" weren't tested together.
    brief = brief_with(
        people=[
            Bullet(text="JANE DOE, CEO", source_ids=[1]),
            Bullet(text="Jane Doe, Co-founder", source_ids=[1]),
        ]
    )

    cleaned, _ = check_brief(brief, [FACT], [SOURCE])

    assert [b.text for b in cleaned.people] == ["JANE DOE, CEO; Co-founder"]


@pytest.mark.parametrize(
    "text, region",
    [
        ("United Arab Emirates", "AE"),
        ("our UAE office", "AE"),
        ("Mexico City", "MX"),
        ("Atlanta, Georgia", None),  # a US state, not the country
        ("Santa Fe, New Mexico", None),
        ("Newark, New Jersey", None),
        ("ask Jordan Lee", None),
    ],
)
def test_country_names_that_are_us_states_or_first_names_dont_count(text, region):
    from firmfinds.research.checks import country_named_in

    assert country_named_in(text) == region


def test_a_date_written_with_leading_zeros_supports_the_same_date_in_words():
    # Regression (Rappi brief): the fact said 2025-09-08; "September 8" was removed as an
    # unsupported number.
    fact = Fact(
        section="financials",
        claim="Rappi raised a $25M Series F.",
        source_ids=[1],
        date="2025-09-08",
    )
    brief = brief_with(
        financials=[
            Bullet(
                text="Rappi raised a $25M Series F on September 8, 2025.",
                source_ids=[1],
                tag="reported",
            )
        ]
    )

    cleaned, removed = check_brief(brief, [fact], [SOURCE])

    assert removed == []
    assert len(cleaned.financials) == 1


def test_a_title_contained_in_another_is_not_repeated():
    # Regression (Rappi brief): "Simón Borrero, CEO and Co-Founder; Co-Founder".
    brief = brief_with(
        people=[
            Bullet(text="Simón Borrero, CEO and Co-Founder", source_ids=[1]),
            Bullet(text="Simón Borrero, Co-Founder", source_ids=[1]),
        ]
    )

    cleaned, _ = check_brief(brief, [FACT], [SOURCE])

    assert [b.text for b in cleaned.people] == ["Simón Borrero, CEO and Co-Founder"]


def test_developments_and_deals_are_listed_newest_first():
    # Regression (Foodics brief): June 2026 was listed before August 2026.
    src = Source(
        id=1,
        url="https://acme.example",
        title="Acme",
        groups=["news_deals"],
        content="June 22, 2026 Acme bought Norma. August 24, 2026 Acme renewed B.Laban. "
        "In 2019 Acme partnered with L'Oréal. July 2018 Acme acquired Lavito.",
    )
    brief = brief_with(
        deals=[
            Bullet(text="June 22, 2026: Acme bought Norma.", source_ids=[1]),
            Bullet(text="2019: Acme partnered with L'Oréal.", source_ids=[1]),
            Bullet(text="August 24, 2026: Acme renewed its B.Laban partnership.", source_ids=[1]),
            Bullet(text="July 2018: Acme acquired Lavito.", source_ids=[1]),
        ]
    )

    cleaned, _ = check_brief(brief, [FACT], [src])

    assert [b.text.split(":")[0] for b in cleaned.deals] == [
        "August 24, 2026",
        "June 22, 2026",
        "2019",
        "July 2018",
    ]


def test_a_one_word_title_in_capitals_is_an_acronym_and_kept():
    # Regression (Booksy brief): "CPCO" became "Cpco".
    brief = brief_with(people=[Bullet(text="Greg Sheppard, CPCO", source_ids=[1])])

    cleaned, _ = check_brief(brief, [FACT], [SOURCE])

    assert cleaned.people[0].text == "Greg Sheppard, CPCO"


def test_a_contact_labeled_as_support_is_left_out_and_citations_are_capped():
    # Regressions (Booksy, Foodics briefs): "Support Team: info.us@…" was shown, and a
    # number in every page's footer was cited 11 times.
    pages = [
        Source(
            id=n,
            url=f"https://acme.example/{n}",
            title="Page",
            groups=["people"],
            content="Support Team: info.us@acme.example. Call +1 866 329 4466",
        )
        for n in range(1, 6)
    ]
    channels = [
        CompanyChannel(
            channel="general", label="Support Team", value="info.us@acme.example", source_ids=[3]
        ),
        CompanyChannel(
            channel="general", label="Main line", value="+1 866 329 4466", source_ids=[4]
        ),
    ]

    _, kept, _ = check_contacts([], channels, pages, "acme.example")

    assert [(c.value, c.source_ids) for c in kept] == [("+1 866 329 4466", [1, 4])]


# ----- Aimed at mutants that survived mutation testing -----


def test_checking_never_changes_the_writers_original_brief():
    original = brief_with(
        developments=[Bullet(text="2025-08-01: Acme opened.", source_ids=[1, 99])]
    )
    before = original.model_copy(deep=True)

    check_brief(original, [], [SOURCE])

    assert original == before


def test_growth_lines_keep_only_real_sources_and_caveats_lose_typed_numbers():
    brief = brief_with(growth=[Bullet(text="Room to grow.", source_ids=[1, 99])])
    brief.caveats = ["Sources disagree on revenue [3]."]

    cleaned, _ = check_brief(brief, [], [SOURCE])

    assert cleaned.growth[0].source_ids == [1]
    assert cleaned.caveats == ["Sources disagree on revenue."]


def test_a_typed_citation_is_added_to_the_sources_already_cited():
    brief = brief_with(tldr=[Bullet(text="Acme sells software [2].", source_ids=[1])])
    second = SOURCE.model_copy(update={"id": 2, "url": "https://acme.example/2"})

    cleaned, _ = check_brief(brief, [], [SOURCE, second])

    assert cleaned.tldr[0].source_ids == [1, 2]


def test_a_missing_source_does_not_stop_the_date_check_on_the_next_one():
    brief = brief_with(
        developments=[Bullet(text="May 2025: Acme launched Acme AI.", source_ids=[99, 1])]
    )

    cleaned, _ = check_brief(brief, [], [SOURCE])

    assert len(cleaned.developments) == 1


def test_items_in_the_same_year_are_sorted_by_month_then_day():
    brief = brief_with(
        developments=[
            Bullet(text="2025: Acme grew.", source_ids=[1]),
            Bullet(text="March 2025: Acme hired a CFO.", source_ids=[1]),
            Bullet(text="Aug 1, 2025: Acme bought Beta.", source_ids=[1]),
            Bullet(text="August 20, 2025: Acme opened in Austin.", source_ids=[1]),
        ]
    )
    source = SOURCE.model_copy(
        update={"content": "In March 2025, on Aug 1, 2025, on August 20, 2025, all in 2025."}
    )

    cleaned, _ = check_brief(brief, [], [source])

    assert [b.text.split(":")[0] for b in cleaned.developments] == [
        "August 20, 2025",
        "Aug 1, 2025",
        "March 2025",
        "2025",
    ]


def test_the_31st_of_a_month_is_a_day_not_a_year():
    assert readable_date("31/12/2025: Acme closed its books.").startswith("December 31, 2025")


def test_two_word_titles_in_capitals_are_put_in_normal_case():
    from firmfinds.research.checks import tidy_title

    assert tidy_title("CHIEF OFFICER") == "Chief Officer"


def test_an_email_named_near_the_person_only_on_a_middle_mention_is_kept():
    far = " filler" * 80
    content = (
        f"Write to jo@acme.example.{far} Contact Jo Lee at jo@acme.example.{far} "
        "Or jo@acme.example."
    )
    source = SOURCE.model_copy(update={"content": content})
    contact = PersonContact(name="Jo Lee", email="jo@acme.example", source_ids=[1])

    kept, _, _ = check_contacts([contact], [], [source], "acme.example")

    assert [c.email for c in kept] == ["jo@acme.example"]


def test_a_team_mailbox_given_for_one_person_does_not_stop_the_next_persons_check():
    source = SOURCE.model_copy(
        update={"content": "Jo Lee: jo@acme.example. Press: press@acme.example."}
    )
    contacts = [
        PersonContact(name="Ann Press", email="press@acme.example", source_ids=[1]),
        PersonContact(name="Jo Lee", email="jo@acme.example", source_ids=[1]),
    ]

    kept, _, _ = check_contacts(contacts, [], [source], "acme.example")

    assert [c.name for c in kept] == ["Jo Lee"]


def test_the_date_check_skips_an_unknown_source_and_reads_the_next():
    from firmfinds.research.checks import year_in_sources

    bullet = Bullet(text="May 2025: Acme launched Acme AI.", source_ids=[99, 1])

    assert year_in_sources(bullet, {1: SOURCE})


FIGURES = [
    Bullet(text="Revenue: $3.43 billion in fiscal 2025, up 28% year over year.", tag="reported"),
    Bullet(text="Free cash flow: $279 million in Q2 2026.", tag="reported"),
    Bullet(text="Valuation: not found in the sources checked", tag="unavailable"),
]


def test_the_financial_summary_stays_when_it_uses_only_figures_shown():
    brief = brief_with(
        financials=FIGURES,
        financial_summary="Growing 28% with positive cash flow: likely has budget.",
    )

    kept, note = check_financial_summary(brief)

    assert kept.financial_summary == brief.financial_summary and note is None


def test_a_financial_summary_with_a_figure_not_shown_is_removed_and_explained():
    # The summary is the AI's reading of the figures, so it may not bring its own.
    brief = brief_with(financials=FIGURES, financial_summary="Growing 35% a year: has budget.")

    kept, note = check_financial_summary(brief)

    assert kept.financial_summary == ""
    assert note and "35" in note


def test_no_financial_summary_from_a_single_figure():
    brief = brief_with(financials=FIGURES[:1], financial_summary="Growing 28%: likely has budget.")

    kept, note = check_financial_summary(brief)

    assert kept.financial_summary == "" and note is None


def test_headline_figures_the_writer_left_out_are_named_for_the_run_log():
    # Regression (3 tuned RAG briefs): free cash flow was found every time, shown never.
    facts = [
        Fact(section="financials", claim="Q2 2026 revenue was $1.12 billion.", source_ids=[1]),
        Fact(section="financials", claim="Free cash flow was $279 million.", source_ids=[1]),
    ]
    brief = brief_with(
        financials=[Bullet(text="Revenue: $1.12 billion in Q2 2026.", tag="reported")]
    )

    assert missing_headlines(facts, brief) == ["free cash flow"]


def test_a_label_typed_into_a_financial_bullet_is_removed():
    # Runs 3 and 6 (2026-10-28): "(reported)" and "Tag: 'reported'" next to the label.
    fact = Fact(section="financials", claim="Q2 2026 revenue was $1.12 billion.", source_ids=[1])
    text = "Revenue: $1.12 billion in Q2 2026."
    typed = [
        Bullet(text=f"{text} (reported)", source_ids=[1], tag="reported"),
        Bullet(text=f"{text} Tag: 'reported'", source_ids=[1], tag="reported"),
        Bullet(text=f"{text} reported", source_ids=[1], tag="reported"),
    ]

    cleaned, _ = check_brief(brief_with(financials=typed), [fact], [SOURCE])

    assert [b.text for b in cleaned.financials] == [text, text, text]


def test_an_older_quarter_shown_instead_of_the_newest_is_named_for_the_run_log():
    # Datadog (2026-10-28): the facts had Q2 2026, the brief showed Q4 2025.
    facts = [
        Fact(section="financials", claim="Q2 2026 revenue was $1.12 billion.", source_ids=[1]),
        Fact(section="financials", claim="Q4 2025 revenue was $953 million.", source_ids=[1]),
    ]
    brief = brief_with(
        financials=[Bullet(text="Revenue: $953 million in Q4 2025.", tag="reported")]
    )

    assert missing_headlines(facts, brief) == ["latest quarter (Q2 2026)"]


def test_a_summary_figure_matches_the_same_figure_written_with_a_trailing_zero():
    # Regression (Datadog, 2026-10-28): "$5 billion in cash" was removed because the
    # section showed "$5.0 billion".
    shown = [
        Bullet(text="Revenue: $1.12 billion in Q2 2026, up 36%.", tag="reported"),
        Bullet(text="Cash: cash and equivalents were $5.0 billion.", tag="reported"),
    ]
    brief = brief_with(financials=shown, financial_summary="Growing 36% with $5 billion in cash.")

    kept, note = check_financial_summary(brief)

    assert kept.financial_summary == brief.financial_summary and note is None


def test_cash_written_with_a_comma_counts_as_shown():
    facts = [
        Fact(
            section="financials",
            claim="Cash and cash equivalents were $5.0 billion.",
            source_ids=[1],
        )
    ]
    brief = brief_with(
        financials=[
            Bullet(
                text="Cash: Cash, cash equivalents, and securities: $5.0 billion.", tag="reported"
            )
        ]
    )

    assert missing_headlines(facts, brief) == []


# ----- The same amount written in another unit (Datadog, 2026-11-05) -----


def financials_after_check(claim: str, text: str) -> list[str]:
    """The financial bullets left when a fact says `claim` and the writer wrote `text`."""
    fact = Fact(section="financials", claim=claim, source_ids=[1])
    brief = brief_with(financials=[Bullet(text=text, source_ids=[1], tag="reported")])
    cleaned, _ = check_brief(brief, [fact], [SOURCE])
    return [bullet.text for bullet in cleaned.financials]


@pytest.mark.parametrize(
    ("claim", "text"),
    [
        # The real case: Datadog's revenue showed as "not found" though a source had it.
        ("Q3 2026 revenue was $1.20 billion.", "Revenue: Q3 2026 was $1,200 million."),
        ("Revenue was $1,200 million.", "Revenue: $1.2 billion."),
        ("Revenue was $1.2B.", "Revenue: $1,200M."),
        ("Net sales were SEK 27,080m.", "Revenue: SEK 27.08 billion."),
        ("Revenue was 13 trillion VND.", "Revenue: 13,000 billion VND."),
        # The unit is said once for a range.
        ("Guidance is $1.19 to $1.20 billion.", "Outlook: $1.19 billion."),
        ("Guidance is $1.19-$1.20 billion.", "Outlook: $1,190 million."),
        # How filings write a loss, and a currency between the number and its unit.
        ("Operating loss was $(44) million.", "Profitability: operating loss of $44 million."),
        ("A loss of (286) VND Bn in 2024.", "Profitability: a loss of VND 286B in 2024."),
        # A year just before an amount isn't part of it (Ramp, Notion).
        (
            "ARR passed $1.5 billion by June 2026 and $2 billion later.",
            "Revenue: $1.5 billion by June 2026 and $2 billion later.",
        ),
        (
            "ARR was $250 million in 2023 to $600 million.",
            "Revenue: $250 million in 2023 to $600 million.",
        ),
        # Written out in full, with no unit at all.
        ("Revenue was $1,200,000,000.", "Revenue: $1.2 billion."),
    ],
)
def test_an_amount_in_another_unit_is_the_same_figure(claim, text):
    assert financials_after_check(claim, text) == [text]


@pytest.mark.parametrize(
    ("claim", "text"),
    [
        # A different amount, even if close: the writer may not invent or round figures.
        ("Revenue was $1.20 billion.", "Revenue: $1,300 million."),
        ("Revenue was $3.43 billion.", "Revenue: $3,427.2 million."),
        ("Revenue was $1.20 billion.", "Revenue: $1,200 billion."),
        # The right digits in the wrong unit: 1,000 times off (2026-11-05).
        ("Revenue was $1.20 billion.", "Revenue: $1.20 million."),
        ("Revenue was $500 million.", "Revenue: $500 billion."),
        ("Revenue was $1,200 million.", "Revenue: $1,200 billion."),
        ("Guidance is $1.19 to $1.20 billion.", "Outlook: $1.19 million."),
        # A number elsewhere in the fact isn't the amount.
        ("Q3 revenue was $1.20 billion.", "Revenue: $3 billion."),
        # The digits of a converted amount don't support a number that isn't an amount.
        ("Revenue was $1.20 billion.", "Key metric: 1,200 customers."),
    ],
)
def test_a_different_amount_is_still_removed(claim, text):
    assert financials_after_check(claim, text) == []


@pytest.mark.parametrize(
    ("claim", "text", "shown"),
    [
        ("Revenue was $3,427.2 million.", "Revenue: $3.4 billion.", "Revenue: $3,427.2 million."),
        # The percentage elsewhere in the fact doesn't count; the amount does (Datadog).
        (
            "Market cap was $97.47B, revenue up 97%.",
            "Market cap: $97 billion.",
            "Market cap: $97.47B.",
        ),
    ],
)
def test_a_rounded_amount_is_shown_exactly_as_its_source_states_it(claim, text, shown):
    assert financials_after_check(claim, text) == [shown]


def test_the_summary_may_write_a_shown_amount_in_another_unit():
    bullets = [
        Bullet(text="Revenue: $1,200 million.", source_ids=[1], tag="reported"),
        Bullet(text="Cash: $5,200 million.", source_ids=[1], tag="reported"),
    ]
    summary = "With $5.2 billion in cash: likely has budget."
    brief = brief_with(financials=bullets).model_copy(update={"financial_summary": summary})
    assert check_financial_summary(brief)[0].financial_summary == summary
    invented = brief.model_copy(update={"financial_summary": "With $5.3 billion in cash."})
    assert check_financial_summary(invented)[0].financial_summary == ""


def test_the_summary_may_not_change_a_shown_amounts_unit():
    bullets = [
        Bullet(text="Revenue: $1.2 billion.", source_ids=[1], tag="reported"),
        Bullet(text="Cash: $5.2 billion.", source_ids=[1], tag="reported"),
    ]
    summary = "With $5.2 million in cash: careful with budgets."
    brief = brief_with(financials=bullets).model_copy(update={"financial_summary": summary})
    assert check_financial_summary(brief)[0].financial_summary == ""


def test_b2b_is_not_an_amount():
    assert financials_after_check("B2B revenue was $5 million.", "Revenue: B2B was $5 million.")


# ----- The newest revenue figure -----

TODAY = date(2026, 11, 5)
OLD_LINE = "Revenue: about $600 million ARR as of December 2025."


def revenue_fact(claim: str, when: str | None = "2026-07", kind="estimate") -> Fact:
    return Fact(section="financials", claim=claim, source_ids=[6], date=when, kind=kind)


def revenue_line(facts: list[Fact], line: str = OLD_LINE, tag="estimate") -> Bullet:
    brief = brief_with(financials=[Bullet(text=line, source_ids=[5], tag=tag)])
    return lead_with_newest_revenue(brief, facts, "Notion", TODAY).financials[0]


def test_the_newest_revenue_figure_leads_when_the_writer_left_it_out():
    sacra = "Sacra estimates Notion reached about $865 million in ARR in July 2026."

    line = revenue_line([revenue_fact(sacra)])

    assert line.text == f"Revenue: {sacra} Earlier: about $600 million ARR as of December 2025."
    assert line.source_ids == [5, 6]
    assert line.tag == "estimate"


def test_a_revenue_line_already_as_new_as_the_facts_stays_as_written():
    current = "Revenue: about $865 million ARR in July 2026, estimated by Sacra."
    fact = revenue_fact("Sacra estimates Notion reached about $865 million in ARR in July 2026.")

    assert revenue_line([fact], current).text == current


@pytest.mark.parametrize(
    "claim, when",
    [  # Each of these was added to a real saved brief by a looser version of this check.
        ("Notion guided to Q4 2026 revenue of $1.19 billion.", "2026-11-04"),
        ("Notion is targeting $900 million in revenue by the end of 2026.", "2026-07"),
        ("In its 2019 IPO filing Notion reported 2018 revenue of $198 million.", "2026-07"),
        ("As of October 8, 2026, Notion had a market cap of $98B and revenue of $3.97B.", None),
        ("Notion has raised $343M; annual revenue is estimated at $1B - $10B.", "2026-10"),
        ("Notion's unearned revenue and deposits were $594,205 at June 30, 2026.", None),
        ("Notion's enterprise ARR reached $500 million in July 2026.", "2026-07"),
        ("About half of Notion's $600M ARR came from AI in July 2026.", "2026-07"),
        ("Rival Acme reached $865 million in ARR in July 2026.", "2026-07"),  # another company
        ("Notion's revenue will reach $2 billion in December 2026.", "2026-12"),  # future
        ("Notion's revenue was large in July 2026.", "2026-07"),  # no amount
        ("Notion's revenue was $865 million.", None),  # no month
    ],
)
def test_figures_that_arent_the_whole_companys_latest_revenue_are_left_out(claim, when):
    assert revenue_line([revenue_fact(claim, when)]).text == OLD_LINE


@pytest.mark.parametrize("newer", ["Q2'26", "Q2 2026", "Q2/2026", "Q2 FY26", "2Q26", "June 2026"])
def test_a_newer_period_however_its_written_isnt_called_earlier(newer):
    # Nubank's "Q2'26" wasn't read as a date, so Q1 led and Q2 showed as "Earlier".
    fact = revenue_fact("Notion's revenue surpassed $5 billion in Q1 2026.", None, "reported")
    line = f"Revenue: $5.9 billion for {newer}."

    assert revenue_line([fact], line, "reported").text == line


def test_a_missing_revenue_line_isnt_filled_in():
    fact = revenue_fact("Sacra estimates Notion reached about $865 million in ARR in July 2026.")

    line = revenue_line([fact], "Revenue: not found in the sources checked", "unavailable")

    assert line.source_ids == [5] and "865" not in line.text


# ----- Financial lines rest on reports, not videos or social posts -----


def web_source(source_id: int, url: str) -> Source:
    return Source(id=source_id, url=url, title="Page", groups=["financials"], content="$5 million")


VIDEO = "https://www.youtube.com/watch?v=abc"
REPORT = "https://investors.acme.example/results"


def test_a_financial_line_cited_only_to_a_video_is_removed_with_a_note():
    brief = brief_with(financials=[Bullet(text="Market cap: $5 million.", source_ids=[1])])
    facts = [Fact(section="financials", claim="Market cap $5 million", source_ids=[1])]

    cleaned, removed = check_brief(brief, facts, [web_source(1, VIDEO)])

    assert cleaned.financials == []
    assert "video or social post" in removed[0]


def test_a_financial_line_with_a_report_too_keeps_only_the_report():
    brief = brief_with(financials=[Bullet(text="Revenue: $5 million.", source_ids=[1, 2])])
    facts = [Fact(section="financials", claim="Revenue $5 million", source_ids=[1, 2])]
    sources = [web_source(1, VIDEO), web_source(2, REPORT)]

    cleaned, removed = check_brief(brief, facts, sources)

    assert cleaned.financials[0].source_ids == [2]
    assert removed == []


def test_other_sections_may_still_cite_a_video():
    brief = brief_with(tldr=[Bullet(text="Acme sells software.", source_ids=[1])])
    facts = [Fact(section="tldr", claim="Acme sells software", source_ids=[1])]

    cleaned, _ = check_brief(brief, facts, [web_source(1, VIDEO)])

    assert cleaned.tldr[0].source_ids == [1]


def test_the_newest_revenue_never_comes_from_a_video():
    claim = "Notion reached about $865 million in ARR in July 2026."
    resting_on_video = Fact(section="financials", claim=claim, source_ids=[1], date="2026-07")
    both = Fact(section="financials", claim=claim, source_ids=[1, 2], date="2026-07")
    sources = [web_source(1, VIDEO), web_source(2, REPORT)]

    assert facts_with_strong_sources([resting_on_video], sources) == []
    assert facts_with_strong_sources([both], sources)[0].source_ids == [2]


# ----- A month or day the source doesn't state -----


def dated_line(text: str, content: str, url="https://press.example/a", published=None) -> str:
    source = Source(
        id=1,
        url=url,
        title="Page",
        groups=["news_deals"],
        content=content,
        published_date=published,
    )
    brief = brief_with(developments=[Bullet(text=text, source_ids=[1])])
    facts = [Fact(section="developments", claim=text, source_ids=[1])]
    return check_brief(brief, facts, [source])[0].developments[0].text


ACQUIRED = "Acme acquired Beta, a data tool."


def test_a_month_the_source_doesnt_state_is_cut_back_to_the_year():
    # Today's month, or one known from memory, on a page that only gives the year.
    line = dated_line(f"October 2026: {ACQUIRED}", f"In 2026, {ACQUIRED}")

    assert line == f"2026: {ACQUIRED}"


def test_a_day_the_source_doesnt_state_is_cut_back_to_the_month():
    line = dated_line(f"March 24, 2026: {ACQUIRED}", f"In March 2026, {ACQUIRED}")

    assert line == f"March 2026: {ACQUIRED}"


@pytest.mark.parametrize(
    "written, stated",
    [
        ("October 2026", "On October 8, 2026, Acme acquired Beta, a data tool."),
        ("October 2026", "Oct. 2026: Acme acquired Beta, a data tool."),
        ("September 2026", "PITTSBURGH, Sept. 16, 2026 -- Acme acquired Beta, a data tool."),
        ("September 2026", "In 2026 Acme acquired Beta, a data tool, on Wednesday (Sept. 30)."),
        ("May 5, 2026", "Acme acquired Beta, a data tool, on May 05, 2026."),
        ("March 5, 2026", "Acme acquired Beta, a data tool. 5 March 2026"),
        ("June 8, 2026", "Published 2026-06-08. Acme acquired Beta, a data tool."),
    ],
)
def test_a_date_the_source_states_in_any_format_stays(written, stated):
    assert dated_line(f"{written}: {ACQUIRED}", stated) == f"{written}: {ACQUIRED}"


def test_a_date_in_the_pages_address_counts():
    url = "https://techcrunch.com/2026/07/01/acme-beta"

    assert dated_line(f"July 1, 2026: {ACQUIRED}", f"In 2026 {ACQUIRED}", url).startswith("July 1")


def test_an_articles_own_date_counts():
    line = dated_line(
        f"July 1, 2026: {ACQUIRED}",
        f"In 2026 {ACQUIRED}",
        published="Fri, 03 Jul 2026 10:00:00 GMT",
    )

    assert line.startswith("July 1, 2026")


def test_a_month_elsewhere_in_an_article_from_that_year_counts():
    # Nubank's Monzo news: "(Sept. 30)", no year, in an article published on October 1.
    line = dated_line(
        f"September 2026: {ACQUIRED}",
        f"In 2026 {ACQUIRED}\n\n" + "Other news followed. " * 80 + "\n\nIt said so on (Sept. 30).",
        published="Thu, 01 Oct 2026 10:47:48 GMT",
    )

    assert line.startswith("September 2026")


def test_a_reused_sources_short_passage_keeps_its_date():
    source = Source(
        id=1,
        url="https://press.example/a",
        title="Page",
        groups=["news_deals"],
        content=f"In 2026, {ACQUIRED}",
        reused=True,
    )
    brief = brief_with(developments=[Bullet(text=f"March 2026: {ACQUIRED}", source_ids=[1])])
    facts = [Fact(section="developments", claim=ACQUIRED, source_ids=[1])]

    assert check_brief(brief, facts, [source])[0].developments[0].text.startswith("March 2026")
