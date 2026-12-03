import pytest

from firmfinds.research.naming import name_as_written, same_letters

PAGE = "Datadog is a monitoring service. Customers use Datadog daily. Email hello@datadog.com"


@pytest.mark.parametrize(
    ("typed", "texts", "written"),
    [
        # Regression: a brief's title copied the typed name, capitals and all.
        ("datadog", [PAGE], "Datadog"),
        ("DATADOG", [PAGE], "Datadog"),
        ("openai", ["OpenAI builds models.", "About OpenAI. OPENAI"], "OpenAI"),
        ("Ebay", ["Shop on eBay. eBay Inc. is a marketplace."], "eBay"),
        ("morgan stanley", ["Morgan Stanley advises.", "At Morgan\nStanley, we"], "Morgan Stanley"),
        # A company that writes its own name in lowercase keeps it.
        ("Adidas", ["adidas makes shoes. Shop adidas now."], "adidas"),
    ],
)
def test_the_name_takes_the_capitals_the_companys_pages_use(typed, texts, written):
    assert name_as_written(typed, texts) == written


def test_addresses_dont_count_as_the_companys_spelling():
    texts = ["Visit figma.com or www.figma.com/figma, write to team@figma.io. FIGMA Figma Figma"]

    assert name_as_written("figma", texts) == "Figma"


def test_one_shouting_heading_doesnt_decide():
    assert name_as_written("Datadog", ["DATADOG"]) == "Datadog"


@pytest.mark.parametrize(
    ("typed", "written"),
    [("acme", "Acme"), ("acme robotics", "Acme Robotics"), ("eBay", "eBay"), ("IBM", "IBM")],
)
def test_without_pages_only_an_all_lowercase_name_gets_capitals(typed, written):
    assert name_as_written(typed, []) == written


def test_only_capitals_are_ever_changed():
    # "Meta Platforms" is written far more often, but it isn't the name that was typed.
    texts = ["Meta Platforms, Inc. Meta Platforms builds apps. Metadata"]

    assert same_letters(name_as_written("meta", texts), "meta")


def test_a_name_with_pattern_characters_is_read_as_plain_text():
    assert name_as_written("a.c+me (x)", ["A.C+ME (X) and A.C+ME (X) again"]) == "A.C+ME (X)"
