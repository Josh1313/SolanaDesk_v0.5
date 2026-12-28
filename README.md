# Solana Autonomous Desk v0.5

**Interactive market-paper research workstation with an optional read-only Phantom monitor.** Every order and position in the desk is simulated. Live data does not mean live execution. No current strategy has demonstrated a profitable edge. MoneyFramework and previous desk releases remain separate.

## Start in Windows (one launcher)

1. Extract the complete ZIP into a **new folder**. Do not copy it over your existing installation.
2. Double-click **Start.cmd**. Python 3.11+ is required; if missing, install it from https://www.python.org/downloads/windows/ and reopen Start.cmd. No terminal commands are needed for ordinary use.
3. The application opens in your browser and uses a stable local wallet-history folder independent of the extracted release. If port 8765 is occupied, it tries through 8774; the launcher prints the address. Keep the launcher window and computer awake while running the engine.
4. Click **+ New demo wallet**. Keep the default EUR 200 and Market Paper mode. Choose Momentum or Pullback and select daily profit protection and the optional cooldown. Use the deterministic baseline first, or optionally select OpenAI/DeepSeek. Press Create demo wallet.
5. With an AI provider, enter its API key in AI analyst setup, click Load key, and optionally Test model. No terminal or file edits are needed. A test may cost a provider request; it verifies connectivity/response format, not strategy quality.
6. Click **Start engine**. It polls public Solana market data and records simulated orders only when all required gates pass. Zero eligible candidates can be a valid result. The Eligibility funnel shows which stages have or have not been reached.
7. For a fast fictional demonstration, select **Try fictional practice**, create a separate Practice wallet and Start engine. Practice does not provide real-market evidence.
8. Pause entries leaves open-position risk monitoring on; Resume entries re-enables entries; Stop engine stops monitoring and preserves your ledger. Closing the launcher or putting the PC to sleep also stops monitoring.

## Save or migrate existing research wallets

Start.cmd keeps wallet history outside the extracted release at `%LOCALAPPDATA%\SolanaAutonomousDesk\wallets`; it prints the exact path when starting. Deleting the extracted release will not delete that history. To retain v0.4 wallets, first completely stop the old application and back up its `data/wallets` folder. Copy the backed-up **wallet subfolders** (including each `profile.json` and `journal.sqlite` plus any journal companion files) into the stable location; create the destination folder if necessary. Never overwrite another wallet with the same ID or combine historical journals. Keep an untouched backup. If the old release and backups are already gone, create a new virtual wallet. New releases do not contain personal wallets, API keys, or previous trading data.

A stopped, flat **untouched** wallet can change its strategy/risk configuration in Paper settings. Once observations or orders exist, trading config is pinned to the experiment; create another demo wallet to compare an alternative. An eligible stopped, flat wallet may independently change Shadow Analyst opt-in without rewriting its order history.

## Trading modes and signals

| Mode | Data | Execution |
|---|---|---|
| Market Paper | Current public prices and security/route observations | Simulated orders |
| Practice | Clearly labeled fictional 10-event scenario | Simulated learning examples |
| Real Money / LIVE | Locked / not implemented | No signer, transaction or real order endpoint |

A demo wallet is an internal EUR ledger, not a Solana blockchain wallet or token faucet. The public Phantom balance viewer is completely independent. No automated funded-wallet integration is implemented. No result or test unlocks real-money execution.

### Strategy, protection and cooldown

- Momentum baseline: hourly price change between +1% and +20%. Pullback hypothesis: hour change between −10% and −2%, positive six-hour change and positive five-minute rebound. Missing features block entry. Both are unvalidated hypotheses; compare separately recorded wallets.
- Common numeric gates: USD 40,000 hourly volume and USD 20,000 liquidity. Security and quote gates remain on for both strategies: revoked mint/freeze authorities, acceptable top-10 reported holder concentration, pool-specific locked-liquidity evidence, transferability/token program supported, available fresh route and sell-side evidence. Track unknown evidence separately from failure. Reported holders do not prove beneficial ownership and locks do not prove irrevocability.
- Fixed common risk controls: 10% maximum allocated per position; 30% aggregate entry exposure; −8% price stop; per-position trailing activation +15%, distance 10%; −3% daily net-equity loss lock. They are distinct from the user-selectable daily profit protection.
- Profit protection modes: fixed +25% daily net-equity cap (old baseline), account-level 5% drawdown from daily net-liquidation high-water mark, or disabled. Disabling profit protection does **not** disable daily loss protection or other gates. A high-water mark can trigger before a profit is earned; stale estimates do not establish a fresh high-water mark. Loss/profit locks do not guarantee execution at the displayed value.
- Optional cooldown: after three consecutive net losing closes, pause new entries for at least three hours. Risk exits continue. Cooldown state is separate from strategy and daily locks. A clock rollover is not permission to bypass it.

