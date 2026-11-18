"""Accounts: signing in and out, creating one, and deleting it."""

from urllib.parse import urlencode

from playwright.sync_api import expect

from tests.e2e.fake_supabase import PASSWORD
from tests.e2e.firmfinds_page import ME, FirmFinds


def test_signing_in_raises_the_limit_and_lasts_through_a_reload(app: FirmFinds):
    app.open()
    expect(app.uses_line).to_contain_text("Guest: 3 of 3")

    app.sign_in()

    expect(app.uses_line).to_contain_text("6 of 6 uses left")
    app.page.reload()
    expect(app.button("Log out")).to_be_visible()
    expect(app.uses_line).to_contain_text("6 of 6 uses left")


def test_a_wrong_password_is_refused_with_a_message(app: FirmFinds):
    app.site.auth.add_account(ME)
    app.open()

    app.fill_sign_in(ME, "not-the-password")

    expect(app.page.get_by_role("dialog", name="Sign in").get_by_role("status")).to_have_text(
        "Invalid login credentials"
    )
    expect(app.button("Log out")).to_be_hidden()


def test_signing_out_returns_to_guest(app: FirmFinds):
    app.open()
    app.sign_in()

    app.button("Log out").click()

    expect(app.page.locator("#sign-in-button")).to_be_visible()
    expect(app.uses_line).to_contain_text("Guest: 3 of 3")


def open_create_account(app: FirmFinds):
    dialog = app.open_sign_in()
    dialog.get_by_role("button", name="Create an account").click()
    expect(app.page.get_by_role("dialog", name="Create an account")).to_be_visible()
    return app.page.get_by_role("dialog", name="Create an account")


def test_creating_an_account_signs_the_reader_in(app: FirmFinds):
    app.open()
    dialog = open_create_account(app)

    dialog.get_by_role("textbox", name="Email").fill("new.reader@example.com")
    dialog.get_by_role("textbox", name="Password", exact=True).fill(PASSWORD)
    dialog.get_by_role("textbox", name="Confirm password").fill(PASSWORD)
    dialog.get_by_role("button", name="Create account").click()

    expect(app.button("Log out")).to_be_visible()
    assert "new.reader@example.com" in app.site.auth.accounts


def test_a_new_account_is_told_to_confirm_its_email_when_required(app: FirmFinds):
    app.site.auth.confirm_by_email = True
    app.open()
    dialog = open_create_account(app)

    dialog.get_by_role("textbox", name="Email").fill("new.reader@example.com")
    dialog.get_by_role("textbox", name="Password", exact=True).fill(PASSWORD)
    dialog.get_by_role("textbox", name="Confirm password").fill(PASSWORD)
    dialog.get_by_role("button", name="Create account").click()

    expect(dialog.get_by_role("status")).to_contain_text("Check your email")
    expect(app.button("Log out")).to_be_hidden()


def test_passwords_that_differ_are_caught_before_signing_up(app: FirmFinds):
    app.open()
    dialog = open_create_account(app)

    dialog.get_by_role("textbox", name="Email").fill("new.reader@example.com")
    dialog.get_by_role("textbox", name="Password", exact=True).fill(PASSWORD)
    dialog.get_by_role("textbox", name="Confirm password").fill("something-else-1")
    dialog.get_by_role("button", name="Create account").click()

    expect(dialog.get_by_role("status")).to_have_text("The two passwords don't match.")
    assert app.site.auth.accounts == {}


def test_forgot_password_opens_its_own_screen_and_sends_the_email(app: FirmFinds):
    """Its own screen with only an email box and a button (2026-11-14)."""
    app.open()
    app.open_sign_in()
    dialog = app.page.locator("#sign-in-dialog")  # its name follows the screen's title

    dialog.get_by_role("button", name="Forgot password?").click()
    expect(dialog.get_by_role("heading", name="Reset your password")).to_be_visible()
    expect(app.page.locator("#sign-in-password")).to_be_hidden()
    expect(dialog.get_by_role("button", name="Continue with Google")).to_be_hidden()
    email = app.page.locator("#forgot-email")
    expect(email).to_be_focused()

    dialog.get_by_role("button", name="Send link").click()
    expect(dialog.get_by_role("status")).to_contain_text("Enter your email in the box above")
    expect(email).to_have_attribute("aria-invalid", "true")
    assert app.site.auth.reset_emails == []

    email.fill(ME)
    dialog.get_by_role("button", name="Send link").click()

    expect(dialog.get_by_role("status")).to_contain_text("Check your email for a link")
    assert app.site.auth.reset_emails == [ME]


def test_forgot_password_starts_with_the_email_typed_on_sign_in(app: FirmFinds):
    app.open()
    app.open_sign_in()
    dialog = app.page.locator("#sign-in-dialog")  # its name follows the screen's title
    app.page.locator("#sign-in-email").fill(f"  {ME} ")

    dialog.get_by_role("button", name="Forgot password?").click()
    expect(app.page.locator("#forgot-email")).to_have_value(ME)

    dialog.get_by_role("button", name="Back to sign in").click()
    expect(dialog.get_by_role("heading", name="Sign in")).to_be_visible()
    expect(app.page.locator("#sign-in-password")).to_be_visible()


