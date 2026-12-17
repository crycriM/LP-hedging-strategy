"""Offline tests: fail-closed USD price retrieval and consumption in the hedge
rebalancer. Failed/missing/nonfinite/nonpositive quotes must never generate
orders; good quotes (including genuine 1.0) must be preserved."""
import asyncio
import logging
import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
if TESTS_DIR.parent.as_posix() not in sys.path:
    sys.path.insert(0, TESTS_DIR.parent.as_posix())

import hedge_rebalancer.hedge_rebalancer as hr  # noqa: E402

FAKE = sys.modules["datafeed"].fake_state


class _DynamicUsdtMap(dict):
    """Symbol map used by retrieval tests: every symbol maps to `SYM/USDT`."""

    def get(self, symbol, default=None):
        return f"{symbol}/USDT"


@pytest.fixture(autouse=True)
def usdt_symbol_map(monkeypatch):
    monkeypatch.setattr(hr, "SYMBOL_MAP", _DynamicUsdtMap())


@pytest.fixture(autouse=True)
def clean_fake_state():
    FAKE.tickers = {}
    FAKE.raise_for = set()
    yield
    FAKE.tickers = {}
    FAKE.raise_for = set()


def _fetch(symbols):
    return asyncio.run(hr.get_token_prices_usd(symbols))


# ---------------------------------------------------------------- retrieval

def test_valid_price_preserved():
    FAKE.tickers = {"SOL/USDT": {"last": "100.5"}}
    assert _fetch(["SOL"]) == {"SOL": 100.5}


def test_genuine_one_dollar_price_preserved():
    """A real $1.00 quote must survive: no sentinel-based rejection."""
    FAKE.tickers = {"USDT/USDT": {"last": 1.0}}
    assert _fetch(["USDT"]) == {"USDT": 1.0}


def test_failed_fetch_excluded():
    FAKE.raise_for = {"ETH/USDT"}
    prices = _fetch(["ETH"])
    assert "ETH" not in prices
    assert 1.0 not in prices.values()


def test_missing_last_excluded():
    FAKE.tickers = {"ETH/USDT": {"bid": 2000.0}}
    assert "ETH" not in _fetch(["ETH"])


def test_nonnumeric_last_excluded():
    FAKE.tickers = {"ETH/USDT": {"last": "not-a-number"}}
    assert "ETH" not in _fetch(["ETH"])


def test_nonfinite_last_excluded():
    FAKE.tickers = {"ETH/USDT": {"last": float("nan")}}
    assert "ETH" not in _fetch(["ETH"])
    FAKE.tickers = {"ETH/USDT": {"last": "inf"}}
    assert "ETH" not in _fetch(["ETH"])


def test_nonpositive_last_excluded():
    FAKE.tickers = {"ETH/USDT": {"last": 0}}
    assert "ETH" not in _fetch(["ETH"])
    FAKE.tickers = {"ETH/USDT": {"last": -5.0}}
    assert "ETH" not in _fetch(["ETH"])


def test_empty_symbols_returns_empty():
    assert _fetch([]) == {}


def test_mixed_batch_good_prices_preserved_bad_skipped():
    FAKE.tickers = {
        "SOL/USDT": {"last": 150.0},
        "USDT/USDT": {"last": 1.0},        # genuine $1
        "ETH/USDT": {"last": float("nan")},
        "JUP/USDT": {},                    # missing 'last'
        "MET/USDT": {"last": 0.0},         # nonpositive
    }
    FAKE.raise_for = {"ZEC/USDT"}
    prices = _fetch(["SOL", "USDT", "ETH", "JUP", "MET", "ZEC"])
    assert prices == {"SOL": 150.0, "USDT": 1.0}


def test_failures_are_logged():
    FAKE.raise_for = {"ETH/USDT"}
    records = []

    class _Handler(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage())

    h = _Handler()
    logger = logging.getLogger(hr.__name__.rsplit(".", 1)[0] + "." + hr.__name__)
    # hr.logger is 'hedge_rebalancer.hedge_rebalancer'
    hr.logger.addHandler(h)
    try:
        _fetch(["ETH"])
    finally:
        hr.logger.removeHandler(h)
    assert any("ETH" in msg for msg in records)


