"""Scheduled CLI commands must return a failure without leaking error bodies."""

from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner

from caluna.cli import main


@pytest.mark.parametrize("command", ["sync", "sync-all"])
def test_cli_partial_failure_returns_nonzero_and_closes_database(tmp_path, mocker, command):
    config_path = tmp_path / "synthetic.toml"
    config_path.write_text("")
    mocker.patch("caluna.cli.setup_logging")
    mocker.patch("caluna.cli.load_config", return_value=MagicMock())
    db = mocker.patch("caluna.cli.SyncDatabase").return_value
    mocker.patch("caluna.cli.ICloudAuth")
    mocker.patch("caluna.cli.GoogleAuth")
    source = mocker.patch("caluna.cli.ICloudCalDAVClient").return_value
    source.list_calendars.return_value = []
    mocker.patch("caluna.cli.GoogleCalendarClient")
    engine = mocker.patch("caluna.cli.SyncEngine").return_value
    engine.sync_all.side_effect = RuntimeError("Synthetic Private Event Body")
    result = CliRunner().invoke(main, [command, "--config", str(config_path)])
    assert result.exit_code == 1
    assert "RuntimeError" in result.output
    assert "Synthetic Private Event Body" not in result.output
    db.close.assert_called_once()
