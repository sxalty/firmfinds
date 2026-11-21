"""The prep-pack SQL against a real Postgres, only when TEST_DATABASE_URL and TEST_USER_ID
(an existing account's id) are set; skipped otherwise. It saves packs under made-up job
links and deletes them one by one, never the account's other packs."""

import os
import secrets

import pytest

from firmfinds.accounts.prep_packs import PostgresPacks
from firmfinds.accounts.usage import PostgresStore

DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
USER_ID = os.environ.get("TEST_USER_ID")
NOBODY = "00000000-0000-0000-0000-000000000000"
pytestmark = pytest.mark.skipif(
    not (DATABASE_URL and USER_ID), reason="TEST_DATABASE_URL and TEST_USER_ID not set"
)


def test_saving_again_replaces_the_pack_and_the_newest_comes_first():
    packs = PostgresPacks(PostgresStore(DATABASE_URL))
    first_key, second_key = (f"https://jobs.example/{secrets.token_hex(4)}" for _ in range(2))
    made: list[int] = []
    try:
        first = packs.save(USER_ID, first_key, {"company": "Test Co", "role": "First", "n": 1})
        second = packs.save(USER_ID, second_key, {"company": "Test Co", "role": "Second"})
        made += [first, second]
        mine = [p for p in packs.recent(USER_ID) if p.id in made]
        assert [p.role for p in mine] == ["Second", "First"]  # newest first

        again = packs.save(USER_ID, first_key, {"company": "Test Co", "role": "First", "n": 2})
        mine = [p for p in packs.recent(USER_ID) if p.id in made]

        assert again == first and packs.get(USER_ID, first)["n"] == 2
        assert packs.texts(NOBODY) == []
        assert [p.role for p in mine] == ["First", "Second"]  # saved again: newest
        assert packs.get(NOBODY, first) is None
        assert packs.delete(NOBODY, first) is False
        assert packs.delete(USER_ID, first) is True and packs.get(USER_ID, first) is None
    finally:
        for pack_id in made:
            packs.delete(USER_ID, pack_id)
