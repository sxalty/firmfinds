"""The saved-brief SQL against a real Supabase database, only when TEST_DATABASE_URL and
TEST_USER_ID (an existing account's id) are set; skipped otherwise. It saves a brief under a
made-up company name and deletes only that one, never the account's other briefs."""

import os
import secrets

import pytest

from firmfinds.accounts.briefs import PostgresBriefs
from firmfinds.accounts.usage import PostgresStore

DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
USER_ID = os.environ.get("TEST_USER_ID")
pytestmark = pytest.mark.skipif(
    not (DATABASE_URL and USER_ID), reason="TEST_DATABASE_URL and TEST_USER_ID not set"
)


def test_saving_again_replaces_and_only_the_account_reads_it():
    store = PostgresStore(DATABASE_URL)
    briefs = PostgresBriefs(store)
    company = f"Test Co {secrets.token_hex(4)}"
    try:
        briefs.save(USER_ID, company, {"company": company, "markdown": "old"})
        briefs.save(USER_ID, company.upper(), {"company": company, "markdown": "new"})

        latest = briefs.latest(USER_ID, company)

        assert latest is not None and latest[0]["markdown"] == "new"
        assert briefs.latest("00000000-0000-0000-0000-000000000000", company) is None
    finally:
        store.run(
            "DELETE FROM saved_briefs WHERE user_id = %s AND lower(company) = lower(%s)",
            (USER_ID, company),
        )
