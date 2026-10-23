"""Property-based tests (Hypothesis) for company sizes, distances, and homepages."""

import math

from hypothesis import given
from hypothesis import strategies as st

from firmfinds.discovery.graph import (
    EARTH_RADIUS_MILES,
    SIZE_BRACKETS,
    InvalidInput,
    clean_criteria,
    employee_range,
    miles_between,
    size_bracket,
)
from firmfinds.discovery.websites import homepage


@given(st.text(max_size=40))
def test_a_size_is_a_sensible_range_or_nothing(text):
    found = employee_range(text)

    if found is not None:
        low, high = found
        assert 1 <= low <= high


@given(st.text(max_size=40))
def test_the_size_box_accepts_a_size_or_explains_in_plain_words(size):
    try:
        criteria = clean_criteria("B2B SaaS", "Chicago", size)
    except InvalidInput:
        return
    if criteria.min_employees is not None:
        assert criteria.max_employees is not None
        assert 1 <= criteria.min_employees <= criteria.max_employees


@given(st.integers(1, 20000), st.integers(0, 20000))
def test_the_search_bracket_is_always_a_standard_one(low, extra):
    criteria = clean_criteria("B2B SaaS", "Chicago", f"{low}-{low + extra}")

    low_high = tuple(int(n) for n in size_bracket(criteria).split("-"))

    assert low_high in SIZE_BRACKETS


latitudes = st.floats(-90, 90, allow_nan=False)
longitudes = st.floats(-180, 180, allow_nan=False)


@given(latitudes, longitudes, latitudes, longitudes)
def test_distances_are_symmetric_and_within_half_the_earth(lat1, lon1, lat2, lon2):
    there = miles_between(lat1, lon1, lat2, lon2)

    assert math.isclose(there, miles_between(lat2, lon2, lat1, lon1), abs_tol=1e-6)
    assert 0 <= there <= math.pi * EARTH_RADIUS_MILES + 1e-6
    assert miles_between(lat1, lon1, lat1, lon1) < 1e-6


@given(st.text(max_size=60))
def test_a_homepage_is_a_public_https_address_or_nothing(url):
    page = homepage(url)

    if page is not None:
        assert page.startswith("https://")
        assert homepage(page) == page
