"""Tests for multiple cloud API keys per provider."""

from __future__ import annotations

import os

import pytest

from ultron.server import cloud_keys


def _clean_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith("OPENAI_API_KEY"):
            monkeypatch.delenv(name, raising=False)


def test_add_and_remove_multiple_keys(tmp_path, monkeypatch):
    monkeypatch.setattr(cloud_keys, "KEYS_FILE", tmp_path / "cloud-keys.env")
    _clean_env(monkeypatch)
    try:
        first = cloud_keys.add("OPENAI_API_KEY", "sk-first-1111")
        second = cloud_keys.add("OPENAI_API_KEY", "sk-second-2222")

        provider = next(p for p in second["providers"] if p["id"] == "OPENAI_API_KEY")
        assert provider["count"] == 2
        assert [k["last4"] for k in provider["keys"]] == ["1111", "2222"]
        assert "sk-first-1111" not in str(second)
        assert cloud_keys.candidates("OPENAI_API_KEY") == [
            "sk-first-1111",
            "sk-second-2222",
        ]
        assert first["providers"] is not None

        cloud_keys.remove("OPENAI_API_KEY", 0)
        assert cloud_keys.candidates("OPENAI_API_KEY") == ["sk-second-2222"]
        text = (tmp_path / "cloud-keys.env").read_text(encoding="utf-8")
        assert "sk-first-1111" not in text
        assert "OPENAI_API_KEY_2" not in text
        assert os.environ["OPENAI_API_KEY"] == "sk-second-2222"
    finally:
        for name in list(os.environ):
            if name.startswith("OPENAI_API_KEY"):
                os.environ.pop(name, None)


def test_deepseek_has_its_own_provider_and_keys(tmp_path, monkeypatch):
    monkeypatch.setattr(cloud_keys, "KEYS_FILE", tmp_path / "cloud-keys.env")
    for name in list(os.environ):
        if name.startswith("DEEPSEEK_API_KEY"):
            monkeypatch.delenv(name, raising=False)
    try:
        state = cloud_keys.add("DEEPSEEK_API_KEY", "sk-deep-3333")
        provider = next(
            p for p in state["providers"] if p["id"] == "DEEPSEEK_API_KEY"
        )
        assert provider["label"] == "DeepSeek"
        assert [k["last4"] for k in provider["keys"]] == ["3333"]
    finally:
        for name in list(os.environ):
            if name.startswith("DEEPSEEK_API_KEY"):
                os.environ.pop(name, None)


def test_rejects_unknown_provider(tmp_path, monkeypatch):
    monkeypatch.setattr(cloud_keys, "KEYS_FILE", tmp_path / "cloud-keys.env")
    with pytest.raises(ValueError):
        cloud_keys.add("NOT_A_PROVIDER", "value")


def test_rejects_multiline_key(tmp_path, monkeypatch):
    monkeypatch.setattr(cloud_keys, "KEYS_FILE", tmp_path / "cloud-keys.env")
    with pytest.raises(ValueError):
        cloud_keys.add("OPENAI_API_KEY", "sk-one\nOPENAI_API_KEY=sk-two")


def test_cloud_key_endpoints_add_list_remove(tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    from fastapi.testclient import TestClient

    from ultron.server.app import create_app

    monkeypatch.setattr(cloud_keys, "KEYS_FILE", tmp_path / "cloud-keys.env")
    _clean_env(monkeypatch)
    engine = MagicMock()
    engine.engine_id = "mock"
    engine.health.return_value = True
    engine.list_models.return_value = []
    client = TestClient(create_app(engine, "test-model"))
    try:
        resp = client.post(
            "/v1/cloud/keys",
            json={"provider": "OPENAI_API_KEY", "key": "sk-first-1111"},
        )
        assert resp.status_code == 200
        resp = client.post(
            "/v1/cloud/keys",
            json={"provider": "OPENAI_API_KEY", "key": "sk-second-2222"},
        )
        assert resp.status_code == 200
        provider = next(
            p for p in resp.json()["providers"] if p["id"] == "OPENAI_API_KEY"
        )
        assert [k["last4"] for k in provider["keys"]] == ["1111", "2222"]
        assert "sk-first-1111" not in resp.text

        listed = client.get("/v1/cloud/keys")
        assert listed.status_code == 200
        resp = client.delete("/v1/cloud/keys/OPENAI_API_KEY/0")
        assert resp.status_code == 200
        provider = next(
            p for p in resp.json()["providers"] if p["id"] == "OPENAI_API_KEY"
        )
        assert [k["last4"] for k in provider["keys"]] == ["2222"]
    finally:
        for name in list(os.environ):
            if name.startswith("OPENAI_API_KEY"):
                os.environ.pop(name, None)
