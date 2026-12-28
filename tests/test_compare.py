import unittest
from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch

from desk.compare import DISCOVERY, MARKET, compare
from desk.core import Config, Tick


class ComparisonTest(unittest.TestCase):
    def setUp(self):
        evidence = dict(pool='A', stage='enrichment', kind='entry', price_fresh=True,
                        quote_status='passed', token_decimals=6,
                        buy_quote_token_raw=100000000, quote_input_usdc_raw=100000000,
                        sell_quote_token_raw=100000000, sell_quote_usdc_raw=99000000)
        self.entry = Tick('entry', '2026-01-01T00:00:00Z', 'mint', 'test', 'raydium', 1,
                          500000, 60000, 5, True, True, True, .15, True, MARKET, True, 'A', evidence)
        held = dict(evidence, kind='held')
        del held['buy_quote_token_raw'], held['quote_input_usdc_raw']
        self.drop = replace(self.entry, event_id='drop', price=.9, evidence=held,
                            time=(self.entry.dt + timedelta(minutes=5)).isoformat())

    def test_matched_offline_replay(self):
        config = Config(initial_cash=200, llm_provider='openai', llm_model='unused')
        with patch('desk.model.review') as review:
            report = compare(iter([self.entry, self.drop]), config)
            review.assert_not_called()
        self.assertEqual(report['cash_benchmark'], 200)
        results = report['strategies']
        self.assertEqual(set(results), {'momentum', 'pullback', 'trend', 'recovery', 'adaptive'})
        for row in results.values():
            self.assertEqual(row['processed'], report['events'])
            self.assertAlmostEqual(row['net_liquidation'], row['net_pnl'] + 200)
        self.assertEqual(results['momentum']['closed'], 1)
        self.assertGreater(results['momentum']['fees'], 0)
        self.assertGreater(results['momentum']['max_drawdown'], 0)

    def test_refuse_ambiguous_streams(self):
        first, second = self.entry, self.drop
        for events, message in [
            ([], 'No observations'), ([second, first], 'chronological'),
            ([first, first], 'Duplicate'), ([replace(first, source=DISCOVERY)], 'No enriched'),
            ([first, replace(second, source='synthetic')], 'Unsupported'),
            ([replace(first, source='unknown')], 'Unsupported'),
            ([replace(first, evidence={})], 'Invalid enrichment'),
        ]:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                compare(events, Config())

    def test_entry_needs_matching_two_sided_probe(self):
        for changes in [dict(kind='held'), dict(sell_quote_token_raw=1),
                        dict(buy_quote_token_raw=None), dict(quote_input_usdc_raw=True),
                        dict(sell_quote_usdc_raw=1)]:
            with self.subTest(changes=changes):
                tick = replace(self.entry, evidence=dict(self.entry.evidence, **changes))
                self.assertEqual(compare([tick], Config())['strategies']['momentum']['open'], 0)

    def test_market_exit_requires_matching_quote(self):
        entry, drop = self.entry, self.drop
        for bad in [
            replace(drop, source=DISCOVERY),
            replace(drop, pool='B', evidence=dict(drop.evidence, pool='B')),
            replace(drop, evidence=dict(drop.evidence, sell_quote_token_raw=1)),
        ]:
            row = compare([entry, bad], Config())['strategies']['momentum']
            self.assertEqual((row['closed'], row['open'], row['stale']), (0, 1, True))
        row = compare([entry, drop], Config())['strategies']['momentum']
        self.assertEqual((row['closed'], row['open']), (1, 0))