### Model setup and shadow diagnostic

Provider keys are held only in local process memory, never saved to a wallet journal or returned to the frontend. A configured model reviews only eligible candidates and may veto a simulated entry; it cannot bypass numerical, safety, route or risk gates. Optional **Shadow Analyst** independently samples diagnostic observations; it cannot approve, modify or submit any order and is off unless explicitly enabled. Its calls share the provider's per-day limit (maximum 3 shadow requests, capacity reserved for eligible reviews). Provider tests, eligible reviews and shadow reviews are shown separately. Costs are external to virtual P&L. Use provider billing controls.

### Reading the funnel

Scout polls GeckoTerminal's bounded public new, trending and top Solana pool lists, retaining Raydium/Pump venues and deduplicating candidates. It is not a continuous websocket or exhaustive token universe. The dashboard distinguishes discoveries, distinct tokens, numeric passes, enrichment attempts, security and quote passes, paper buys/sells and model calls. Counts from different periods can include repeated observations and different stages. Missing data, provider errors or not-yet-attempted checks do not qualify a token. Low numeric eligibility means the strategy has not reached downstream checks; it is not evidence that the whole market is safe or unsafe.

Download diagnostics in the funnel panel saves a local JSON summary for analysis. The report does not contain provider keys or Phantom balances.

## Phantom wallet monitor (optional, strictly read-only)

Use the official Phantom extension (https://phantom.com/) in the same browser as the app. Click Connect Phantom and approve only the public-key connection. If asked to sign a message or approve a transaction, cancel; no such action is required. Alternatively paste your own Solana public address under Watch address. Never enter private keys, passwords or recovery words. The public address goes to Solana RPC for finalized SOL and nonzero SPL Token/Token-2022 balance reads. It is kept in the browser session, not in your simulated journal or sent to the model. Disconnect clears it. Balances refresh every 60 seconds while the page is open; failures appear as unavailable/stale values. Nominal balances are not valuations. Phantom holdings never fund the demo account, affect sizing, or enter model prompts.

## Research limitations

The executor uses simulated costs and quote-only route evidence. Prices, slippage, liquidity and outages can overshoot stops. Actual on-chain fees, latency, MEV, manipulation and other risks are incompletely modeled. EUR accounting uses frozen reference FX at creation (Practice uses fictional FX); USDC values are approximated as USD. Stops are not guaranteed loss limits. Broader discovery does not guarantee any candidate clears all hard gates. Do not relax safeguards solely to obtain more activity, or treat Practice and single-night outcomes as validation. Expectancy is average net P&L per closed simulated position; profit factor is gross positive P&L divided by absolute gross negative P&L (undefined without losses). Both display the sample size and are diagnostic only. Fair model comparisons require replaying the **same recorded candidate stream** in separate experiments and assessing net return, fees, drawdown, expectancy per closed trade, data availability, and robustness to higher costs over independent time windows.

See SETUP.md for detailed browser workflow and VALIDATION.md for actual test results and outstanding checks.

## References

- GeckoTerminal: https://api.geckoterminal.com/docs/index.html
- Solana account verification: https://solana.com/developers/docs/rpc/http/getaccountinfo
- CoinGecko security/LP data: https://docs.coingecko.com/changelog
- Jupiter no-taker market route quote: https://developers.jup.ag/docs/api-reference/swap/order
- ECB: https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html
- OpenAI: https://developers.openai.com/api/docs/quickstart
- DeepSeek: https://api-docs.deepseek.com/api/create-chat-completion/
- Phantom public-key connection: https://docs.phantom.com/solana/establishing-a-connection
- Solana public balances: https://solana.com/developers/docs/rpc/http/getbalance and https://solana.com/developers/docs/rpc/http/gettokenaccountsbyowner
