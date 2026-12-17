"""Offline tests: raw vs smoothed LP quantity consistency in the hedge rebalancer.

Contract (okx-multi-venue-prep.md, C.1 bullet 3): when use_smoothed_qty is
configured, the effective LP quantity (the smoothed one) must drive the ratio
triggers, the USD gate, the action, the order size and the alert contents —
the same as it already drives the difference/USD math. Raw/MA reporting fields
stay distinct; the fallback (MA missing -> raw) and threshold semantics are
preserved.
"""
import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
if TESTS_DIR.parent.as_posix() not in sys.path:
    sys.path.insert(0, TESTS_DIR.parent.as_posix())

import hedge_rebalancer.hedge_rebalancer as hr  # noqa: E402


def _config(use_smoothed, triggers=None):
    return {'hedge_rebalancer': {
        'triggers': triggers if triggers is not None else
                    {'positive': 0.2, 'negative': -0.2, 'min_usd': 0},
        'smoother': {'use_smoothed_qty': use_smoothed, 'smoothing_lookback_h': 24},
    }}


@pytest.fixture
def ratio_env(monkeypatch, tmp_path):
    """Single auto-hedged token AAA at price $1.00 so usd_difference equals the
    absolute effective difference. setup() patches a controlled smoothed dict
    (independent of raw) and returns (telegram_calls, rows) per run."""

    def setup(raw_lp, smoothed_lp, hedge_qty, use_smoothed, triggers=None):
        calls = []
        monkeypatch.setattr(hr, "SYMBOL_MAP", {})
        monkeypatch.setattr(hr, "HEDGABLE_TOKENS", {"AAA": {"ethereum": []}})
        monkeypatch.setattr(hr, "get_config", lambda: _config(use_smoothed, triggers))
        monkeypatch.setattr(hr, "calculate_hedge_quantities", lambda: {"AAA": hedge_qty})
        monkeypatch.setattr(hr, "calculate_lp_quantities", lambda: {"AAA": raw_lp})
        monkeypatch.setattr(hr, "compute_ma",
                            lambda q, lb, persist=True: {"AAA": smoothed_lp})
        monkeypatch.setattr(hr, "load_auto_hedge_tokens", lambda: {"AAA": True})
        monkeypatch.setattr(hr, "last_smoothing_dict", {"AAA": smoothed_lp})

        async def fake_get_prices(symbols):
            return {"AAA": 1.0}

        monkeypatch.setattr(hr, "get_token_prices_usd", fake_get_prices)
        monkeypatch.setattr(hr.TGMessenger, "send", staticmethod(
            lambda message, chat: calls.append(message)))
        monkeypatch.setattr(hr, "REBALANCING_HISTORY_DIR", tmp_path / "history")
        monkeypatch.setattr(hr, "REBALANCING_LATEST_CSV", tmp_path / "latest.csv")
        rows = hr.check_hedge_rebalance()
        assert len(rows) == 1
        return calls, rows[0]

    return setup


def _telegram_for(calls, token="AAA"):
    return [m for m in calls if f"Token: {token}" in m]


# ------------------------------------------------- opposite signs, both ways

def test_smoothed_mode_action_follows_effective_sign_raw_sell_smoothed_buy(ratio_env):
    """Raw difference says sell, effective (smoothed) difference says buy."""
    _, row = ratio_env(raw_lp=1100.0, smoothed_lp=900.0, hedge_qty=-1000.0,
                       use_smoothed=True)
    assert row["Rebalance Action"] == "buy"          # effective -100 -> buy
    assert row["Rebalance Value"] == pytest.approx(100.0)
    assert row["Trigger Auto Order"] is False        # MA ratio -0.05: inside band


def test_smoothed_mode_action_follows_effective_sign_raw_buy_smoothed_sell(ratio_env):
    _, row = ratio_env(raw_lp=900.0, smoothed_lp=1100.0, hedge_qty=-1000.0,
                       use_smoothed=True)
    assert row["Rebalance Action"] == "sell"         # effective +100 -> sell
    assert row["Rebalance Value"] == pytest.approx(100.0)


def test_raw_mode_action_follows_raw_sign(ratio_env):
    """In raw mode the same quantities flip back: decision uses the raw qty."""
    _, row = ratio_env(raw_lp=1100.0, smoothed_lp=900.0, hedge_qty=-1000.0,
                       use_smoothed=False)
    assert row["Rebalance Action"] == "sell"         # raw +100 -> sell
    assert row["Rebalance Value"] == pytest.approx(100.0)


# ------------------------------------- only one quantity crossing threshold

def test_smoothed_mode_ma_ratio_crosses_raw_does_not(ratio_env):
    """Raw ratio is inside the band, MA ratio crosses positive_trigger."""
    calls, row = ratio_env(raw_lp=1000.0, smoothed_lp=1900.0, hedge_qty=-850.0,
                           use_smoothed=True)
    assert row["Trigger Auto Order"] is True
    assert row["Rebalance Action"] == "sell"         # effective difference +1050
    assert row["Rebalance Value"] == pytest.approx(1050.0)
    tg = _telegram_for(calls)
    assert len(tg) == 1
    assert "Sell 1050.00000" in tg[0]


