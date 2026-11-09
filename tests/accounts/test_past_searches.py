"""What's kept of Find companies and Find jobs runs (2026-11-09)."""

from firmfinds.accounts.past_searches import (
    MAX_JOBS_KEPT,
    MAX_PER_TOOL,
    MAX_RESULTS_CHARS,
    MemorySearches,
    company_search,
    job_search,
)
from firmfinds.discovery.graph import clean_criteria
from firmfinds.jobs.finder import clean_job_criteria

ME, SOMEONE_ELSE = "user-me", "user-else"


def search(number: int = 1) -> dict:
    criteria = clean_criteria(f"Fintech {number}", "Chicago")
    found = company_search(criteria, {"companies": [{"name": "Acme"}]})
    assert found
    return found


def test_a_search_is_labeled_and_can_refill_the_form():
    criteria = clean_job_criteria("Data analyst", "", "gb", "0", "25000", "junior")
    found = job_search(criteria, {"jobs": [{"title": "Analyst"}]})

    assert found
    assert found["label"] == "Data analyst · GB · junior"
    assert found["form"]["salary"] == "0-25000"
    assert found["form"]["country"] == "gb"


def test_an_open_ended_salary_refills_the_same_band():
    criteria = clean_job_criteria("Data analyst", "", "us", "150000", "")
    found = job_search(criteria, {"jobs": [{"title": "Analyst"}]})

    assert found and found["form"]["salary"] == "150000-"


def test_searches_that_found_nothing_are_not_kept():
    assert company_search(clean_criteria("Fintech", "Chicago"), {"companies": []}) is None
    assert job_search(clean_job_criteria("Analyst"), {"jobs": []}) is None
    assert job_search(clean_job_criteria("", "Nope"), {"exists": False}) is None


def test_a_big_job_search_keeps_its_first_jobs_and_a_huge_one_is_not_kept():
    many = {"jobs": [{"title": f"Job {n}"} for n in range(MAX_JOBS_KEPT + 20)]}
    found = job_search(clean_job_criteria("Analyst"), many)
    huge = {"jobs": [{"title": "x" * (MAX_RESULTS_CHARS + 1)}]}

    assert found and len(found["results"]["jobs"]) == MAX_JOBS_KEPT
    assert job_search(clean_job_criteria("Analyst"), huge) is None


def test_the_same_search_in_other_capitals_keeps_one_at_the_top():
    store = MemorySearches()
    first = clean_criteria("Fintech", "Chicago")
    again = clean_criteria("FINTECH", "chicago")
    store.save(ME, search(2))
    store.save(ME, company_search(first, {"companies": [{"name": "Old"}]}))  # type: ignore[arg-type]
    store.save(ME, search(3))
    store.save(ME, company_search(again, {"companies": [{"name": "New"}]}))  # type: ignore[arg-type]

    listed = store.list(ME, "companies")

    assert [item["label"] for item in listed] == [
        "FINTECH · chicago",
        "Fintech 3 · Chicago",
        "Fintech 2 · Chicago",
    ]
    assert store.get(ME, listed[0]["id"])["results"]["companies"] == [{"name": "New"}]  # type: ignore[index]


def test_only_the_newest_are_kept_for_each_tool():
    store = MemorySearches()
    for number in range(MAX_PER_TOOL + 3):
        store.save(ME, search(number))
    store.save(ME, job_search(clean_job_criteria("Analyst"), {"jobs": [{"title": "A"}]}))  # type: ignore[arg-type]

    assert len(store.list(ME, "companies")) == MAX_PER_TOOL
    assert store.list(ME, "companies")[-1]["label"] == "Fintech 3 · Chicago"
    assert len(store.list(ME, "jobs")) == 1


def test_one_account_cannot_see_or_delete_anothers():
    store = MemorySearches()
    store.save(ME, search())
    mine = store.list(ME, "companies")[0]["id"]

    assert store.list(SOMEONE_ELSE, "companies") == []
    assert store.get(SOMEONE_ELSE, mine) is None
    assert store.delete(SOMEONE_ELSE, mine) is False
    store.delete_all(SOMEONE_ELSE)
    assert store.get(ME, mine) is not None


def test_deleting_all_of_one_tool_leaves_the_other():
    store = MemorySearches()
    store.save(ME, search())
    store.save(ME, job_search(clean_job_criteria("Analyst"), {"jobs": [{"title": "A"}]}))  # type: ignore[arg-type]

    store.delete_all(ME, "companies")

    assert store.list(ME, "companies") == []
    assert len(store.list(ME, "jobs")) == 1
