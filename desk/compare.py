"""Offline, matched replay of one chronological Tick stream across strategies."""
import argparse
import json
from collections.abc import Iterable
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from .core import STRATEGIES, Config, Desk, Tick

DISCOVERY = 'GeckoTerminal/public-discovery'
MARKET = 'GeckoTerminal/market-paper-v2'


def market_tick(desk: Desk, tick: Tick) -> Tick | None:
    """Never substitute discovery prices or another pool for the held route."""
    position = desk.s['positions'].get(tick.mint)
    if tick.source != MARKET or not tick.pool:
        return None
    if position and desk.mark(tick.mint).pool != tick.pool:
        return None
    evidence = tick.evidence or {}
    decimals = evidence.get('token_decimals')
    raw = evidence.get('sell_quote_token_raw')
    proceeds = evidence.get('sell_quote_usdc_raw')
    if not (evidence.get('pool') == tick.pool and evidence.get('price_fresh') is True
            and evidence.get('quote_status') == 'passed'
            and type(decimals) is int and 0 <= decimals <= 12
            and type(raw) is int and raw > 0 and type(proceeds) is int and proceeds > 0):
        return replace(tick, sellable=None)
    if position and raw < int(position['qty'] * 10**decimals):
        return replace(tick, sellable=None)
    if not position:
        amount = evidence.get('quote_input_usdc_raw')
        bought = evidence.get('buy_quote_token_raw')
        if not (evidence.get('kind') == 'entry' and type(amount) is int and amount > 0
                and type(bought) is int and bought == raw
                and proceeds / amount >= 1 - 2 * desk.c.max_entry_slippage):
            return replace(tick, sellable=None)
    return tick


def compare(events: Iterable[Tick], config: Config) -> dict:
    """Feed all journals in one pass. Discard the journals even on invalid input."""
    with TemporaryDirectory() as root, ExitStack() as stack:
        desks = {}
        for strategy in STRATEGIES:
            settings = replace(config, strategy=strategy, llm_provider='none', llm_model='')
            desk = Desk(Path(root) / f'{strategy}.sqlite', settings, mode='replay')
            stack.callback(desk.db.close)
            desks[strategy] = desk

        previous = None
        enriched = 0
        seen = set()
        for index, tick in enumerate(events, 1):
            if previous is not None and tick.dt < previous:
                raise ValueError(f'Event {index} is out of chronological order')
            if tick.event_id in seen:
                raise ValueError(f'Duplicate event ID at event {index}')
            seen.add(tick.event_id)
            previous = tick.dt
            if tick.source == DISCOVERY:
                continue
            if tick.source != MARKET:
                raise ValueError(f'Unsupported market source at event {index}')
            if not (tick.pool and isinstance(tick.evidence, dict)
                    and tick.evidence.get('stage') == 'enrichment'
                    and tick.evidence.get('kind') in ('entry', 'held')):
                raise ValueError(f'Invalid enrichment at event {index}')
            enriched += 1
            for desk in desks.values():
                observation = market_tick(desk, tick)
                if observation is not None:
                    desk.process(observation)

        if not seen:
            raise ValueError('No observations to compare')
        if not enriched:
            raise ValueError('No enriched market observations to compare')
        results = {}
        for strategy, desk in desks.items():
            summary = desk.summary()
            results[strategy] = {
                'net_liquidation': summary['equity'],
                'net_pnl': summary['equity'] - config.initial_cash,
                'closed': summary['closed'], 'open': summary['positions'],
                'stale': desk.valuation_stale(previous),
                'max_drawdown': summary['max_drawdown'],
                'fees': summary['fees'], 'slippage': summary['slippage'],
                'processed': desk.db.execute('SELECT COUNT(*) FROM observations').fetchone()[0],
            }
        return {
            'events': len(seen), 'enriched': enriched, 'currency': config.currency,
            'cash_benchmark': config.initial_cash, 'llm_provider': 'none',
            'strategies': results,
            'limitations': (
                'Simulated estimates only. Open positions are marked, not force-closed. '
                'Stale valuations may be unreliable. Fees and slippage cover executed trades. '
                'Market exports reflect the original '
                'strategy’s selection and quote coverage. Discovery and alternate held pools '
                'cannot supply fills. Missing observations cannot be reconstructed.'
            ),
        }


def read_ticks(path: Path) -> Iterable[Tick]:
    with path.open(encoding='utf-8') as stream:
        for line_number, line in enumerate(stream, 1):
            if line.strip():
                try:
                    yield Tick(**json.loads(line))
                except (TypeError, ValueError) as exc:
                    raise ValueError(f'Invalid Tick on line {line_number}') from exc


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True, help='Recorded market Tick JSON Lines')
    parser.add_argument('--config', type=Path, required=True, help='Original Config JSON, model calls disabled')
    args = parser.parse_args()
    try:
        config = Config(**json.loads(args.config.read_text(encoding='utf-8')))
        report = compare(read_ticks(args.input), config)
        print(json.dumps(report, indent=2, allow_nan=False))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
