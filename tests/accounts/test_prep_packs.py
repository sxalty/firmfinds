"""Prep sheets ("prep packs" in the code) saved to an account: one per job, newest first,
the newest MAX_SAVED kept. The star that pinned one was removed on 2026-11-17."""

from datetime import UTC, datetime, timedelta

import pytest

from firmfinds.accounts.prep_packs import (
    MAX_PACK_BYTES,
    MAX_SAVED,
    MemoryPacks,
    job_key,
    packs_for,
)

ANA, BEN = "ana", "ben"


def pack(role: str = "Intern", company: str = "Acme") -> dict:
    return {
        "company": company,
        "role": role,
        "markdown": f"# {role} at {company}",
        "html": "<p>x</p>",
    }


def saved(packs: MemoryPacks, user: str = ANA) -> list[str]:
    return [p.role for p in packs.recent(user)]


def test_a_saved_pack_is_listed_and_opens():
    packs = MemoryPacks()
    pack_id = packs.save(ANA, "https://jobs.example/1", pack())
    (listed,) = packs.recent(ANA)
    assert (listed.id, listed.company, listed.role) == (pack_id, "Acme", "Intern")
    assert "starred" not in listed.as_json()
    assert packs.get(ANA, pack_id)["markdown"] == "# Intern at Acme"
    assert listed.as_json()["saved_at"].startswith("20")


def test_every_packs_text_comes_at_once_newest_first_and_only_the_accounts():
    packs = MemoryPacks()
    now = datetime(2026, 11, 20, tzinfo=UTC)
    packs.save(ANA, "https://jobs.example/1", pack("First"), now)
    packs.save(ANA, "https://jobs.example/2", pack("Second"), now + timedelta(minutes=1))
    packs.save(ANA, "https://jobs.example/3", {"company": "Acme", "role": "Textless"}, now)
    packs.save(BEN, "https://jobs.example/1", pack("Ben's"), now)

    assert packs.texts(ANA) == ["# Second at Acme", "# First at Acme"]
    assert packs.texts("nobody") == []


def test_the_same_job_again_replaces_its_pack():
    packs = MemoryPacks()
    first = packs.save(ANA, "https://jobs.example/1", pack())
    second = packs.save(ANA, "https://jobs.example/1", pack() | {"markdown": "newer"})
    assert second == first and saved(packs) == ["Intern"]
    assert packs.get(ANA, first)["markdown"] == "newer"


def test_two_jobs_at_one_company_are_two_packs():
    packs = MemoryPacks()
    packs.save(ANA, "https://jobs.example/1", pack("Intern"))
    packs.save(ANA, "https://jobs.example/2", pack("Analyst"))
    assert sorted(saved(packs)) == ["Analyst", "Intern"]


def test_newest_first():
    packs = MemoryPacks()
    now = datetime(2026, 11, 16, tzinfo=UTC)
    for n in range(4):
        packs.save(ANA, f"https://jobs.example/{n}", pack(f"Role {n}"), now + timedelta(minutes=n))
    assert saved(packs) == ["Role 3", "Role 2", "Role 1", "Role 0"]


def test_only_the_newest_are_kept():
    packs = MemoryPacks()
    now = datetime(2026, 11, 16, tzinfo=UTC)
    for n in range(MAX_SAVED + 5):
        packs.save(ANA, f"https://jobs.example/{n}", pack(f"Role {n}"), now + timedelta(minutes=n))
    roles = saved(packs)
    assert len(roles) == MAX_SAVED
    assert roles[0] == f"Role {MAX_SAVED + 4}" and "Role 4" not in roles and "Role 5" in roles


def test_one_account_never_sees_or_deletes_anothers_pack():
    packs = MemoryPacks()
    pack_id = packs.save(ANA, "https://jobs.example/1", pack())
    assert packs.recent(BEN) == []
    assert packs.get(BEN, pack_id) is None
    assert packs.delete(BEN, pack_id) is False
    assert saved(packs) == ["Intern"]


def test_deleting_one_and_all():
    packs = MemoryPacks()
    first = packs.save(ANA, "https://jobs.example/1", pack("One"))
    packs.save(ANA, "https://jobs.example/2", pack("Two"))
    packs.save(BEN, "https://jobs.example/1", pack("Ben's"))
    assert packs.delete(ANA, first) is True and packs.delete(ANA, first) is False
    assert packs.delete_all(ANA) == 1
    assert packs.recent(ANA) == [] and len(packs.recent(BEN)) == 1


def test_a_pack_too_large_to_be_a_pack_is_not_saved():
    packs = MemoryPacks()
    assert (
        packs.save(ANA, "https://jobs.example/1", pack() | {"html": "x" * MAX_PACK_BYTES}) is None
    )
    assert packs.recent(ANA) == []


@pytest.mark.parametrize(
    ("link", "company", "role", "expected"),
    [
        (
            "https://jobs.example/1?utm_source=x&gh_jid=7#apply",
            "Acme",
            "Intern",
            "https://jobs.example/1?gh_jid=7",
        ),
        ("https://Jobs.Example/1/", "Acme", "Intern", "https://jobs.example/1"),
        ("", "  Acme  Robotics ", "Data  Intern", "acme robotics|data intern"),
    ],
)
def test_a_jobs_key_is_its_link_without_tracking_or_its_company_and_role(
    link, company, role, expected
):
    assert job_key(link, company, role) == expected


def test_without_a_database_packs_are_kept_in_memory():
    assert isinstance(packs_for(object()), MemoryPacks)
