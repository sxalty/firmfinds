"""The per-minute limit on account pages: it stops one account, and only that account."""

import pytest

from firmfinds.web.server import TOO_MANY_REQUESTS
from tests.web.test_app import PseudoAccounts, make_client

PER_MINUTE = 30
FIRST = {"Authorization": "Bearer account-1"}
SECOND = {"Authorization": "Bearer account-2"}


@pytest.mark.parametrize("path", ["/api/prep-packs", "/api/account/settings", "/api/limits"])
def test_too_many_requests_stop_that_account_and_no_other(tmp_path, path):
    _, client = make_client(tmp_path, sign_in=PseudoAccounts())

    for _ in range(PER_MINUTE):
        assert client.get(path, headers=FIRST).status_code == 200

    refused = client.get(path, headers=FIRST)

    assert refused.status_code == 429
    assert refused.json()["error"] == TOO_MANY_REQUESTS
    assert client.get(path, headers=SECOND).status_code == 200
