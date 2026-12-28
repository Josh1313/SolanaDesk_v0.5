# Developer handoff — v0.5

This research desk remains **paper-only**. The Windows application has one launcher, `Start.cmd`; select Market Paper, Compare 3 strategies, or fictional Practice in the local UI. Keep comparison on the same dashboard with shared engine controls and separate journals. Phantom is a completely separate public-address monitor; no signing, transaction submission, live order endpoint or wallet secret exists in the project.

## Evidence from the v0.4 pilot

A read-only SQLite audit of a user-supplied journal, 27 December 2026 15:49–18:56 Europe/Madrid, found 148 completed cycles and one partial cycle, 7,213 raw discovery observations (2,471 distinct mints), 184 numeric-eligible observations (6 distinct mints), 95 recorded enrichments, 0 verified safety passes, 0 model calls, 0 orders. Of the 95 records, 55 reported top-ten address concentration above 25% and 40 had HTTP errors and unknown concentration. 89 expected enrichments had no recorded result; v0.4 discarded early pool-detail failures by reusing the discovery event ID. Twelve completed cycles showed a top-pool HTTP 429. Counts describe observations, not independent samples. No evidence of profitability or confirmed market-paper execution was obtained.

## Design priorities

- Preserve hard safety controls; never lower them simply to generate activity. Capture rejected, unavailable and not-attempted checks separately and retain point-in-time evidence.
- Keep independent strategy experiments on separate virtual wallets; preserve old wallet histories. A one-hour price-change signal is only a hypothesis. Experimental pullbacks require distinct short and longer momentum evidence. Compare on matched chronological data, not selective screenshots.
- Treat a model as an optional bounded reviewer, not a source of verified on-chain facts. Shadow reviews are diagnostic-only and cannot approve a rejected trade. API fees are external and separate from paper performance.
- Test risk alternatives (fixed profit cap vs equity-peak drawdown, consecutive net-loss cooldown) with conservative simulated net liquidation value. Retain the daily loss limit and continue risk exits during cooldown. Do not equate paper results with real returns.

Primary references: [Solana token accounts](https://solana.com/developers/docs/rpc/http/gettokenlargestaccounts), [CoinGecko rate limits](https://docs.coingecko.com/docs/errors-and-rate-limits), [Jupiter pricing limitations](https://developers.jup.ag/docs/price), [USENIX memecoin market manipulation study](https://www.usenix.org/conference/usenixsecurity26/presentation/mongardini).

Before drawing performance conclusions, collect sufficient completed paper positions over disjoint time windows and compare cost-adjusted expectancy, drawdown, coverage, quote age and sensitivity to execution costs. Keep all failed attempts in the denominator. The scanner is sampled polling, not comprehensive realtime order-book coverage.
