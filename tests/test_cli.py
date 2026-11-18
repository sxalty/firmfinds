"""The terminal command: python -m firmfinds serve. The old site's research and discover
commands are on the archive/old-tools branch since 2026-11-17."""

import sys

import pytest

from firmfinds import __main__ as cli


def test_serve_starts_the_web_page_on_the_chosen_port(monkeypatch, capsys):
    started = {}
    monkeypatch.setattr("uvicorn.run", lambda app, **options: started.update(app=app, **options))
    monkeypatch.setattr(sys, "argv", ["firmfinds", "serve", "--port", "8123"])

    assert cli.main() == 0
    assert started["app"] == "firmfinds.web.app:app" and started["port"] == 8123
    assert "http://127.0.0.1:8123" in capsys.readouterr().out


@pytest.mark.parametrize("command", ["research", "discover"])
def test_the_old_tools_commands_are_gone(monkeypatch, command):
    monkeypatch.setattr(sys, "argv", ["firmfinds", command, "Acme", "acme.example"])

    with pytest.raises(SystemExit) as exited:
        cli.main()

    assert exited.value.code == 2  # argparse's "invalid choice"