# ------------------------------------------------------------------ consumer

@pytest.fixture
def rebal_env(monkeypatch, tmp_path):
    """Deterministic environment for check_hedge_rebalance: SOL, ETH & USDC
    have LP exposure and no hedge; prices dict only has SOL and USDC (genuine
    $1.0 quote for USDC)."""
    monkeypatch.setattr(hr, "SYMBOL_MAP", {})
    monkeypatch.setattr(hr, "HEDGABLE_TOKENS", {"SOL": {"solana": []},
                                               "ETH": {"ethereum": []},
                                               "USDC": {"ethereum": []}})
    monkeypatch.setattr(
        hr, "get_config",
        lambda: {"hedge_rebalancer": {"triggers": {"positive": 0.2, "negative": -0.2,
                                                  "min_usd_trigger": 200.0},
                                      "smoother": {"use_smoothed_qty": False,
                                                   "smoothing_lookback_h": 24}}},
    )
    monkeypatch.setattr(hr, "calculate_hedge_quantities",
                        lambda: {"SOL": 0.0, "ETH": 0.0, "USDC": 0.0})
    monkeypatch.setattr(hr, "calculate_lp_quantities",
                        lambda: {"SOL": 5.0, "ETH": 2.0, "USDC": 250.0})
    monkeypatch.setattr(hr, "compute_ma", lambda q, lb, persist=True: dict(q))
    monkeypatch.setattr(hr, "load_auto_hedge_tokens",
                        lambda: {"SOL": True, "ETH": True, "USDC": True})
    async def fake_get_prices(symbols):
        return {"SOL": 150.0, "USDC": 1.0}

    monkeypatch.setattr(hr, "get_token_prices_usd", fake_get_prices)
    monkeypatch.setattr(hr, "last_smoothing_dict", {"SOL": 5.0, "ETH": 2.0, "USDC": 250.0})
    tg = []
    monkeypatch.setattr(hr.TGMessenger, "send", staticmethod(
        lambda message, chat: tg.append((message, chat))))
    monkeypatch.setattr(hr, "REBALANCING_HISTORY_DIR", tmp_path / "history")
    monkeypatch.setattr(hr, "REBALANCING_LATEST_CSV", tmp_path / "latest.csv")
    return {"tg": tg, "tmp_path": tmp_path}


def test_consumer_skips_symbols_without_valid_price(rebal_env):
    results = hr.check_hedge_rebalance()
    tokens = [row["Token"] for row in results]
    assert "ETH" not in tokens          # no valid quote -> symbol skipped
    assert "SOL" in tokens              # valid quote -> processed


def test_consumer_no_order_from_missing_price(rebal_env):
    results = hr.check_hedge_rebalance()
    for row in results:
        assert row["Token"] != "ETH"
    assert not any("Token: ETH" in msg for msg, _ in rebal_env["tg"])


def test_consumer_uses_real_price_for_good_symbols(rebal_env):
    results = {row["Token"]: row for row in hr.check_hedge_rebalance()}
    # SOL: lp 5.0, hedge 0 -> auto-hedge trigger, sized on the real $150 quote.
    assert results["SOL"]["Trigger Auto Order"] is True
    assert results["SOL"]["Rebalance Value"] == pytest.approx(5.0)
    # Genuine $1 quote is processed normally.
    assert results["USDC"]["Trigger Auto Order"] is True
    assert results["USDC"]["Rebalance Value"] == pytest.approx(250.0)


def test_consumer_defends_against_bogus_price_in_dict(rebal_env, monkeypatch):
    """Consumer-level validation: even if a price dict smuggles in a bad value
    (None/nonfinite/nonpositive), the symbol is skipped, never sized."""
    async def bogus_get_prices(symbols):
        return {"SOL": 150.0, "USDC": 1.0, "ETH": None}

    monkeypatch.setattr(hr, "get_token_prices_usd", bogus_get_prices)
    results = {row["Token"]: row for row in hr.check_hedge_rebalance()}
    assert "ETH" not in results
    assert results["SOL"]["Trigger Auto Order"] is True
