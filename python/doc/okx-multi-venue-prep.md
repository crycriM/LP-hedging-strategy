# OKX Multi-Venue Prep — LP-hedging-strategy

Source of truth: `../clmm-animation/docs/common-hedge-reconciliation-and-task-split-20261208.md`, section **C. `LP-hedging-strategy`**. This file tracks the phased status of section C work in this repo.

## C.1 Fix pre-existing defects before reusing any code (Phase 2 prep)

Scope of the first task (this loop): **fail closed on price retrieval** — remove the silent `$1.0` fallback in `python/hedge_rebalancer/hedge_rebalancer.py` and its consumers. Failed, missing, nonfinite or nonpositive quotes must not generate orders; affected symbols are logged and skipped; good prices (including a genuine `1.0` quote) are preserved.

Scope of the second task (this loop): **min-USD threshold key mismatch** — honor `triggers.min_usd` first, fall back to the legacy `triggers.min_usd_trigger` key when absent, then the existing 200.0 default. An explicit zero threshold is honored. Invalid thresholds (boolean, non-numeric, nonfinite, negative) fail closed: no auto-hedge order is generated that run. Comparison and unrelated logic are preserved.

The remaining C.1 bullets stay open:

- [ ] Replace BitGet `XXXUSDT` symbol keying with exact Solana mint → canonical underlying mapping from the research artifact.
- [ ] Verify `lp-monitor` and Python aggregation capture uncollected LP fees and idle wallet balances (plus per-bin data if `expected_holdings` adopted).

### Notes

- `PONYTAIL-DEBT.md` referenced by `AGENTS.md` does not exist at the solution root; nothing to honor from it. Coordinator informed.
- `hedge_rebalancer.py` imports `datafeed` / `datafeed.broker_handler`, which are **not present in this standalone repo** (legacy coupling residue). Offline tests stub these modules; no code change made for this in this task.
- Tests live in `python/tests/`, run in the dedicated `python/.venv` (`uv venv` + pandas/numpy/pyyaml/python-dotenv/requests/pytest). No live calls, no credentials, no `mm_core`.

### Defect detail (before fix)

- `get_token_prices_usd()`: initialized `prices = {symbol: 1.0 for symbol in symbols}`; per-symbol fetch errors returned `1.0`; missing `symbol_prices` entries defaulted to `1.0`; the outer exception handler set **all** prices to `1.0`.
- Consumer `check_hedge_rebalance()`: `price_usd = prices.get(symbol, 1.0)` sized USD differences on the bogus default; a broken quote silently produced an under-stated (or wrongly zero) USD difference that could still trip triggers and generate orders.
- `check_hedge_rebalance()` read only `triggers.get('min_usd_trigger', 200.0)` while `python/pythonConfig.yaml` defines `min_usd: 200`: a `min_usd` value set in YAML silently had no effect, and the 200.0 default was in play only by coincidence. Invalid values (booleans coerce to numbers, negatives, NaN) would be accepted or silently default.
- Ratio triggers evaluated the **raw** `net_gross_ratio` even in smoothed mode, so a smoothed crossing did not fire and a raw crossing could fire where the configured mode said otherwise; the sell alert printed the MA ratio while the buy alert printed the raw ratio — alerts disagreed with the decision and with each other.

### Fix design (after)

- `get_token_prices_usd()` returns a dict containing **only** symbols with a validated, finite, strictly positive quote. Any fetch failure, missing/`last` key, non-numeric, nonfinite (NaN/inf) or nonpositive value is excluded and logged as a warning; the outer failure path returns `{}` (fail closed).
- `check_hedge_rebalance()` skips a symbol entirely (warning log, no results row, no order, no Telegram trigger) when no valid quote exists for it, and defensively re-validates the retrieved quote (presence, finite, > 0) and the computed finite USD difference.
- A genuine `1.0` quote (e.g. a stablecoin leg) is preserved because validation is value-based, not sentinel-based.
- New `resolve_min_usd_trigger(triggers)`: `min_usd` → legacy `min_usd_trigger` → `200.0`; explicit zero honored; boolean/non-numeric/negative/nonfinite → `None`. The caller then logs an error and sets the threshold to `math.inf`, so the untouched `usd_difference < min_usd_trigger` comparison generates no orders (fail closed) while the rest of the run (rows, logs, non-auto suggestions) is unaffected.
- New `effective_ratio = net_gross_ratio_ma if use_smoothed_qty else net_gross_ratio`: both ratio-trigger conditions, their log lines and both alert bodies now use it (alerts standardized to `Net/Gross Ratio: <effective>`). `Net/Gross Ratio` and `Net/Gross Ratio MA` remain separate CSV fields; action/size/USD gate already used the effective `difference` and are unchanged. Downstream order construction (`hedge_automation/auto_hedge.py`) consumes `Auto Hedge` / `Trigger Auto Order` / `Rebalance Action` / `Rebalance Value` from `REBALANCING_LATEST_CSV` and therefore stays consistent without changes.

## Status

| Date | Step | Result |
|---|---|---|
| 2026-12-17 | TDD red: offline mocked tests for fail-closed price behavior | committed `ba17acb`, 10 failed / 4 passed (expected red) |
| 2026-12-17 | Implementation: fail-closed `get_token_prices_usd` + consumer skip | 14/14 passed (exit 0) |
| 2026-12-17 | Commit implementation + this doc | `f6a8ddd` (fixture fixup `0d43871`) |
| 2026-12-17 | TDD red: min-USD threshold tests (`python/tests/test_hedge_rebalancer_min_usd.py`) | committed `602a2ce`, 21 failed / 3 passed (expected red) |
| 2026-12-17 | Implementation: `resolve_min_usd_trigger` + fail-closed caller | full offline suite 38/38 passed (exit 0) |
| 2026-12-17 | TDD red: raw-vs-smoothed consistency tests (`python/tests/test_hedge_rebalancer_ratio_qty.py`) | committed `c67e9ff`, 3 failed / 7 passed (expected red) |
| 2026-12-17 | Implementation: effective-ratio triggers, logs and alerts | full offline suite 48/48 passed (exit 0) |
| 2026-12-17 | C.1 remaining bullets | open, next tasks |
