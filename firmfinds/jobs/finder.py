"""The pay periods a job posting's pay can be stated per (jobs/sources.py, prep/posting.py).
Until 2026-11-19 this also held the jobs a company's careers page lists, for a prep
sheet's open roles, and before 2026-11-17 the old site's Find jobs results
(archive/old-tools branch).
"""

from typing import Literal

PayPeriod = Literal["year", "month", "week", "day", "hour"]
