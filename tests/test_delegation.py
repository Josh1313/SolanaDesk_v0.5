import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from desk import delegation as link


HEAD = 'a' * 40
REG = 'b' * 40
RECEIPT = f'SD-R2/{HEAD}/{REG}/7'
TASK = '00000000-0000-0000-0000-000000000001'


class DelegationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / 'jarvis' / 'delegation.sqlite'
        self.refs = f'{HEAD}\t{link.DEV}\n{REG}\t{link.REGISTRY}'
        self.c001 = dict(strategies=['S003', 'S004', 'S005'], shared_completed_scans=7)

    def responses(self, count=None):
        if count is not None:
            self.c001['shared_completed_scans'] = count
        return ['https://' + link.REPO + '.git', HEAD, '', self.refs, '',
                json.dumps({'C001': self.c001})]

    def test_check_missing_object_fetches_only_registry_without_moving_refs(self):
        replies = self.responses()
        replies[4:4] = [ValueError('missing'), '']
        with patch.object(link, 'git', side_effect=replies) as git:
            self.assertEqual(link.check(), RECEIPT)
            git.assert_any_call('fetch', '--no-tags', '--no-write-fetch-head', '--refmap=',
                                'origin', link.REGISTRY)
            git.assert_called_with('show', REG + ':research/comparisons.json')

    def test_untrusted_or_dirty_checkout_stops_before_remote_query(self):
        for replies in [['https://example.org'], self.responses()[:2] + [' M README.md']]:
            with patch.object(link, 'git', side_effect=replies):
                with self.assertRaises(ValueError):
                    link.check()

    def test_wrong_tip_or_missing_ref(self):
        for refs in ['', self.refs.replace(HEAD, REG)]:
            with patch.object(link, 'git', side_effect=self.responses()[:3] + [refs]):
                with self.assertRaises(ValueError):
                    link.check()

    def test_invalid_counter_or_strategies(self):
        for count in [-1, True, '7', 1.5]:
            with patch.object(link, 'git', side_effect=self.responses(count)):
                with self.assertRaises(ValueError):
                    link.check()
        self.c001['strategies'].pop()
        with patch.object(link, 'git', side_effect=self.responses(7)):
            with self.assertRaises(ValueError):
                link.check()

    def cli(self, *args):
        output = StringIO()
        with patch.dict(os.environ, LOCALAPPDATA=str(self.root)), patch(
                'sys.argv', ['delegation', *args]), redirect_stdout(output), redirect_stderr(StringIO()):
            link.main()
        return output.getvalue().strip()

    def test_preflight_has_no_ledger_side_effects_and_rechecks_before_reserving(self):
        with patch.object(link, 'git', side_effect=self.responses() + self.responses(8)):
            self.assertEqual(self.cli('check'), RECEIPT)
            with self.assertRaises(SystemExit):
                self.cli('reserve', RECEIPT)
        self.assertEqual(self.cli('status'), 'empty')
        self.assertFalse(list(self.root.iterdir()))

    def test_one_prompt_and_recoverable_id_even_after_restart(self):
        with patch.object(link, 'check', return_value=RECEIPT):
            message = self.cli('reserve', RECEIPT)
            for value in (RECEIPT, 'python-software-engineering', 'crypto-trading-bot-architect'):
                self.assertIn(value, message)
            self.assertNotIn(str(self.root), message)
            self.assertEqual(self.cli('status'), 'reserved ' + RECEIPT)
            with self.assertRaises(SystemExit):
                self.cli('reserve', RECEIPT)
            self.assertEqual(self.cli('sent', TASK), 'sent')
            self.assertEqual(self.cli('status'), f'sent {RECEIPT} {TASK}')
            for args in [('complete', TASK, RECEIPT + '0'), ('complete', TASK[:-1] + '2', RECEIPT)]:
                with self.assertRaises(SystemExit):
                    self.cli(*args)
            self.assertEqual(self.cli('complete', TASK, RECEIPT), 'complete')
            with self.assertRaises(SystemExit):
                self.cli('reserve', RECEIPT)

    def test_concurrent_controls_cannot_both_reserve(self):
        def reserve():
            try:
                link.record(self.path, 'reserve', RECEIPT)
                return True
            except ValueError:
                return False

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(reserve) for _ in range(2)]
            self.assertEqual(sum(f.result() for f in results), 1)

    def test_blocked_task_cannot_be_replayed(self):
        link.record(self.path, 'reserve', RECEIPT)
        with self.assertRaises(ValueError):
            link.record(self.path, 'sent', task='invalid')
        link.record(self.path, 'sent', task=TASK)
        link.record(self.path, 'blocked', task=TASK)
        with self.assertRaises(ValueError):
            link.record(self.path, 'reserve', RECEIPT)
        self.assertEqual(link.record(self.path, 'status'), f'blocked {RECEIPT} {TASK}')
