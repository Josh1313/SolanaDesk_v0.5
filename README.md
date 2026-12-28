> **Rama de investigación** · [Catálogo de estrategias, versiones, ramas y comparaciones](research/README.md). Para ejecutar el motor usa la rama de desarrollo aprobada.

# Solana Autonomous Desk v0.5

**Interactive market-paper research workstation with an optional read-only Phantom monitor.** Every order and position in the desk is simulated. Live data does not mean live execution. No current strategy has demonstrated a profitable edge. MoneyFramework and previous desk releases remain separate.

## Compare three strategies on current public data

Open **Start.cmd** on Windows and click **Compare 3 strategies** on the dashboard. Stop any running engine first. Select a strategy card to inspect its chart, positions, orders, risk and logs. The shared screen shows how many candidates passed and lists overlapping rejection reasons. Pause and resume apply to all three portfolios. Click **Stop all three**, then **Back to wallets** to return to the original wallet. Switching into comparison clears a loaded model key.

The dashboard reuses the comparison journals in `%LOCALAPPDATA%\SolanaAutonomousDesk\parallel` and updates `latest.json` after each scan. Close any old console runner before starting. On Linux, launch the browser app using the development instructions below and use the same dashboard button. For automated collection, the optional terminal command is `python -m desk.parallel --root data/parallel --cycles 0` (omit `--cycles 0` for one scan).

`latest.json` is an optional export. If Windows denies replacement, the writer retries three times over 350 ms. If export still fails, the last published file stays in place, the dashboard shows a warning and the engine retries publication with the next scan. The dashboard and **Download diagnostics** use the in-memory summary. See `parallel/logs/logger.txt` for the exception type and OS error code. Monitoring tools should read and close the file promptly and check the dashboard's cycle time or SQLite progress before diagnosing a stalled engine. A journal failure still stops the engine.

The runner obtains the ECB reference on first startup and freezes it in `settings.json`. Each strategy starts with its own EUR 200 simulated balance (override with `--capital` on first startup). The runner needs www.ecb.europa.eu, api.geckoterminal.com, api.mainnet-beta.solana.com and api.jup.ag. It never substitutes generated observations. No wallet, signer or model key is needed.

One Adaptive discovery scan covers both entry branches. Each ledger checks its own risk, quote costs and signal. Held tokens use separate exit probes by pool and quantity, shared only for identical holdings. A ledger skips fresh entry candidates for mints it held at scan start. All three journal files persist independently. Allow 60 seconds between completed scans. Ctrl+C stops monitoring and leaves simulated positions open. Relaunch with the same directory to resume, or use a fresh directory for a new experiment. Check the timestamp before reading the last report after an interruption.

Read `discovered`, `eligible_for_checks`, `enriched`, `provider_errors` and `quoted` as entry scan counts. Expectancy is realized net EUR per closed position and stays null until the first close. A successful discovery request does not guarantee working quotes. Net EUR includes marked open positions and is unavailable for stale holdings. Fees and slippage are cumulative, and drawdown is a fraction. Compare against cash over identical dates including outages. Don't pool the three balances as one account.

To compare all five rules offline using an existing chronological market export and its original configuration:

```sh
.venv/bin/python -m desk.compare --input observations.jsonl --config config.json
```

The replay rejects synthetic and discovery-only inputs. It cannot authenticate file provenance or recreate missing quotes. The original scanner selected which tokens to enrich and which positions to refresh. Treat results as diagnostics. Reserve separate, later time windows for validation with unchanged settings, stress higher fees and slippage, and check drawdowns, sample counts and stale positions before drawing conclusions. There is no live execution switch.

## Start in Windows (one launcher)

1. Extract the complete ZIP into a **new folder**. Do not copy it over your existing installation.
2. Double-click **Start.cmd**. Python 3.11+ is required; if missing, install it from https://www.python.org/downloads/windows/ and reopen Start.cmd. No terminal commands are needed for ordinary use.
3. The application opens in your browser and uses a stable local wallet-history folder independent of the extracted release. If port 8765 is occupied, it tries through 8774; the launcher prints the address. Keep the launcher window and computer awake while running the engine.
4. Click **+ New demo wallet**. Keep the default EUR 200 and Market Paper mode. Choose Adaptive, Confirmed trend or Dip recovery and select daily profit protection and the optional cooldown. Use the deterministic baseline first, or optionally select OpenAI/DeepSeek. Press Create demo wallet.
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

