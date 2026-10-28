"""The saved-brief SQL against a real Supabase database, only when TEST_DATABASE_URL and
TEST_USER_ID (an existing account's id) are set; skipped otherwise. It saves briefs under
made-up company names and deletes them one by one, never the account's other briefs."""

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


def test_saving_again_replaces_and_deleting_removes():
    briefs = PostgresBriefs(PostgresStore(DATABASE_URL))
    company = f"Test Co {secrets.token_hex(4)}"
    try:
        briefs.save(USER_ID, company, {"company": company, "markdown": "old"})
        briefs.save(USER_ID, company.upper(), {"company": company, "markdown": "new"})

        mine = [b for b in briefs.recent(USER_ID) if b.company.lower() == company.lower()]

        assert len(mine) == 1
        assert briefs.get(USER_ID, mine[0].id)["markdown"] == "new"
        assert briefs.get("00000000-0000-0000-0000-000000000000", mine[0].id) is None
        assert briefs.delete(USER_ID, mine[0].id) is True
        assert briefs.get(USER_ID, mine[0].id) is None
    finally:
        for saved in briefs.recent(USER_ID):
            if saved.company.lower() == company.lower():
                briefs.delete(USER_ID, saved.id)
