"""Contract tests only. No market performance claims."""
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from desk.core import Config, Desk, Tick, numeric_failures
from desk.parallel import RULES, scan, settings


class ParallelTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = Config(initial_cash=200, strategy='adaptive')
        evidence = dict(quote_input_usdc_raw=20000000, buy_quote_token_raw=20000000,
                        sell_quote_usdc_raw=19900000, sell_quote_token_raw=20000000,
                        token_decimals=6, quote_status='passed', stage='enrichment')
        self.tick = Tick('entry', datetime.now(timezone.utc).isoformat(), 'mint', 'test',
                         'raydium', 1, 500000, 60000, 5, True, True, True, .15, True,
                         'GeckoTerminal/market-paper-v2', True, 'pool', evidence,
                         momentum_m5=1, momentum_h6=12)

    def desks(self, config):
        result = {}
        for name in RULES:
            desk = Desk(self.root / name, replace(config, strategy=name), 'paper')
            self.addCleanup(desk.db.close)
            result[name] = desk
        return result

    def test_one_scan_two_rules_and_shared_exit(self):
        desks = self.desks(self.config)
        dip = replace(self.tick, event_id='dip', mint='other', pool='otherpool', momentum_h1=-4)
        with patch('desk.parallel.paper_cycle', return_value=[self.tick, dip]) as feed:
            self.assertEqual(scan(desks)['quoted'], 2)
            feed.assert_called_once()
        self.assertEqual(set(desks['adaptive'].s['positions']), {'mint', 'other'})
        self.assertEqual(set(desks['trend'].s['positions']), {'mint'})
        self.assertEqual(set(desks['recovery'].s['positions']), {'other'})
        def exit_quote(mark, config, held_qty):
            return replace(mark, time=datetime.now(timezone.utc).isoformat(),
                           event_id=mark.mint + str(held_qty), price=.90, momentum_h1=0)
        with patch('desk.parallel.paper_cycle', return_value=[]), patch(
                'desk.parallel.enrich', side_effect=exit_quote) as quote:
            scan(desks)
            self.assertEqual(quote.call_count, 3)  # second allocation differs by equity
        for desk in desks.values():
            self.assertFalse(desk.s['positions'])

    def test_missing_context_spike_and_weak_prior_trend(self):
        for changes in (dict(momentum_h6=None), dict(momentum_m5=True),
                        dict(momentum_m5=5), dict(momentum_h6=5), dict(momentum_h1=-100),
                        dict(momentum_h1=-4, momentum_h6=-1)):
            with self.subTest(changes=changes):
                self.assertTrue(numeric_failures(replace(self.tick, **changes), self.config))

    def test_excess_cost_blocks_entry_before_model(self):
        config = replace(self.config, initial_cash=50, llm_provider='openai', llm_model='test')
        desks = self.desks(config)
        with patch('desk.model.review') as review:
            desks['adaptive'].process(self.tick)
            review.assert_not_called()
        desk = desks['adaptive']
        self.assertFalse(desk.s['positions'])
        self.assertIn('round-trip costs', desk.db.execute('SELECT reason FROM candidates').fetchone()[0])

    def test_missing_fx_never_creates_comparison_settings(self):
        with patch('desk.parallel.reference', side_effect=OSError):
            with self.assertRaises(OSError):
                settings(self.root, None)
        self.assertFalse((self.root / 'settings.json').exists())
