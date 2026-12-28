"""Run three independent paper journals against one real Solana discovery feed."""
import argparse
import json
import sys
import time
from contextlib import ExitStack
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path

from .app import log_engine_failure
from .core import Config, Desk
from .fx import reference
from .locking import acquire
from .market import MarketUnavailable, enrich, paper_cycle

RULES = ('adaptive', 'trend', 'recovery')


def scan(desks: dict[str, Desk]) -> dict:
    """Adaptive covers both entry branches. Exit probes use each actual holding size."""
    held = {name: set(d.s['positions']) for name, d in desks.items()}
    quotes = {}
    for name, desk in desks.items():
        for mint in sorted(held[name]):
            position = desk.s['positions'].get(mint)
            if position:
                mark = desk.mark(mint)
                key = (mint, mark.pool, position['qty'])
                quotes.setdefault(key, []).append((desk, mark))
    for (mint, _, qty), group in quotes.items():
        active = [(d, t) for d, t in group if mint in d.s['positions']]
        if not active:
            continue
        desk, mark = active[0]
        observation = enrich(mark, desk.c, held_qty=qty)
        for owner, _ in active:
            owner.process(observation)

    counts = dict(discovered=0, eligible_for_checks=0, enriched=0, provider_errors=0, quoted=0)
    for observation in paper_cycle(desks['adaptive'].c, {}, {}):
        evidence = observation.evidence or {}
        if evidence.get('stage') == 'discovery':
            counts['discovered'] += 1
            counts['eligible_for_checks'] += int(evidence.get('numeric_pass') is True)
            counts['feed_health'] = evidence.get('feed_health', {})
        else:
            counts['enriched'] += 1
            counts['provider_errors'] += int(evidence.get('enrichment_error') is True)
            if evidence.get('quote_status') == 'passed':
                counts['quoted'] += 1
        for name, desk in desks.items():
            # Never overwrite a held mark with a discovery price or reenter this scan.
            if observation.mint not in held[name]:
                desk.process(observation)
    return counts


def settings(root: Path, capital: float | None) -> Config:
    path = root / 'settings.json'
    if path.exists():
        config = Config(**json.loads(path.read_text(encoding='utf-8')))
        if config.llm_provider != 'none' or config.currency != 'EUR' or config.strategy != 'adaptive':
            raise ValueError('Expected deterministic EUR comparison settings')
        if capital is not None and config.initial_cash != capital:
            raise ValueError('Use a new directory to change starting capital')
        return config
    rate, day = reference()
    config = Config(strategy='adaptive', initial_cash=200 if capital is None else capital,
                    currency='EUR', usd_per_unit=rate, fx_date=day, loss_streak_limit=3)
    with path.open('x', encoding='utf-8') as stream:
        json.dump(asdict(config), stream, indent=2)
    return config


def report(desks: dict[str, Desk], counts: dict, status: str) -> dict:
    now = datetime.now(timezone.utc)
    result = dict(time=now.isoformat(), status=status, paper_only=True, **counts,
                  cash_benchmark_eur=desks['adaptive'].c.initial_cash, strategies={})
    for name, desk in desks.items():
        summary = desk.summary()
        stale = desk.valuation_stale(now)
        result['strategies'][name] = dict(
            equity_eur=None if stale else summary['equity'],
            net_eur=None if stale else summary['equity'] - desk.c.initial_cash,
            stale=stale, open=summary['positions'], closed=summary['closed'],
            realized_eur=summary['realized'],
            expectancy_eur=summary['realized'] / summary['closed'] if summary['closed'] else None,
            fees=summary['fees'], slippage=summary['slippage'],
            max_drawdown=summary['max_drawdown'], lock=summary['locked'])
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path('data/parallel'))
    parser.add_argument('--capital', type=float, help='Virtual EUR per strategy on first start (default 200)')
    parser.add_argument('--cycles', type=int, default=1, help='0 runs continuously')
    args = parser.parse_args()
    if args.cycles < 0 or (args.capital is not None and not 1 <= args.capital <= 1_000_000):
        parser.error('Invalid cycle count or capital')
    root = args.root
    root.mkdir(parents=True, exist_ok=True)
    try:
        with ExitStack() as stack:
            stack.enter_context(acquire(root / 'comparison'))
            config = settings(root, args.capital)
            desks = {}
            for name in RULES:
                path = root / f'{name}.sqlite'
                stack.enter_context(acquire(path))
                desk = Desk(path, replace(config, strategy=name), mode='paper')
                stack.callback(desk.db.close)
                desks[name] = desk
            cycle = 0
            while True:
                try:
                    counts = scan(desks)
                    status = 'ok' if counts['discovered'] else 'no target pools'
                except MarketUnavailable as exc:
                    counts = dict(feed_health=exc.health)
                    status = 'market unavailable'
                output = json.dumps(report(desks, counts, status), allow_nan=False, indent=2)
                temp = root / 'latest.json.tmp'
                temp.write_text(output, encoding='utf-8')
                temp.replace(root / 'latest.json')
                print(output, flush=True)
                cycle += 1
                if cycle == args.cycles:
                    return 0 if status == 'ok' else 2
                time.sleep(60)
    except KeyboardInterrupt:
        print('Monitoring stopped. Paper positions remain in their journals.', file=sys.stderr)
        return 130
    except Exception as exc:
        log_engine_failure(root, exc)
        print(f'Comparison stopped ({type(exc).__name__}). Check settings, ECB access and logs/logger.txt.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
