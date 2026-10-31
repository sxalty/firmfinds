"""The saved-jobs SQL against a real Supabase database, only when TEST_DATABASE_URL and
TEST_USER_ID (an existing account's id) are set; skipped otherwise. It saves a job under a
made-up address and removes it, never the account's other saved jobs."""

import os
import secrets

import pytest

from firmfinds.accounts.saved_items import JOBS, PostgresSaved
from firmfinds.accounts.usage import PostgresStore

DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
USER_ID = os.environ.get("TEST_USER_ID")
pytestmark = pytest.mark.skipif(
    not (DATABASE_URL and USER_ID), reason="TEST_DATABASE_URL and TEST_USER_ID not set"
)


def test_saving_again_keeps_one_and_removing_deletes_it():
    jobs = PostgresSaved(PostgresStore(DATABASE_URL), JOBS)
    url = f"https://jobs.example/{secrets.token_hex(4)}"
    job = {"title": "Old title", "company": "Test Co", "location": "", "url": url}
    try:
        jobs.save(USER_ID, job)
        saved = jobs.save(USER_ID, job | {"title": "New title"})
        mine = [j for j in jobs.list(USER_ID) if j["url"] == url]

        assert len(mine) == 1 and mine[0]["title"] == "New title"
        assert jobs.delete("00000000-0000-0000-0000-000000000000", saved["id"]) is False
        assert jobs.delete(USER_ID, saved["id"]) is True
    finally:
        for left in jobs.list(USER_ID):
            if left["url"] == url:
                jobs.delete(USER_ID, left["id"])
