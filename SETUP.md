# Interactive setup guide — v0.5

## Simultaneous market comparison

Use **Start.cmd** for both modes. Click **Compare 3 strategies** in the browser with the current engine stopped. Choose a portfolio card for details. Pause and resume affect all portfolios. Choose **Stop all three** and **Back to wallets** to return. Comparison uses the existing parallel journals and clears any loaded provider key. See README.md for storage and network requirements.

## 1. Open the desk

Extract the complete folder and double-click **Start.cmd**. Python 3.11+ is required; the launcher creates a local virtual environment and installs required timezone data if missing. It opens the local browser interface automatically. If that fails, open the exact URL printed in the launcher. Keep the computer awake and the launcher open while monitoring.

Wallet history now lives at `%LOCALAPPDATA%\SolanaAutonomousDesk\wallets` (the launcher prints the exact path), so deleting the extracted program folder does not delete the wallets. To migrate v0.4: completely stop the old engine, back up its `data/wallets` folder, create the stable destination if necessary, and copy only the backed-up wallet subfolders (profiles, journals and any SQLite companion files) into it. Never overwrite or merge wallets with the same ID. If old folders and backups are gone, create a new virtual wallet. Do not copy secrets or the entire old installation over new code.

## 2. Create and configure a demo wallet

Click **+ New demo wallet**:

- Name and virtual EUR capital (default 200 EUR).
- Account mode: Market Paper for current public market data, Practice for a fictional sample. Real Money / LIVE is not implemented.
- Entry strategy: Adaptive selects between Confirmed trend and Dip recovery. You can also run each separately. Legacy Momentum and Pullback remain available. Missing multi-window data blocks the new entries.
- Daily profit protection: fixed +25% cap, 5% trailing drawdown from daily net-liquidation high-water mark, or off. The separate −3% daily loss lock, price stop, position trailing and exposure limits remain on. Equity trailing is not the price-based trailing stop.
- Optional cooldown after three consecutive net losing closes: three hours of no new entries; risk exits continue.
- Analyst provider: deterministic baseline (no key, free) or optional OpenAI/DeepSeek. Practice is deterministic.

Click Create demo wallet. Each wallet has its own local SQLite ledger. Paper settings can edit the trading configuration only while a wallet is stopped, flat and untouched (no recorded observations or orders). Once the experiment has history, create a fresh wallet for another strategy/protection policy. Changing history would break comparability. An eligible stopped/flat wallet may independently change Shadow Analyst opt-in. The app enforces these restrictions on the backend, not just visually.

## 3. Configure an AI model (optional)

Choose the provider and exact enabled model ID when creating a Market Paper wallet. The model must support Chat Completions and JSON-object responses. To compare a different provider/model, create a separate research wallet.

- OpenAI key dashboard: https://platform.openai.com/api-keys
- DeepSeek key dashboard: https://platform.deepseek.com/

The provider may charge for use independently of a ChatGPT subscription or virtual trading P&L. Set a provider billing limit. Select the maximum daily API requests per wallet (default 10); shared request usage distinguishes eligible, shadow, and manual provider tests.

After creating the wallet:

1. In AI analyst setup, enter your **model provider's API key** in the masked field. Never enter a wallet private key or recovery phrase.
2. Click Load key. The key stays in local server memory and is not stored or echoed. It is forgotten on wallet switch, application restart or Forget key (while engine stopped).
3. Optionally click Test model to make a provider request, which may have an API charge. A valid ALLOW or VETO confirms connection and response format, not a profitable trading strategy.
4. Click Start engine. Eligible-model requests occur only when required upstream checks pass. Zero eligible requests is not automatically an AI fault.

**Shadow Analyst** is an explicit opt-in diagnostic. Enable it when creating a provider-configured Market Paper wallet or through accessible Paper settings while stopped and flat. It can review selected rejected/borderline market snapshots without affecting eligibility or orders, and may incur provider charges. It uses no more than 3 daily calls from the shared wallet budget, leaving capacity for eligible reviews; a small daily budget may permit zero shadow calls. Its reviews and connection tests are displayed separately from eligible-model reviews. Shadow verdicts are not trading signals.

## 4. Read the dashboard

- Header: simulated execution, feed freshness and local engine state. Live prices are not live orders.
- Engine controls: Start, Pause entries, Resume entries, Stop engine. Pausing continues open virtual position risk monitoring; stopping does not. Stop with open positions requires confirmation. Closing the application or sleeping the computer stops monitoring.
- Download diagnostics: save the local JSON summary for reviewing the experiment; no Phantom balances or provider credentials.
- Eligibility funnel: choose latest scan, trading day or wallet lifetime. Compare discoveries, distinct tokens, numeric passes, enrichment attempts, security and quote stages, model calls, and simulated orders. Numeric failures, unavailable API responses, holder concentration failures/unknowns and quote-not-reached are different conditions. Counts may repeat across scans. A bounded public scan does not represent every available token.
- Risk guardrails: daily baseline, profit cap or account equity trailing threshold, loss lock, high-water mark, net losing-close streak, cooldown deadline, entry limits and drawdown. A stale net equity estimate does not establish a new high-water mark.
- Open virtual positions: quantity, entry price, cost, last mark and pending/stale exit status.
- Paper orders: simulated cash debits/credits and realized P&L. Expectancy is mean net P&L per closed position; profit factor is gross positive divided by absolute gross negative P&L, and is undefined without losses. Sample size matters. No portfolio metrics come from Phantom.
- Model panel: key loaded/tested status, shared daily usage and separate shadow review history. Connection success is not a trade or strategy outcome.

Try fictional Practice in a separate wallet for an immediate workflow demonstration; it never validates real-market performance. If an interrupted practice run has unresolved fictional positions, create a fresh Practice wallet for another clean run.

## Optional: monitor Phantom from the frontend

Open the app in the browser with the official Phantom extension installed. Click Connect Phantom and approve only public-key sharing. If no extension appears, install it from the official website or use Watch address with your public Solana address. Never enter private keys, passwords or recovery words. It reads public finalized mainnet SOL/token balances and updates every 60 seconds while the page is open. Disconnect clears them. The holdings never fund the demo ledger, affect sizing or enter the model prompt. No signature, transaction or approval to spend is required. If asked for one, cancel.

## Real funds and limitations

The Real Money / LIVE option is visibly locked. The desk does not have a signer or real order endpoint. No test or paper balance unlocks funds. Model review, fictional results and an individual market run do not establish strategy quality. Real orders would still require separate review and the user to personally authorize and submit transactions with their own trusted wallet.

## Troubleshooting

- If Market Paper creation cannot obtain the ECB reference rate, retry when connected. Practice is available offline after setup.
- If no candidates qualify, inspect the numeric/security/route funnel. No order activity is a valid outcome; never bypass checks simply to display trades.
- If model testing or calls fail, inspect the error and shared daily budget. Never paste recovery words or wallet credentials into the model panel.
- If the application opens on another port, use the URL shown in Start.cmd. Close the prior version if desired.
- Keep the PC powered and awake for polling. Ctrl+C in the launcher stops the application.
- Historical wallets opened by Start.cmd are stored locally under `%LOCALAPPDATA%\SolanaAutonomousDesk\wallets`, not the extracted ZIP folder. Back up that folder only while the app is stopped. Keep an untouched copy of old journals before trying newer versions.

No Windows execution was available during development; see VALIDATION.md for verified Linux tests and outstanding checks.
