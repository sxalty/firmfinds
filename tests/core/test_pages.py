from firmfinds.core.chunks import focus
from firmfinds.core.models import GROUP_QUESTIONS, reading_questions
from firmfinds.core.pages import MAX_PAGE_CHARS, MAX_SOURCE_CHARS, readable_text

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


def test_contact_links_are_kept_even_on_short_lines():
    page = (
        "* [Pricing](/pricing)\n"
        "Adam Blitzer, COO [LinkedIn](https://www.linkedin.com/in/adamblitzer)\n"
        "Partnerships: [partners@acme.example](mailto:partners@acme.example?subject=Hi)\n"
    )

    text = readable_text(page, limit=6000)

    assert "Pricing" not in text
    assert "LinkedIn (https://www.linkedin.com/in/adamblitzer)" in text
    assert "partners@acme.example (partners@acme.example)" in text


def test_company_lists_keep_links_to_other_websites_but_not_menus():
    page = "* [Jobs](https://builtin.com/jobs)\n[Calabrio](https://www.calabrio.com)\n"

    text = readable_text(page, limit=6000, page_url="https://builtin.com/minneapolis/saas")

    assert "Jobs" not in text
    assert "Calabrio ↗ (https://www.calabrio.com)" in text
    assert "calabrio.com" not in readable_text(page, limit=6000)  # off unless asked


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


def test_a_contact_page_keeps_its_phone_numbers_and_their_labels():
    # Regression (Datadog's contact page): "Sales" and "866 329-4466 ext. 1" are short
    # lines, and the menu filter dropped both, so the brief found no phone number.
    page = "* [Pricing](/pricing)\nInquiries\ninfo@datadoghq.com\nSales\n866 329-4466 ext. 1"

    assert readable_text(page, limit=6000) == (
        "Inquiries\ninfo@datadoghq.com\nSales\n866 329-4466 ext. 1"
    )


def test_an_email_at_the_end_of_a_long_page_reaches_the_people_analyst():
    # Regression (Datadog's partner guide): partners@ was past the old 6,000-character
    # cut. The whole page is kept now, and the People analyst's reading of it includes
    # the chunk with the email.
    filler = "This guide explains how solution providers grow with the program. " * 200
    page = f"{filler}\nQuestions? Reach out to us at partners@acme.example any time."

    text = readable_text(page, MAX_PAGE_CHARS)
    read = focus(text, GROUP_QUESTIONS["people"])

    assert len(text) > MAX_SOURCE_CHARS
    assert "partners@acme.example" in read
    assert len(read) < len(text)


def test_short_hotline_lines_are_kept():
    # The owner, checking fawry.com: "Call Center: 16421" is too short to be a sentence and has
    # too few digits to be a phone number, so the cleaner dropped it before the scanner.
    page = "* [Home](/)\nCall Center: 16421\nHotline 19021\nOpen 2024\n"

    text = readable_text(page, limit=6000)

    assert "Call Center: 16421" in text
    assert "Hotline 19021" in text
    assert "Open 2024" not in text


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