def test_deleting_an_account_needs_the_phrase_and_removes_its_data(app: FirmFinds):
    app.open()
    app.sign_in()
    app.build_sheet()

    settings = app.open_settings()
    settings.get_by_role("button", name="Delete my account…").click()
    confirm = app.page.get_by_role("dialog", name="Delete your account?")
    confirm.get_by_label("Type").fill("wrong words")
    confirm.get_by_role("button", name="Delete my account").click()
    expect(confirm.get_by_role("alert")).to_have_text('Please type "delete my account" to confirm.')
    assert len(app.site.packs.rows) == 1
    assert len(app.site.briefs.rows) == 1  # the company research kept behind the sheet

    confirm.get_by_label("Type").fill("delete my account")
    confirm.get_by_role("button", name="Delete my account").click()

    expect(settings.get_by_role("status")).to_have_text(
        "Your account and everything kept about it were deleted."
    )
    expect(app.page.locator("#sign-in-button")).to_be_visible()
    assert app.site.packs.rows == []
    assert app.site.briefs.rows == []


# ----- A sign-in that arrives by link (security cycle 2, 2026-11-11) -----
# Email links come back with a sign-in in the page's address, and the page used to accept
# any it found. So a link made from someone else's account signed the visitor in to it
# silently, and whatever they prepared next was saved where its sender could read it.


def link_signing_in_as(app: FirmFinds, email: str, kind: str = "signup") -> str:
    app.site.auth.add_account(email)
    session = app.site.auth._session(email)
    sent = {
        "access_token": session["access_token"],
        "refresh_token": session["refresh_token"],
        "expires_in": 3600,
        "token_type": "bearer",
        "type": kind,
    }
    return f"/#{urlencode(sent)}"


def test_a_sign_in_link_asks_first_and_cancel_leaves_the_visitor_a_guest(app: FirmFinds):
    app.open(link_signing_in_as(app, "someone-else@example.com"))

    question = app.page.get_by_role("heading", name="Continue as someone-else@example.com?")
    expect(question).to_be_visible()
    expect(app.uses_line).to_contain_text("Guest: 3 of 3")
    assert "access_token" not in app.page.url
    app.button("Cancel").click()
    app.page.reload()

    expect(app.uses_line).to_contain_text("Guest: 3 of 3")
    expect(app.button("Log out")).to_be_hidden()


def test_continuing_from_a_sign_in_link_signs_in(app: FirmFinds):
    app.open(link_signing_in_as(app, ME))

    app.button("Continue").click()

    expect(app.button("Log out")).to_be_visible()
    expect(app.uses_line).to_contain_text("6 of 6 uses left")


def test_a_password_reset_link_opens_its_own_screen_naming_the_account(app: FirmFinds):
    app.open(link_signing_in_as(app, ME, kind="recovery"))

    form = app.page.locator("#new-password-form")
    expect(form).to_be_visible()
    expect(form).to_contain_text(f"Choose a new password for {ME}.")
    expect(app.uses_line).to_contain_text("Guest: 3 of 3")  # nothing signed in yet

    app.page.fill("#new-password", "a-new-password")
    app.page.fill("#new-password-confirm", "a-new-password")
    app.button("Save new password").click()

    # The screen closes by itself, and a note says so (2026-11-14).
    expect(form).to_be_hidden()
    expect(app.page.locator("#sign-in-dialog")).not_to_be_visible()
    expect(app.page.locator("#toast")).to_have_text("Your new password is saved. You're signed in.")
    expect(app.uses_line).to_contain_text("6 of 6 uses left")


def test_a_new_password_typed_differently_twice_must_be_typed_again(app: FirmFinds):
    """Typed twice and compared, so a typo can't lock anyone out (2026-11-14)."""
    app.open(link_signing_in_as(app, ME, kind="recovery"))
    app.page.fill("#new-password", "a-new-password")
    app.page.fill("#new-password-confirm", "a-new-pasword")

    app.button("Save new password").click()

    expect(app.page.locator("#sign-in-message")).to_have_text(
        "The two passwords don't match. Please type the new password again."
    )
    expect(app.page.locator("#new-password-confirm")).to_have_value("")
    expect(app.page.locator("#new-password-confirm")).to_be_focused()
    expect(app.page.locator("#new-password-form")).to_be_visible()
    expect(app.uses_line).to_contain_text("Guest: 3 of 3")  # nothing saved or signed in

    app.page.fill("#new-password-confirm", "a-new-password")
    app.button("Save new password").click()
    expect(app.page.locator("#toast")).to_have_text("Your new password is saved. You're signed in.")


def test_closing_the_reset_screen_signs_nobody_in(app: FirmFinds):
    app.open(link_signing_in_as(app, "someone-else@example.com", kind="recovery"))
    expect(app.page.locator("#new-password-form")).to_be_visible()

    app.page.keyboard.press("Escape")
    app.page.reload()

    expect(app.uses_line).to_contain_text("Guest: 3 of 3")


def test_an_expired_or_used_email_link_says_so(app: FirmFinds):
    """The page used to open as if nothing had happened (2026-11-11)."""
    app.open(
        "/#error=access_denied&error_code=otp_expired"
        "&error_description=Email+link+is+invalid+or+has+expired"
    )

    expect(app.page.locator("#sign-in-message")).to_contain_text("expired or was already used")
    expect(app.page.locator("#sign-in-form")).to_be_visible()
    assert "error" not in app.page.url
