# OKX Multi-Venue Prep — LP-hedging-strategy

Source of truth: `../clmm-animation/docs/common-hedge-reconciliation-and-task-split-20261208.md`, section **C. `LP-hedging-strategy`**. This file tracks the phased status of section C work in this repo.

## C.1 Fix pre-existing defects before reusing any code (Phase 2 prep)

Scope of the first task (this loop): **fail closed on price retrieval** — remove the silent `$1.0` fallback in `python/hedge_rebalancer/hedge_rebalancer.py` and its consumers. Failed, missing, nonfinite or nonpositive quotes must not generate orders; affected symbols are logged and skipped; good prices (including a genuine `1.0` quote) are preserved.

The remaining C.1 bullets are **not** part of this task and stay open:

- [ ] `triggers.min_usd_trigger` vs YAML `triggers.min_usd` key mismatch (code reads `min_usd_trigger`, `python/pythonConfig.yaml` defines `min_usd: 200` → default 200.0 is silently used; confirmed present).
- [ ] Raw-vs-smoothed mismatch between trigger evaluation and order sizing.
- [ ] Replace BitGet `XXXUSDT` symbol keying with exact Solana mint → canonical underlying mapping from the research artifact.
- [ ] Verify `lp-monitor` and Python aggregation capture uncollected LP fees and idle wallet balances (plus per-bin data if `expected_holdings` adopted).

### Notes

- `PONYTAIL-DEBT.md` referenced by `AGENTS.md` does not exist at the solution root; nothing to honor from it. Coordinator informed.
- `hedge_rebalancer.py` imports `datafeed` / `datafeed.broker_handler`, which are **not present in this standalone repo** (legacy coupling residue). Offline tests stub these modules; no code change made for this in this task.
- Tests live in `python/tests/`, run in the dedicated `python/.venv` (`uv venv` + pandas/numpy/pyyaml/python-dotenv/requests/pytest). No live calls, no credentials, no `mm_core`.

### Defect detail (before fix)

- `get_token_prices_usd()`: initialized `prices = {symbol: 1.0 for symbol in symbols}`; per-symbol fetch errors returned `1.0`; missing `symbol_prices` entries defaulted to `1.0`; the outer exception handler set **all** prices to `1.0`.
- Consumer `check_hedge_rebalance()`: `price_usd = prices.get(symbol, 1.0)` sized USD differences on the bogus default; a broken quote silently produced an under-stated (or wrongly zero) USD difference that could still trip triggers and generate orders.

### Fix design (after)

- `get_token_prices_usd()` returns a dict containing **only** symbols with a validated, finite, strictly positive quote. Any fetch failure, missing/`last` key, non-numeric, nonfinite (NaN/inf) or nonpositive value is excluded and logged as a warning; the outer failure path returns `{}` (fail closed).
- `check_hedge_rebalance()` skips a symbol entirely (warning log, no results row, no order, no Telegram trigger) when no valid quote exists for it, and defensively re-validates the retrieved quote (presence, finite, > 0) and the computed finite USD difference.
- A genuine `1.0` quote (e.g. a stablecoin leg) is preserved because validation is value-based, not sentinel-based.

## Status

| Date | Step | Result |
|---|---|---|
| 2026-12-17 | TDD red: offline mocked tests for fail-closed price behavior | committed `ba17acb`, 10 failed / 4 passed (expected red) |
| 2026-12-17 | Implementation: fail-closed `get_token_prices_usd` + consumer skip | 14/14 passed (exit 0) |
| 2026-12-17 | Commit implementation + this doc | see git log below |
| 2026-12-17 | C.1 remaining bullets | open, next tasks |
