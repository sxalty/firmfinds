"""Accounts: signing in and out, creating one, and deleting it."""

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


def test_forgot_password_sends_the_email(app: FirmFinds):
    app.open()
    dialog = app.open_sign_in()

    dialog.get_by_role("button", name="Forgot password?").click()
    expect(dialog.get_by_role("status")).to_have_text("Enter your email first.")

    dialog.get_by_role("textbox", name="Email").fill(ME)
    dialog.get_by_role("button", name="Forgot password?").click()

    expect(dialog.get_by_role("status")).to_contain_text("Check your email for a link")
    assert app.site.auth.reset_emails == [ME]


def test_deleting_an_account_needs_the_phrase_and_removes_its_data(app: FirmFinds):
    app.open()
    app.sign_in()
    app.research()

    settings = app.open_settings()
    settings.get_by_role("button", name="Delete my account…").click()
    confirm = app.page.get_by_role("dialog", name="Delete your account?")
    confirm.get_by_label("Type").fill("wrong words")
    confirm.get_by_role("button", name="Delete my account").click()
    expect(confirm.get_by_role("alert")).to_have_text('Please type "delete my account" to confirm.')
    assert len(app.site.briefs.rows) == 1

    confirm.get_by_label("Type").fill("delete my account")
    confirm.get_by_role("button", name="Delete my account").click()

    expect(settings.get_by_role("status")).to_have_text(
        "Your account and everything kept about it were deleted."
    )
    expect(app.page.locator("#sign-in-button")).to_be_visible()
    assert app.site.briefs.rows == []
