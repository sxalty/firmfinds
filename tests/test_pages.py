from company_brief.pages import readable_text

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
