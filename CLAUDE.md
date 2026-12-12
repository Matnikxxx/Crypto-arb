# Project rules

Authoritative strategy specs live in `strategies/` and must be read before changing either strategy.
Never edit, simplify or merge the two `*_STRATEGY.md` originals except via a documented, justified research revision.
Keep the strategies separate: `statarb/` implements `strategies/STATISTICAL_ARBITRAGE_STRATEGY.md`; `xarb/` implements `strategies/CROSS_EXCHANGE_ARBITRAGE_STRATEGY.md`.
Companion notes: `strategies/*_RESEARCH_NOTES.md`. Research/paper only, no live trading.
