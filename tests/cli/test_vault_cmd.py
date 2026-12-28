"""Tests for the ``ultron vault`` CLI commands."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from ultron.cli.vault_cmd import vault


class TestVaultCmd:
    def test_vault_group_help(self) -> None:
        result = CliRunner().invoke(vault, ["--help"])
        assert result.exit_code == 0
        assert "set" in result.output
        assert "get" in result.output
        assert "list" in result.output
        assert "remove" in result.output

    def test_vault_set_help(self) -> None:
        result = CliRunner().invoke(vault, ["set", "--help"])
        assert result.exit_code == 0

    def test_vault_get_help(self) -> None:
        result = CliRunner().invoke(vault, ["get", "--help"])
        assert result.exit_code == 0

    def test_vault_list_empty(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
        result = CliRunner().invoke(vault, ["list"])
        assert result.exit_code == 0
        assert "empty" in result.output.lower()

    def test_vault_roundtrip(self, tmp_path: Path, monkeypatch) -> None:
        pytest.importorskip("cryptography")
        monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
        runner = CliRunner()

        result = runner.invoke(
            vault,
            ["set", "MY_API_KEY", "secret123", "--username", "you@example.com"],
        )
        assert result.exit_code == 0

        result = runner.invoke(vault, ["get", "MY_API_KEY"])
        assert result.exit_code == 0
        assert "secret123" in result.output

        result = runner.invoke(vault, ["list"])
        assert result.exit_code == 0
        assert "MY_API_KEY" in result.output
        assert "you@example.com" in result.output
        assert "secret123" not in result.output

    def test_vault_remove_not_found(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
        result = CliRunner().invoke(vault, ["remove", "nonexistent"])
        assert result.exit_code == 0
        assert "not found" in result.output.lower()
