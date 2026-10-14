from company_brief.models import Bullet, PersonContact
from company_brief.render import render_person

CEO = Bullet(text="Jane Doe, CEO", source_ids=[1])


def test_person_with_nothing_found_says_so_once():
    assert render_person(CEO, []) == (
        "- Jane Doe, CEO [1] · Profile link and email: not found in sources"
    )


def test_person_with_one_detail_labels_the_other_as_not_found():
    contact = PersonContact(
        name="Jane Doe", profile_url="https://www.linkedin.com/in/jd", source_ids=[9]
    )

    assert render_person(CEO, [contact]) == (
        "- Jane Doe, CEO [1] · Profile link: https://www.linkedin.com/in/jd [9] · "
        "Email: not found in sources"
    )


def test_contact_is_only_matched_to_its_own_person():
    # A nameless contact must not attach to every line (regression).
    other = PersonContact(name="Sam Roe", email="sam@acme.example", source_ids=[5])
    nameless = PersonContact(name="", email="x@acme.example", source_ids=[5])

    assert render_person(CEO, [other, nameless]) == (
        "- Jane Doe, CEO [1] · Profile link and email: not found in sources"
    )
