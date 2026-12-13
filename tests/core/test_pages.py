import pytest

from firmfinds.core.chunks import focus
from firmfinds.core.models import GROUP_QUESTIONS, Bullet, Source, reading_questions
from firmfinds.core.pages import readable_text
from firmfinds.research.checks import check_brief
from tests.fakes import brief_with

MENU_THEN_ARTICLE = """* [Product](#)
  + [Infrastructure Monitoring](https://example.com/infra)
![logo](https://example.com/logo.png)
## Datadog Completes Acquisition of CoScreen
NEW YORK – Datadog has completed the acquisition of [CoScreen](https://co.example), a tool.
| Revenue | $886 | $690 |
"""


def test_menus_and_images_are_dropped_but_article_and_tables_kept():
    text = readable_text(MENU_THEN_ARTICLE, limit=6000)

    assert "Infrastructure Monitoring" not in text
    assert "logo" not in text
    assert text.startswith("## Datadog Completes Acquisition of CoScreen")
    assert "completed the acquisition of CoScreen, a tool." in text
    assert "| Revenue | $886 | $690 |" in text


def test_menu_only_page_becomes_empty():
    assert readable_text("* [Home](/)\n* [Pricing](/pricing)", limit=6000) == ""


def test_contact_details_on_short_lines_are_dropped_like_menus():
    """Prep sheets show no contact details, so the analysts aren't given any."""
    page = (
        "* [Pricing](/pricing)\n"
        "Adam Blitzer, COO [LinkedIn](https://www.linkedin.com/in/adamblitzer)\n"
        "Partnerships: [partners@acme.example](mailto:partners@acme.example?subject=Hi)\n"
        "Sales\n866 329-4466 ext. 1\n"
    )

    text = readable_text(page, limit=6000)

    for gone in ("Pricing", "linkedin.com", "partners@acme.example", "866 329-4466"):
        assert gone not in text


@pytest.mark.parametrize(
    "page",
    [
        "# Acme opens its new Chicago engineering office\nFebruary\u00a010,\u00a02026\n",
        "NEW YORK, February\u00a010, 2026 /PRNewswire/ -- Acme opened its Chicago office today.\n",
    ],
    ids=["on its own line", "in the text"],
)
def test_a_date_written_with_no_break_spaces_is_shown_whole(page):
    # Regression: the date was looked for with plain spaces, so a news line showed only
    # its month or year.
    source = Source(
        id=1,
        url="https://acme.example/news",
        title="Acme news",
        groups=["news_deals"],
        content=readable_text(page, limit=6000),
    )
    line = Bullet(text="February 10, 2026: Acme opened its Chicago office.", source_ids=[1])

    cleaned, _ = check_brief(brief_with(developments=[line]), [], [source])

    assert [b.text for b in cleaned.developments] == [line.text]


def test_links_with_parentheses_in_the_url_leave_no_stray_bracket():
    # Found in a stress test: Wikipedia-style URLs left "Mercury)" behind.
    url = "https://en.wikipedia.org/wiki/Mercury_(planet)"
    page = f"Read [Mercury]({url}) to learn much more about that small planet."

    assert readable_text(page, 6000) == "Read Mercury to learn much more about that small planet."


def test_repeated_paragraphs_are_kept_once_so_later_ones_fit():
    # Regression (Datadog's About page): every bio was printed twice, using half of the
    # reading limit and cutting off later leaders.
    bio = "Sara Varni has over 15 years of experience bringing enterprise software to market."
    later = "Adam Blitzer has over a decade of experience in the SaaS space."
    page = f"## Sara Varni\n{bio}\n{bio}\n## Adam Blitzer\n{later}"

    text = readable_text(page, limit=6000)

    assert text.count(bio) == 1
    assert later in text


def test_a_title_under_a_persons_name_is_kept_but_menus_under_headings_are_not():
    # Regression (Datadog's About page): titles are short lines under each name, and the
    # menu filter dropped them, so every leader's title was hidden.
    page = (
        "## Sara Varni\nChief Marketing Officer\n"
        "Sara Varni has over 15 years of experience bringing software products to market.\n"
        "## Adam Blitzer\nCHIEF OPERATING OFFICER\n"
        "## Get the latest news\nSign up for email alerts!\n"
    )

    text = readable_text(page, limit=6000)

    assert "## Sara Varni\nChief Marketing Officer" in text
    assert "## Adam Blitzer\nCHIEF OPERATING OFFICER" in text
    assert "Sign up for email alerts!" not in text


def test_two_people_with_the_same_title_both_keep_it():
    page = "## Ami Vora\nIndependent Board Member\n## Titilope Cole\nIndependent Board Member"

    assert readable_text(page, limit=6000).count("Independent Board Member") == 2


def test_a_press_release_date_on_its_own_line_is_kept():
    # Regression: 39 of 118 saved pages lost a short date line, e.g. Datadog's CoScreen
    # press release, so deals had no dates.
    article = "Datadog has completed the acquisition of CoScreen, a tool."
    page = f"* [Home](/)\nFebruary 10, 2022\n{article}"

    assert readable_text(page, limit=6000).startswith("February 10, 2022\n")


def test_a_long_page_shows_its_newest_revenue_figure_not_only_its_older_ones():
    # Notion's $865M sat deep in a page that mentions revenue many times, so it went unread.
    filler = "Notion grew steadily through the years with many teams adopting it.\n\n" * 120
    older = "".join(
        f"In {year} its revenue was reported at ${year - 2000}0 million, revenue up again.\n\n"
        + "Customers kept joining, and teams spread the product at work.\n\n" * 6
        for year in range(2014, 2026)
    )
    newest = "Sacra estimates that Notion reached about $865 million in ARR in July 2026."
    page = f"{filler}{older}{newest}\n\n{filler}"

    assert "$865 million" in focus(page, reading_questions("financials", this_year=2026))
    assert "$865 million" not in focus(page, GROUP_QUESTIONS["financials"])


def test_only_financials_look_for_the_current_year():
    assert reading_questions("people", this_year=2026) == GROUP_QUESTIONS["people"]
    assert "revenue ARR 2026" in reading_questions("financials", this_year=2026)
