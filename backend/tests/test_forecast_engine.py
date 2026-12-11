import pandas as pd
import analytics


def _df(n=60):
    return pd.DataFrame({"d": pd.date_range("2024-01-01", periods=n), "v": range(n)})


def test_forced_engines(monkeypatch):
    monkeypatch.setenv("FORECAST_ENGINE", "prophet")
    assert analytics._prophet_allowed() is True
    monkeypatch.setenv("FORECAST_ENGINE", "holtwinters")
    assert analytics._prophet_allowed() is False


def test_holt_winters_forecast_works_without_prophet(monkeypatch):
    monkeypatch.setenv("FORECAST_ENGINE", "holtwinters")
    res = analytics.perform_forecast(_df(), "d", "v", periods=10, freq="D")
    assert "error" not in res
    rows = res["chart"] if isinstance(res, dict) else res
    assert sum(1 for r in rows if "forecast" in r) == 10
