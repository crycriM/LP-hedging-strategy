"""Offline tests for the min-USD threshold resolution in the hedge rebalancer.

Config contract (okx-multi-venue-prep.md, C.1 bullet 2):
- triggers.min_usd wins when present; legacy triggers.min_usd_trigger is used
  when min_usd is absent; 200.0 applies when neither is set.
- An explicit zero threshold is honored (it is not "missing").
- Invalid thresholds (boolean, non-numeric, nonfinite, negative) fail closed:
  no auto-hedge order may be generated.
"""
import logging
import math
import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
if TESTS_DIR.parent.as_posix() not in sys.path:
    sys.path.insert(0, TESTS_DIR.parent.as_posix())

import hedge_rebalancer.hedge_rebalancer as hr  # noqa: E402

# ------------------------------------------------------------ resolver unit

def test_min_usd_wins_over_legacy():
    assert hr.resolve_min_usd_trigger({'min_usd': 750, 'min_usd_trigger': 999}) == 750.0


def test_legacy_fallback_when_min_usd_absent():
    assert hr.resolve_min_usd_trigger({'min_usd_trigger': 300}) == 300.0


def test_default_when_both_absent():
    assert hr.resolve_min_usd_trigger({}) == 200.0


def test_explicit_zero_is_honored():
    assert hr.resolve_min_usd_trigger({'min_usd': 0}) == 0.0


def test_explicit_zero_legacy_is_honored():
    assert hr.resolve_min_usd_trigger({'min_usd_trigger': 0}) == 0.0


def test_yaml_int_is_accepted():
    assert hr.resolve_min_usd_trigger({'min_usd': 250}) == 250.0


def test_negative_min_usd_fails_closed():
    assert hr.resolve_min_usd_trigger({'min_usd': -5}) is None


def test_nonfinite_min_usd_fails_closed():
    assert hr.resolve_min_usd_trigger({'min_usd': float('nan')}) is None
    assert hr.resolve_min_usd_trigger({'min_usd': float('inf')}) is None


def test_boolean_min_usd_fails_closed():
    assert hr.resolve_min_usd_trigger({'min_usd': True}) is None
    assert hr.resolve_min_usd_trigger({'min_usd': False}) is None


def test_nonnumeric_min_usd_fails_closed():
    assert hr.resolve_min_usd_trigger({'min_usd': '200'}) is None


def test_null_min_usd_fails_closed():
    # YAML `min_usd:` with no value parses to None: present but invalid.
    assert hr.resolve_min_usd_trigger({'min_usd': None}) is None


def test_invalid_legacy_key_fails_closed():
    assert hr.resolve_min_usd_trigger({'min_usd_trigger': -1}) is None
    assert hr.resolve_min_usd_trigger({'min_usd_trigger': True}) is None


def test_min_usd_invalid_falls_closed_not_to_legacy():
    # An invalid min_usd must NOT silently fall back to the legacy value.
    assert hr.resolve_min_usd_trigger({'min_usd': -5, 'min_usd_trigger': 300}) is None


# ------------------------------------------------------------ end-to-end

def _config(triggers):
    return {'hedge_rebalancer': {
        'triggers': triggers,
        'smoother': {'use_smoothed_qty': False, 'smoothing_lookback_h': 24},
    }}


