"""The terminal commands, with fake services (no API keys or credits)."""

import sys

import pytest

from company_brief import __main__ as cli
from company_brief.services import MissingKeyError
from tests.fakes import fake_services


def run(monkeypatch, tmp_path, *args, services=None):
    services = services or fake_services(tmp_path)[0]
    monkeypatch.setattr(cli, "real_services", lambda label, budget=None: services)
    monkeypatch.setattr(sys, "argv", ["company_brief", *args])
    return cli.main()


def test_research_prints_the_brief_its_cost_and_where_the_log_is(monkeypatch, tmp_path, capsys):
    code = run(monkeypatch, tmp_path, "research", "Acme", "acme.example")

    out = capsys.readouterr().out
    assert code == 0
    assert "# Acme" in out and "## Sources" in out
    assert "Tavily credits" in out and "Log:" in out
    assert "Internal review:" in out


def test_research_explains_bad_input_without_running(monkeypatch, tmp_path, capsys):
    code = run(monkeypatch, tmp_path, "research", "Acme", "not a website")

    assert code == 1
    assert "doesn't look like a website" in capsys.readouterr().err


def test_research_refuses_another_companys_website(monkeypatch, tmp_path, capsys):
    services, _ = fake_services(tmp_path, sites={"Acme": "name_not_on_page"})

    code = run(monkeypatch, tmp_path, "research", "Acme", "acme.example", services=services)

    assert code == 1
    assert "doesn't mention “Acme”" in capsys.readouterr().err


def test_missing_api_keys_are_explained(monkeypatch, tmp_path, capsys):
    def no_keys(label, budget=None):
        raise MissingKeyError("Add GOOGLE_API_KEY to .env")

    monkeypatch.setattr(cli, "real_services", no_keys)
    monkeypatch.setattr(sys, "argv", ["company_brief", "research", "Acme", "acme.example"])

    assert cli.main() == 1
    assert "GOOGLE_API_KEY" in capsys.readouterr().err


@pytest.mark.parametrize("size", ["lots", "200-100"])
def test_discover_rejects_a_bad_size(monkeypatch, tmp_path, capsys, size):
    code = run(
        monkeypatch,
        tmp_path,
        "discover",
        "--industry",
        "SaaS",
        "--location",
        "Chicago",
        "--size",
        size,
    )

    assert code == 1
    assert "isn't a size like 100-200" in capsys.readouterr().err
