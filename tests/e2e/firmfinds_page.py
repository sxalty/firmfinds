"""The steps a person takes on FirmFinds, written once so tests read like the journey.

Locators follow what a person sees (roles, labels, button names) rather than page structure.
"""

import re
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from playwright.sync_api import Locator, Page, expect

from tests.e2e.fake_supabase import PASSWORD

if TYPE_CHECKING:
    from tests.e2e.conftest import Site

ME = "me@example.com"


def eventually(condition: Callable[[], bool], seconds: float = 10) -> None:
    """Waits for something the server keeps, which the page doesn't show."""
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "it never happened"
        time.sleep(0.05)


class FirmFinds:
    def __init__(self, page: Page, site: "Site"):
        self.page = page
        self.site = site

    # ----- Getting around -----

    def open(self, path: str = "/") -> "FirmFinds":
        self.page.goto(f"{self.site.url}{path}")
        return self.ready()

    def ready(self) -> "FirmFinds":
        expect(self.uses_line).not_to_be_empty()
        return self

    def tab(self, name: str) -> Locator:
        return self.page.get_by_role("tab", name=name)

    def open_tab(self, name: str) -> None:
        self.tab(name).click()
        expect(self.tab(name)).to_have_attribute("aria-selected", "true")

    def button(self, name: str, exact: bool = True) -> Locator:
        return self.page.get_by_role("button", name=name, exact=exact)

    def open_menu(self) -> Locator:
        self.button("Menu").click()
        menu = self.page.get_by_role("dialog", name="Menu")
        expect(menu).to_be_visible()
        return menu

    def open_settings(self) -> Locator:
        self.open_menu().get_by_role("link", name="Settings").click()
        expect(self.page).to_have_url(re.compile("/settings$"))
        settings = self.page.get_by_role("region", name="Settings")
        expect(settings).to_be_visible()
        return settings

    def open_saved_page(self) -> None:
        self.open_menu().get_by_role("link", name="Saved").click()
        expect(self.page).to_have_url(re.compile("/saved$"))

    @property
    def uses_line(self) -> Locator:
        return self.page.locator("#uses")

    # ----- Results on each tab -----

    def panel(self, name: str) -> Locator:
        """A tab's panel; Prep for a job isn't a tab (since 2026-11-17), only a section of
        the new home page."""
        if name == "Prep for a job":
            return self.page.locator("#panel-prep")
        return self.page.get_by_role("tabpanel", name=name)

    @property
    def brief(self) -> Locator:
        return self.page.locator("#panel-research .brief")  # the tab's name differs on phones

    @property
    def past_briefs(self) -> Locator:
        return self.page.get_by_role("complementary", name="Your past briefs")

    def error_in(self, tab: str) -> Locator:
        """The problem shown for a tab, in its form or in place of its result."""
        return self.panel(tab).get_by_role("alert").locator("visible=true")

    @property
    def pack(self) -> Locator:
        return self.page.locator("#panel-prep .brief")

    @property
    def prep_packs(self) -> Locator:
        return self.page.get_by_role("complementary", name="Your prep sheets")

    def expect_pack(self) -> None:
        expect(self.page.get_by_role("heading", name="Your prep sheet is ready")).to_be_visible()
        expect(self.pack).to_be_visible()

    def prep(self, posting: str, website: str = "") -> None:
        """Pastes a job's link or whole posting into Prep for a job's one box, on the new
        home page (/new), and presses its button. With `website`, types it into the box the
        page shows when it can't find the company's site, and presses again."""
        form = self.page.locator("#prep-form")
        if not form.is_visible():
            self.open("/new")
        form.get_by_label("The job").fill(posting)
        self.button("Build prep sheet").click()
        if website:
            box = form.get_by_label("Employer's website")
            expect(box).to_be_visible()
            box.fill(website)
            self.button("Build prep sheet").click()

    def expect_brief_for(self, company: str) -> None:
        expect(
            self.page.get_by_role("heading", name=f"Brief for {company} is ready")
        ).to_be_visible()
        expect(self.brief).to_be_visible()

    # ----- Doing things -----

    def submit_research(self, company: str, website: str = "acme.example") -> None:
        self.page.get_by_label("Company name").fill(company)
        self.page.get_by_label("Company website").fill(website)
        self.button("Research").click()

    def research(self, company: str = "Acme", website: str = "acme.example") -> None:
        self.submit_research(company, website)
        self.expect_brief_for(company)

    def find_companies(self) -> None:
        self.open_tab("Find companies")
        self.page.get_by_label("Industry").fill("B2B SaaS")
        self.page.get_by_label("Location").fill("Minneapolis")
        self.button("Find companies").click()
        expect(self.page.get_by_role("heading", name="Companies found")).to_be_visible()

    def find_jobs(self, field: str = "Data analyst") -> None:
        self.open_tab("Find jobs")
        self.page.get_by_label("Field or job title").fill(field)
        self.button("Find jobs").click()

    def open_sign_in(self) -> Locator:
        self.page.locator("#sign-in-button").click()
        dialog = self.page.get_by_role("dialog", name="Sign in")
        expect(dialog).to_be_visible()
        return dialog

    def fill_sign_in(self, email: str, password: str) -> None:
        dialog = self.open_sign_in()
        dialog.get_by_role("textbox", name="Email").fill(email)
        dialog.get_by_role("textbox", name="Password").fill(password)
        dialog.get_by_role("button", name="Sign in", exact=True).click()

    def sign_in(self, email: str = ME) -> None:
        self.site.auth.add_account(email)
        self.fill_sign_in(email, PASSWORD)
        expect(self.button("Log out")).to_be_visible()
        expect(self.uses_line).not_to_contain_text("Guest")