@pytest.fixture
def min_usd_env(monkeypatch, tmp_path):
    """Single auto-hedged token AAA, hedge 0, LP qty = lp_qty, price $1.00 so
    usd_difference == lp_qty exactly. Returns a runner(runner) helper."""
    calls = []

    def setup(triggers, lp_qty):
        monkeypatch.setattr(hr, "SYMBOL_MAP", {})
        monkeypatch.setattr(hr, "HEDGABLE_TOKENS", {"AAA": {"ethereum": []}})
        monkeypatch.setattr(hr, "get_config", lambda: _config(triggers))
        monkeypatch.setattr(hr, "calculate_hedge_quantities", lambda: {"AAA": 0.0})
        monkeypatch.setattr(hr, "calculate_lp_quantities", lambda: {"AAA": lp_qty})
        monkeypatch.setattr(hr, "compute_ma", lambda q, lb, persist=True: dict(q))
        monkeypatch.setattr(hr, "load_auto_hedge_tokens", lambda: {"AAA": True})
        monkeypatch.setattr(hr, "last_smoothing_dict", {"AAA": lp_qty})

        async def fake_get_prices(symbols):
            return {"AAA": 1.0}

        monkeypatch.setattr(hr, "get_token_prices_usd", fake_get_prices)
        monkeypatch.setattr(hr.TGMessenger, "send", staticmethod(
            lambda message, chat: calls.append((message, chat))))
        monkeypatch.setattr(hr, "REBALANCING_HISTORY_DIR", tmp_path / "history")
        monkeypatch.setattr(hr, "REBALANCING_LATEST_CSV", tmp_path / "latest.csv")
        return calls

    return setup


def _triggered(rows):
    return [r for r in rows if r["Trigger Auto Order"]]


def test_min_usd_boundary_at_exact_value_triggers(min_usd_env):
    calls = min_usd_env({'min_usd': 750}, lp_qty=750.0)
    rows = hr.check_hedge_rebalance()
    assert len(_triggered(rows)) == 1          # 750 < 750 is false -> proceed
    assert any("Token: AAA" in m for m, _ in calls)


def test_min_usd_below_boundary_is_skipped(min_usd_env):
    min_usd_env({'min_usd': 750}, lp_qty=749.99)
    rows = hr.check_hedge_rebalance()
    assert _triggered(rows) == []              # 749.99 < 750 -> skip, no order
    assert rows[0]["Rebalance Action"] == "nothing"


def test_legacy_min_usd_trigger_used_when_min_usd_absent(min_usd_env):
    calls = min_usd_env({'min_usd_trigger': 300}, lp_qty=300.0)
    rows = hr.check_hedge_rebalance()
    assert len(_triggered(rows)) == 1
    assert any("Token: AAA" in m for m, _ in calls)

    min_usd_env({'min_usd_trigger': 300}, lp_qty=299.99)
    assert _triggered(hr.check_hedge_rebalance()) == []


def test_default_200_applies_when_both_absent(min_usd_env):
    calls = min_usd_env({}, lp_qty=200.0)
    rows = hr.check_hedge_rebalance()
    assert len(_triggered(rows)) == 1
    assert any("Token: AAA" in m for m, _ in calls)

    min_usd_env({}, lp_qty=199.99)
    assert _triggered(hr.check_hedge_rebalance()) == []


def test_explicit_zero_does_not_block_small_exposure(min_usd_env):
    calls = min_usd_env({'min_usd': 0}, lp_qty=0.01)
    rows = hr.check_hedge_rebalance()
    assert len(_triggered(rows)) == 1
    assert any("Token: AAA" in m for m, _ in calls)


@pytest.mark.parametrize("triggers", [
    {'min_usd': -5},
    {'min_usd_trigger': -1},
    {'min_usd': True},
    {'min_usd': float('nan')},
    {'min_usd': '200'},
    {'min_usd': None},
])
def test_invalid_threshold_fails_closed_no_order(min_usd_env, triggers, caplog):
    """Even with huge USD exposure, an invalid threshold must never produce an
    auto-hedge order or Telegram trigger, and the failure must be logged."""
    calls = min_usd_env(triggers, lp_qty=100000.0)
    with caplog.at_level(logging.ERROR, logger=hr.__name__):
        rows = hr.check_hedge_rebalance()
    assert _triggered(rows) == []
    assert calls == []                                   # no telegram sent
    assert any("min_usd" in r.getMessage().lower() or "failing closed" in r.getMessage().lower()
               for r in caplog.records)