The new Market Paper dialog defaults to **Adaptive**. Existing journals keep their original rules, and the original API and configuration fallback remains Momentum. The three experiments use the provider's 6-hour, 1-hour and 5-minute percentage changes. To avoid counting one spike three times, divide the longer gross return by the shorter gross return and subtract one. This approximates successive 5-hour, 55-minute and 5-minute returns when all three observations share an endpoint. Rounded or asynchronous provider data can distort these estimates.

- **Confirmed trend** requires +2% to +40% over the first five hours, +1% to +10% over the next 55 minutes, then +0.5% to +4% in the final five minutes. It can fail on a sharp reversal.
- **Dip recovery** uses the same first and last windows with a −8% to −2% middle interval. The full hour must still be negative and the six hours positive. A short bounce can precede further declines.
- **Adaptive** evaluates trend for nonnegative hourly changes and recovery for negative ones. Missing data, an invalid return or a failed confirmation means no entry. The buy reason records which branch passed.
- All three reject a projected immediate round-trip loss above half the configured stop distance (4% at the default stop). This uses the allocated amount, current two-sided route estimates and simulated fees before model review. Small allocations can fail from fixed costs alone.
- Legacy Momentum (+1% to +20% hourly) and Pullback (−10% to −2% hourly with positive six-hour and five-minute changes) remain comparison baselines.

