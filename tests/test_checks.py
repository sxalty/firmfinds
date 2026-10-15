from company_brief.checks import check_brief, check_contacts
from company_brief.models import Brief, Bullet, CompanyChannel, Fact, PersonContact, Source

SOURCE = Source(id=1, url="https://acme.example", title="Acme", groups=["overview"])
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
    # media@ appears in the source, but far from "Roe", so it isn't Sam Roe's email.
    kept, _, _ = contacts_after_check(
        [PersonContact(name="Sam Roe", email="media@acme.example", source_ids=[5])]
    )

    assert kept == []


def test_profile_must_be_a_cited_page_naming_the_person():
    kept, _, removed = contacts_after_check(
        [
            PersonContact(
                name="Jane Doe", profile_url="https://linkedin.com/in/janedoe/", source_ids=[9]
            ),
            PersonContact(
                name="Sam Roe", profile_url="https://www.linkedin.com/in/samroe", source_ids=[9]
            ),
        ]
    )

    assert [c.name for c in kept] == ["Jane Doe"]
    assert removed == ["contacts: a profile link for Sam Roe not shown in its sources"]


def test_channels_must_be_on_the_company_domain_and_in_their_sources():
    _, kept, removed = contacts_after_check(
        channels=[
            CompanyChannel(
                channel="partnerships", label="Email", value="partners@acme.example", source_ids=[5]
            ),
            CompanyChannel(
                channel="sales", label="Sales", value="https://acme.example/contact", source_ids=[5]
            ),
            CompanyChannel(
                channel="integrations",
                label="Fake",
                value="https://evil.example/apps",
                source_ids=[5],
            ),
        ]
    )

    assert [c.channel for c in kept] == ["partnerships", "sales"]
    assert removed == ["channels: the integrations contact, not shown on the company's site"]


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

    cleaned, removed = check_brief(brief, [FACT], [SOURCE])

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
    assert removed == ["contacts: a contact detail with no person's name"]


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
