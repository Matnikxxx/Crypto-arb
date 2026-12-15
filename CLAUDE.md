# Project rules

This is a cryptocurrency-only research, backtesting and paper-trading platform. Architecture: `docs/ARCHITECTURE.md`.

Authoritative strategy specs live in `strategies/` and must be read before changing either strategy. Their crypto mapping is `strategies/CRYPTO_ADAPTATION.md`.
Never edit, simplify or merge the two `*_STRATEGY.md` originals except via a documented, justified research revision.
Keep the strategies separate: `statarb/` implements `strategies/STATISTICAL_ARBITRAGE_STRATEGY.md`; `xarb/` implements `strategies/CROSS_EXCHANGE_ARBITRAGE_STRATEGY.md`.
Companion notes: `strategies/*_RESEARCH_NOTES.md`.
Active forward test: `strategies/CONSENSUS_MOMENTUM_V6_STRATEGY.md` (re-read before every daily check; its Pine code is authoritative). Starting balance 1000.

Research and paper trading only. Never add:
- real orders, private endpoints, credentials, withdrawals or transfers, or a live-trading switch (guarded by `tests/test_platform.py::test_no_live_trading_code_paths`);
- scheduled or 24/7 workflows;
- paid dependencies (no CCXT Pro);
- fabricated data or results.

Net profit is always computed after all costs. Backtests must stay causal.
The normal test suite must not need network access: `python -m pytest -q tests`.
