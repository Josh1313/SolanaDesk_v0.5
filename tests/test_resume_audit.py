import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from desk import app, parallel
from desk.audit import audit
from desk.diagnostics import Funnel


class ResumeTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.portfolios = self.root / 'parallel'
        self.journal = self.portfolios / 'adaptive.sqlite'
        self.enterContext(patch('desk.parallel.reference', return_value=(1.1, 'test')))

    def test_resume_only_reopens_existing_ledgers(self):
        with parallel.portfolios(self.portfolios, 173) as desks:
            desks['trend'].s['cash'] = 162
            with desks['trend'].db:
                desks['trend'].save()
        controller = app.Controller(self.root / 'wallets')
        with patch('desk.parallel.scan', return_value={'discovered': 0}), patch(
                'desk.parallel.reference', side_effect=AssertionError):
            controller.start_comparison(resume_only=True)
            try:
                for _ in range(150):
                    status = controller.status()
                    if status['cycles'] or status['error']:
                        break
                    time.sleep(.01)
                self.assertEqual(status['cycles'], 1, status['error'])
                self.assertTrue(status['resume_monitor'])
                self.assertFalse(status['live_enabled'])
                self.assertEqual(status['comparison']['cash_benchmark_eur'], 173)
                self.assertEqual(controller.select('trend')['data']['state']['cash'], 162)
                self.assertFalse(controller.profiles())
            finally:
                controller.stop_event.set()
                controller.thread.join(3)

    def test_missing_history_is_never_recreated(self):
        with self.assertRaises(FileNotFoundError), parallel.portfolios(self.portfolios, resume_only=True):
            self.fail()
        self.assertFalse(self.portfolios.exists())
        with parallel.portfolios(self.portfolios):
            pass
        missing = self.portfolios / 'recovery.sqlite'
        missing.rename(self.root / 'saved.sqlite')
        with self.assertRaises(sqlite3.OperationalError), patch('desk.parallel.Desk') as desk:
            with parallel.portfolios(self.portfolios, resume_only=True):
                self.fail()
        desk.assert_not_called()
        self.assertFalse(missing.exists())

    def test_resume_refuses_busy_port_and_skips_browser(self):
        with patch('sys.argv', ['desk.app', '--root', str(self.root), '--resume-comparison',
                                '--no-browser']), patch('desk.app.Controller.start_comparison') as start, \
                patch('desk.app.open_dashboard') as browser, patch('desk.app.ThreadingHTTPServer') as server:
            server.side_effect = OSError
            with self.assertRaises(RuntimeError):
                app.main()
            self.assertEqual(server.call_count, 1)
            start.assert_not_called()
            server.side_effect = None
            app.main()
            start.assert_called_once_with(resume_only=True)
            browser.assert_not_called()

    def test_audit_uses_completed_scans_and_separates_overlaps(self):
        with parallel.portfolios(self.portfolios) as desks:
            db = desks['adaptive'].db
            with db:
                for scan in ('old', 'last'):
                    db.execute("INSERT INTO logs(time,agent,message,correlation) VALUES(?, 'SCOUT', "
                               "'Market cycle completed: shared scan', ?)", (scan, scan))
                events = [('old', []), ('last', ['volume']), ('last', ['volume', 'trend']),
                          ('last', []), ('last', []), ('pending', ['volume'])]
                for i, (scan, failures) in enumerate(events):
                    event = dict(mint='private-test-mint', evidence=dict(scan_id=scan, stage='discovery',
                                 numeric_pass=not failures, numeric_failures=failures))
                    db.execute('INSERT INTO observations VALUES(?,?,?)', (str(i), scan, json.dumps(event)))
                for kind in ('entry', 'held'):
                    event = dict(evidence=dict(scan_id='last', stage='enrichment', kind=kind,
                                               security_status='error', enrichment_error=True))
                    db.execute('INSERT INTO observations VALUES(?,?,?)', (kind, 'last', json.dumps(event)))
            before = db.total_changes
            result = audit(self.journal, scans=1)
            self.assertEqual(db.total_changes, before)
            self.assertEqual(result['recorded_security_status'], {'error': 1})
            f = result['funnel']
            self.assertEqual(f['discoveries'], 4)
            self.assertEqual(f['numeric_pass'], 2)
            self.assertEqual(f['unique_numeric_pass_tokens'], 1)
            self.assertEqual(f['numeric_failures'], {'volume': 2, 'trend': 1})
            self.assertEqual(f['only_numeric_failure'], {'volume': 1})
            self.assertEqual(f['multiple_numeric_failures'], 1)
            self.assertNotIn('private-test-mint', json.dumps(result))
            self.assertNotIn('paper_buys', f)

    def test_audit_refuses_absent_or_empty_journal(self):
        with self.assertRaises(sqlite3.OperationalError):
            audit(self.journal)
        self.assertFalse(self.journal.exists())
        with parallel.portfolios(self.portfolios), self.assertRaisesRegex(ValueError, 'No completed'):
            audit(self.journal)

    def test_legacy_reasons_and_unknown_security(self):
        f = Funnel()
        for reason in ('liquidity', 'liquidity; trend', ''):
            f.add(dict(mint='token', evidence=dict(stage='discovery', prefilter=reason)), 'scan', .25)
        f.add(dict(mint_revoked=True, freeze_revoked=True, lp_protected=True, transfer_clear=True,
                   holder_fraction=.15, evidence=dict(stage='enrichment', security_status='unknown')),
              'scan', .25)
        out = f.export()
        self.assertEqual(out['only_numeric_failure'], {'liquidity': 1})
        self.assertEqual(out['missing_numeric_reasons'], 1)
        self.assertEqual(out['multiple_numeric_failures'], 1)
        self.assertEqual(out['security_before_quote_pass'], 0)
