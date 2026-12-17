"""Shared offline test environment for python/tests.

Sets sandboxed ROOT_DIR/LOG_DIR/DATA_DIR/config paths BEFORE any repo module is
imported (path_config reads env at import time), and stubs the missing
`datafeed` package (legacy coupling residue not present in this standalone
repo) so `hedge_rebalancer` can be imported without network or credentials.
"""
import os
import sys
import tempfile
import types
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent.parent          # LP-hedging-strategy/
PYTHON_DIR = TESTS_DIR.parent                # LP-hedging-strategy/python/

TMP = Path(tempfile.mkdtemp(prefix="lp_hedge_tests_"))
(TMP / "logs").mkdir()
(TMP / "lp-data").mkdir()

os.environ["ROOT_DIR"] = str(TMP)
os.environ["LP_HEDGE_LOG_DIR"] = str(TMP / "logs")
os.environ["LP_HEDGE_DATA_DIR"] = str(TMP / "lp-data")
os.environ["PYTHON_YAML_CONFIG_PATH"] = str(TMP / "pythonConfig.yaml")
(TMP / "pythonConfig.yaml").write_text(
    "hedge_rebalancer:\n"
    "  triggers:\n"
    "    positive: 0.2\n"
    "    negative: -0.2\n"
    "    min_usd: 200\n"
)
# Also make a pythonConfig.yaml visible relative to ROOT_DIR in case the env
# override is dropped (config.py falls back to ROOT_DIR/python/pythonConfig.yaml).
(TMP / "python").mkdir()
(TMP / "python" / "pythonConfig.yaml").write_text(
    "hedge_rebalancer:\n"
    "  triggers:\n"
    "    positive: 0.2\n"
    "    negative: -0.2\n"
    "    min_usd: 200\n"
)

if PYTHON_DIR.as_posix() not in sys.path:
    sys.path.insert(0, PYTHON_DIR.as_posix())

# ---- datafeed stub (module absent from this standalone repo) ---------------
if "datafeed" not in sys.modules:
    datafeed = types.ModuleType("datafeed")
    datafeed.__path__ = []
    sys.modules["datafeed"] = datafeed

    fake = types.SimpleNamespace(
        tickers={},        # mapped_symbol -> ccxt-like ticker dict
        raise_for=set(),   # mapped_symbol -> fetch raises
    )

    class _FakeExchange:
        async def fetch_ticker(self, symbol):
            if symbol in fake.raise_for:
                raise RuntimeError(f"simulated fetch failure for {symbol}")
            if symbol in fake.tickers:
                return dict(fake.tickers[symbol])
            raise RuntimeError(f"unknown symbol {symbol}")

        async def close(self):
            pass

    class _FakeEndPoint:
        def __init__(self):
            self._exchange_async = _FakeExchange()

    class _FakeBrokerHandler:
        def __init__(self, *args, **kwargs):
            self.end_point = kwargs.get("end_point_trade") or _FakeEndPoint()

        @staticmethod
        def build_end_point(*args, **kwargs):
            return _FakeEndPoint()

        async def close_exchange_async(self):
            pass

    datafeed.fake_state = fake
    datafeed.bitgetfeed = types.ModuleType("datafeed.bitgetfeed")
    sys.modules["datafeed.bitgetfeed"] = datafeed.bitgetfeed
    broker_handler = types.ModuleType("datafeed.broker_handler")
    broker_handler.BrokerHandler = _FakeBrokerHandler
    sys.modules["datafeed.broker_handler"] = broker_handler