These thresholds are experimental choices. The [crypto momentum literature](https://www.nber.org/papers/w24877) and [research on momentum and reversal](https://www.sciencedirect.com/science/article/pii/S1057521921002349) motivate the hypotheses. Neither validates these intraday Solana pool rules.

- Common numeric gates: USD 40,000 hourly volume and USD 20,000 liquidity. Security and quote gates remain on for both strategies: revoked mint/freeze authorities, acceptable top-10 reported holder concentration, pool-specific locked-liquidity evidence, transferability/token program supported, available fresh route and sell-side evidence. Track unknown evidence separately from failure. Reported holders do not prove beneficial ownership and locks do not prove irrevocability.
- Fixed common risk controls: 10% maximum allocated per position; 30% aggregate entry exposure; −8% price stop; per-position trailing activation +15%, distance 10%; −3% daily net-equity loss lock. They are distinct from the user-selectable daily profit protection.
- Profit protection modes: fixed +25% daily net-equity cap (old baseline), account-level 5% drawdown from daily net-liquidation high-water mark, or disabled. Disabling profit protection does **not** disable daily loss protection or other gates. A high-water mark can trigger before a profit is earned; stale estimates do not establish a fresh high-water mark. Loss/profit locks do not guarantee execution at the displayed value.
- Optional cooldown: after three consecutive net losing closes, pause new entries for at least three hours. Risk exits continue. Cooldown state is separate from strategy and daily locks. A clock rollover is not permission to bypass it.

### Model setup and shadow diagnostic

Provider keys are held only in local process memory, never saved to a wallet journal or returned to the frontend. A configured model reviews only eligible candidates and may veto a simulated entry; it cannot bypass numerical, safety, route or risk gates. Optional **Shadow Analyst** independently samples diagnostic observations; it cannot approve, modify or submit any order and is off unless explicitly enabled. Its calls share the provider's per-day limit (maximum 3 shadow requests, capacity reserved for eligible reviews). Provider tests, eligible reviews and shadow reviews are shown separately. Costs are external to virtual P&L. Use provider billing controls.

### Reading the funnel

Scout polls GeckoTerminal's bounded public new, trending and top Solana pool lists, retaining Raydium/Pump venues and deduplicating candidates. It is not a continuous websocket or exhaustive token universe. The dashboard distinguishes discoveries, distinct tokens, numeric passes, enrichment attempts, security and quote passes, paper buys/sells and model calls. Counts from different periods can include repeated observations and different stages. Missing data, provider errors or not-yet-attempted checks do not qualify a token. Low numeric eligibility means the strategy has not reached downstream checks; it is not evidence that the whole market is safe or unsafe.

Download diagnostics in the funnel panel saves a local JSON summary for analysis. The report does not contain provider keys or Phantom balances.

## Resuming a comparison and diagnosing inactivity

On Windows, ordinary **Start.cmd** prefers a standard Chrome installation and otherwise uses the default browser. It opens the dashboard with the engine stopped. For an explicitly authorized restart of an existing comparison use `Start.cmd resume`. This starts all three paper portfolios with entries enabled, requires the original settings and compatible journals, and uses port 8765 only. An operator pause is in memory, so do not use this command to restart a paused session. The command suppresses browser launch. Reload the existing tab at the printed address in the Chrome profile with Phantom to renew the local session. The equivalent Python flags are `--resume-comparison --no-browser`.

The resumed dashboard attempts a read-only Phantom connection once per page load using `onlyIfTrusted`. A locked or untrusted provider cannot prevent scans. **Disconnect / clear** or switching to a public address disables automatic reconnection in that browser profile until a manual connection succeeds. Only a skip preference is stored. The user must handle any extension prompt.

**Eligibility funnel** separates single-rule rejections from overlapping failures and counts distinct tokens passing the first screen. For an independent read-only audit while the engine runs, use `.\.venv\Scripts\python.exe -B -m desk.audit --scans 100` on Windows. Elsewhere supply `--journal /path/to/parallel/adaptive.sqlite`. It reads up to 500 requested completed shared scans in one snapshot, excluding in-progress scans and held-position refreshes. It counts entry evidence recorded by Adaptive only. Empty polls without a completion marker are outside this sample. A single blocker measures the first screen only and makes no prediction about subsequent checks or profitability. No network request, new wallet or trade is made by the audit. See [Jarvis operating instructions](JARVIS.md) for supervision and approval checks.

## Phantom wallet monitor (optional, strictly read-only)

Use the official Phantom extension (https://phantom.com/) in the same browser as the app. Click Connect Phantom and approve only the public-key connection. If asked to sign a message or approve a transaction, cancel; no such action is required. Alternatively paste your own Solana public address under Watch address. Never enter private keys, passwords or recovery words. The public address goes to Solana RPC for finalized SOL and nonzero SPL Token/Token-2022 balance reads. It is kept in the browser session, not in your simulated journal or sent to the model. Disconnect clears it. Balances refresh every 60 seconds while the page is open; failures appear as unavailable/stale values. Nominal balances are not valuations. Phantom holdings never fund the demo account, affect sizing, or enter model prompts.

## Research limitations

The executor uses simulated costs and quote-only route evidence. Prices, slippage, liquidity and outages can overshoot stops. Actual on-chain fees, latency, MEV, manipulation and other risks are incompletely modeled. EUR accounting uses frozen reference FX at creation (Practice uses fictional FX); USDC values are approximated as USD. Stops are not guaranteed loss limits. Broader discovery does not guarantee any candidate clears all hard gates. Do not relax safeguards solely to obtain more activity, or treat Practice and single-night outcomes as validation. Expectancy is average net P&L per closed simulated position; profit factor is gross positive P&L divided by absolute gross negative P&L (undefined without losses). Both display the sample size and are diagnostic only. Fair model comparisons require replaying the **same recorded candidate stream** in separate experiments and assessing net return, fees, drawdown, expectancy per closed trade, data availability, and robustness to higher costs over independent time windows.

See SETUP.md for detailed browser workflow and VALIDATION.md for actual test results and outstanding checks.

## Development and engine recovery

From the repository root with Python 3.11+ on Linux, run:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests
.venv/bin/python -m desk.app --no-browser --root /workspace/solanadesk-wallets
```

Replace the cloud wallet path with a writable directory outside your checkout on other machines. Use Practice for an offline check.

On Windows, run `.\.venv\Scripts\python.exe -m unittest discover -s tests -v` from the repository root in PowerShell. Tests use temporary journals. Close SQLite readers explicitly after each query group, even after a failed wallet open. A connection's transaction context alone does not close it, and Windows may block cleanup while the database or its WAL files are still open.

The local controller in `desk/app.py` feeds observations to the SQLite-backed simulator in `desk/core.py`. Market Paper checks the candidate and all open positions for freshness again after model review. When a portfolio lock triggers sales, each asset uses its own price and route checks. The sales share the triggering observation's timestamp and event ID for attribution in `desk/diagnostics.py`. Existing trades retain their original timestamps.

If all discovery feeds are unavailable, the engine retries after 60 seconds. An unexpected worker failure stops monitoring and shows **ERROR**. Open simulated positions can remain open. Check `logs/logger.txt` under the wallet root (or the launcher console if the file is unwritable) for UTC time, exception type and stack locations. The log omits exception messages and local variables. Check the journal and resolve the error before restarting. Wallet events remain in each wallet's SQLite journal. Before upgrading or reverting, stop the app and back up the entire wallet folder. Restore a matching backup separately if needed.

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