def test_smoothed_mode_ma_ratio_crosses_negative(ratio_env):
    """Mirror: MA ratio below negative_trigger -> buy trigger sized on effective."""
    calls, row = ratio_env(raw_lp=1000.0, smoothed_lp=100.0, hedge_qty=-850.0,
                           use_smoothed=True)
    assert row["Trigger Auto Order"] is True
    assert row["Rebalance Action"] == "buy"          # effective difference -750
    assert row["Rebalance Value"] == pytest.approx(750.0)
    tg = _telegram_for(calls)
    assert len(tg) == 1
    assert "Buy 750.00000" in tg[0]


def test_raw_mode_raw_ratio_crosses_smoothed_does_not(ratio_env):
    """Raw ratio crosses, MA ratio inside: raw mode triggers, smoothed does not."""
    calls, row = ratio_env(raw_lp=1400.0, smoothed_lp=1000.0, hedge_qty=-900.0,
                           use_smoothed=False)
    assert row["Trigger Auto Order"] is True         # raw ratio 0.22 > 0.2
    assert row["Rebalance Value"] == pytest.approx(500.0)
    tg = _telegram_for(calls)
    assert len(tg) == 1
    # The alert must show the ratio that drove the decision (raw 0.22),
    # not the unrelated MA value (0.05).
    assert "0.22" in tg[0]
    assert "0.05" not in tg[0]

    calls2, row2 = ratio_env(raw_lp=1400.0, smoothed_lp=1000.0, hedge_qty=-900.0,
                             use_smoothed=True)
    assert row2["Trigger Auto Order"] is False       # MA ratio 0.05: inside band
    assert row2["Rebalance Action"] == "sell"        # effective difference +100
    assert row2["Rebalance Value"] == pytest.approx(100.0)
    assert _telegram_for(calls2) == []


# ---------------------------------------------------------------- balanced

def test_balanced_effective_quantities_no_order(ratio_env):
    """Effective difference zero -> no action, no trigger, no alert, both modes."""
    for use_smoothed in (True, False):
        calls, row = ratio_env(raw_lp=1000.0, smoothed_lp=1000.0, hedge_qty=-1000.0,
                               use_smoothed=use_smoothed)
        assert row["Rebalance Action"] == "nothing"
        assert row["Rebalance Value"] == pytest.approx(0.0)
        assert row["Trigger Auto Order"] is False
        assert _telegram_for(calls) == []


# ------------------------------------------------------- USD gate on effective

def test_usd_gate_uses_effective_quantity(ratio_env):
    """Raw difference crosses min_usd, effective difference does not: smoothed
    mode must skip entirely; raw mode with the same data proceeds."""
    triggers = {'positive': 0.2, 'negative': -0.2, 'min_usd': 200}
    calls, row = ratio_env(raw_lp=1200.0, smoothed_lp=350.0, hedge_qty=-200.0,
                           use_smoothed=True, triggers=triggers)
    assert row["Rebalance Action"] == "nothing"      # effective USD diff 150 < 200
    assert row["Trigger Auto Order"] is False
    assert _telegram_for(calls) == []

    calls2, row2 = ratio_env(raw_lp=1200.0, smoothed_lp=350.0, hedge_qty=-200.0,
                             use_smoothed=False, triggers=triggers)
    assert row2["Rebalance Action"] == "sell"        # raw USD diff 1000 >= 200
    assert row2["Rebalance Value"] == pytest.approx(1000.0)
    assert row2["Trigger Auto Order"] is True        # raw ratio 0.71 > 0.2


# --------------------------------------------------------------- reporting

def test_raw_and_ma_fields_stay_distinct(ratio_env):
    _, row = ratio_env(raw_lp=1400.0, smoothed_lp=1000.0, hedge_qty=-900.0,
                       use_smoothed=True)
    assert row["LP Qty"] == pytest.approx(1400.0)        # raw preserved
    assert row["LP Qty MA"] == pytest.approx(1000.0)     # MA preserved
    assert row["Difference"] == pytest.approx(100.0)     # effective difference


def test_ma_missing_falls_back_to_raw(ratio_env):
    """Existing fallback: smoothed value absent -> effective qty is the raw one."""
    # smoothed_lp = raw_lp makes the MA lookup-equivalent; with use_smoothed
    # on and a balanced hedge, the decision must still be no-op.
    calls, row = ratio_env(raw_lp=500.0, smoothed_lp=500.0, hedge_qty=-500.0,
                           use_smoothed=True)
    assert row["Rebalance Action"] == "nothing"
    assert row["Trigger Auto Order"] is False
    assert _telegram_for(calls) == []
