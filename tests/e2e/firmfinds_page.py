"""The steps a person takes on FirmFinds, written once so tests read like the journey.

Locators follow what a person sees (roles, labels, button names) rather than page structure.
"""

import re
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from playwright.sync_api import Locator, Page, expect

from tests.e2e.fake_supabase import PASSWORD
from tests.fakes import posting_text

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

    @property
    def uses_line(self) -> Locator:
        return self.page.locator("#uses")

    @property
    def home_bar(self) -> Locator:
        """The box for the job, in the home page's raised box."""
        return self.page.locator(".home-hero").get_by_label("The job")

    # ----- The prep sheet -----

    @property
    def panel(self) -> Locator:
        """Prep for a job on the home page: its box in the landing, and the run's progress
        and the sheet below the landing."""
        return self.page.locator(".home-page")

    @property
    def error(self) -> Locator:
        """The problem shown, in the form or in place of the sheet."""
        return self.panel.get_by_role("alert").locator("visible=true")

    @property
    def pack(self) -> Locator:
        return self.page.locator("#prep-result .brief")

    @property
    def prep_packs(self) -> Locator:
        return self.page.get_by_role("complementary", name="Your prep sheets")

    def expect_pack(self) -> None:
        expect(self.page.get_by_role("heading", name="Your prep sheet is ready")).to_be_visible()
        expect(self.pack).to_be_visible()

    def wait_until_still(self) -> None:
        """Until the page stops scrolling, as a person would wait. A finished run scrolls
        smoothly to its sheet, and any scroll hides a preview and moves what a test points at."""
        self.page.wait_for_function(
            """() => new Promise((done) => {
              const timer = setTimeout(() => done(true), 300);
              const scrolled = () => { clearTimeout(timer); done(false); };
              addEventListener("scroll", scrolled, { once: true });
            })"""
        )

    def prep(self, posting: str, website: str = "") -> None:
        """Pastes a job's link or whole posting into Prep for a job's one box, on the home
        page, and presses its button. With `website`, types it into the box the page shows
        when it can't find the company's site, and presses again."""
        form = self.page.locator("#prep-form")
        if not form.is_visible():
            self.open("/")
        form.get_by_label("The job").fill(posting)
        self.button("Build prep sheet").click()
        if website:
            box = form.get_by_label("Employer's website")
            expect(box).to_be_visible()
            box.fill(website)
            self.button("Build prep sheet").click()

    def build_sheet(self, company: str = "Acme", role: str = "Data Analyst Intern") -> None:
        """A whole posting at `company` pasted in, its sheet built and shown. The website
        lookup finds `company.example` by itself."""
        site = f"https://{company.lower()}.example"
        self.site.llm.website_options.setdefault(company, [(company, site)])
        # A sheet already shown stays until the new run starts. Regression:
        # with a slow posting read the last sheet passed for this one, and a test that went
        # on lost the new sheet; so only a sheet that wasn't there before counts.
        self.pack.evaluate_all("sheets => sheets.forEach((sheet) => (sheet.dataset.old = ''))")
        self.prep(posting_text(company, role))
        self.expect_pack()
        expect(self.page.locator("#prep-result .brief:not([data-old])")).to_be_visible()

    # ----- Signing in -----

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
