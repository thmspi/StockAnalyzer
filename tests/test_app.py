from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest


def test_dashboard_loads_without_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TIINGO_API_TOKEN", "")
    monkeypatch.setenv("TWELVE_DATA_API_KEY", "")
    app = AppTest.from_file(Path(__file__).parents[1] / "app.py").run(timeout=20)

    assert not app.exception
    assert app.title[0].value == "Stock timing simulator"
    assert any("TIINGO_API_TOKEN" in warning.value for warning in app.warning)


def test_dashboard_accepts_tiingo_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TIINGO_API_TOKEN", "test-token")
    monkeypatch.setenv("TWELVE_DATA_API_KEY", "")
    app = AppTest.from_file(Path(__file__).parents[1] / "app.py").run(timeout=20)

    assert not app.exception
    assert not any("TIINGO_API_TOKEN is not configured" in warning.value for warning in app.warning)
