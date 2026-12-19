# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import sys

import pytest
from typer.testing import CliRunner

from ipa_forge.cli import main as cli_main
from ipa_forge.cli.main import app

runner = CliRunner()


def test_gui_reports_missing_optional_dependencies(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "uvicorn", None)
    result = runner.invoke(app, ["gui"])
    assert result.exit_code == 1
    assert "ipa-forge[gui]" in (result.output + getattr(result, "stderr", ""))


def test_gui_passes_host_and_port_to_uvicorn(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: dict[str, object] = {}

    class FakeUvicorn:
        def run(self, target: str, host: str, port: int) -> None:
            calls.update(target=target, host=host, port=port)

    monkeypatch.setattr(cli_main, "_gui_runtime", lambda: FakeUvicorn())
    result = runner.invoke(app, ["gui", "--host", "0.0.0.0", "--port", "9000"])
    assert result.exit_code == 0, result.output
    assert calls == {"target": "ipa_forge.gui.app:app", "host": "0.0.0.0", "port": 9000}
