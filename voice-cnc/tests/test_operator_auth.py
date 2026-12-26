"""OPERATOR_PIN kimlik doğrulama testleri."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import server.main as srv
from server.intent_engine import IntentEngine
from server.logger_json import CommandLogger
from server.pi_hub import PiHub


def _setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pin: str) -> TestClient:
    monkeypatch.setattr(srv, "intent_engine", IntentEngine())
    monkeypatch.setattr(srv, "pi_hub", PiHub())
    monkeypatch.setattr(srv, "command_logger", CommandLogger(tmp_path / "auth.jsonl"))
    monkeypatch.setattr(srv, "settings", replace(srv.settings, operator_pin=pin))
    return TestClient(srv.app)


def test_operator_pin_disabled_allows_local_access(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    client = _setup(tmp_path, monkeypatch, pin="")
    assert client.get("/api/auth/info").json() == {"pin_required": False}
    assert client.get("/api/status").status_code == 200
    assert client.get("/api/logs").status_code == 200


def test_operator_pin_protects_all_api_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    client = _setup(tmp_path, monkeypatch, pin="gizli-1234")

    # Genel uçlar açık kalır
    assert client.get("/api/auth/info").json() == {"pin_required": True}
    assert client.get("/").status_code == 200
    assert client.get("/api/health").status_code == 200

    # Şifresiz ve yanlış şifreli erişim 401 dönmeli
    for headers in ({}, {"X-Operator-Pin": "yanlis"}):
        assert client.get("/api/status", headers=headers).status_code == 401
        assert client.post("/api/command", json={"text": "durdur"}, headers=headers).status_code == 401
        assert client.post("/api/emergency-stop", headers=headers).status_code == 401
        assert client.get("/api/logs", headers=headers).status_code == 401
        assert client.get("/api/logs/export", headers=headers).status_code == 401

    # Doğru X-Operator-Pin başlığı ile izinli
    ok_pin = {"X-Operator-Pin": "gizli-1234"}
    assert client.get("/api/status", headers=ok_pin).status_code == 200
    assert client.post("/api/command", json={"text": "durum ne"}, headers=ok_pin).status_code == 200
    assert client.get("/api/logs", headers=ok_pin).status_code == 200
    assert client.get("/api/logs/export", headers=ok_pin).status_code == 200

    # Doğru Bearer token ile de izinli
    ok_bearer = {"Authorization": "Bearer gizli-1234"}
    assert client.get("/api/status", headers=ok_bearer).status_code == 200
    assert client.get("/api/logs", headers=ok_bearer).status_code == 200
