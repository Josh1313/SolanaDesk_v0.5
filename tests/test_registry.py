import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from desk.core import STRATEGIES
from desk.parallel import RULES
from research import register


class RegistryTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.file = self.root / 'comparisons.json'
        self.file.write_bytes(register.CATALOG.read_bytes())
        self.enterContext(patch.object(register, 'CATALOG', self.file))
        self.branch = self.enterContext(patch('research.register.subprocess.check_output',
                                              return_value='research/registry\n'))

    def journal(self, name, ids, mode='paper', version='test'):
        with closing(sqlite3.connect(self.root / f'{name}.sqlite')) as db, db:
            db.execute('CREATE TABLE state (id INTEGER, body TEXT)')
            db.execute('CREATE TABLE logs (agent TEXT, message TEXT, correlation TEXT)')
            state = {'mode': mode, 'config': {'strategy': name, 'version': version}}
            db.execute('INSERT INTO state VALUES(1,?)', (json.dumps(state),))
            db.executemany("INSERT INTO logs VALUES('SCOUT',?,?)",
                           [(register.MARKER, scan) for scan in ids])
            db.execute("INSERT INTO logs VALUES('SCOUT','started','incomplete')")

    def test_registered_rules_match_application(self):
        self.assertEqual(tuple(register.STRATEGIES), RULES)
        self.assertEqual(set(STRATEGIES), {*RULES, 'momentum', 'pullback'})

    def test_count_requires_same_scan_and_ignores_duplicates(self):
        self.journal('adaptive', ['a', 'b', 'b', 'c', '', None])
        self.journal('trend', ['a', 'b', 'd', 'e', '', None])
        self.journal('recovery', ['a', 'b', 'c', 'e', '', None])
        self.assertEqual(register.count_shared(self.root), 2)
        self.assertEqual(register.count_shared(self.root), 2)

    def test_missing_or_unrelated_journals(self):
        with self.assertRaises(sqlite3.OperationalError):
            register.count_shared(self.root)
        self.assertFalse(list(self.root.glob('*.sqlite')))
        for name in RULES:
            self.journal(name, [name])
        with self.assertRaisesRegex(ValueError, 'No common'):
            register.count_shared(self.root)

    def test_mixed_settings_and_modes_refused(self):
        self.journal('adaptive', ['one'])
        self.journal('trend', ['one'], version='different')
        with self.assertRaisesRegex(ValueError, 'settings differ'):
            register.count_shared(self.root)
        with closing(sqlite3.connect(self.root / 'adaptive.sqlite')) as db, db:
            db.execute("UPDATE state SET body = '{}'")
        with self.assertRaisesRegex(ValueError, 'original'):
            register.count_shared(self.root)

    def test_monotonic_and_idempotent_catalog_with_no_raw_data(self):
        old = json.loads(self.file.read_text())['C001']['shared_completed_scans'] or 0
        self.assertTrue(register.record(old + 2))
        self.assertEqual(json.loads(self.file.read_text()), {
            'C001': {'strategies': ['S003', 'S004', 'S005'], 'shared_completed_scans': old + 2}})
        self.assertFalse(register.record(old + 2))
        with self.assertRaisesRegex(ValueError, 'decreasing'):
            register.record(old + 1)

    def test_other_branches_and_extra_fields_refused(self):
        self.branch.return_value = 'main'
        with self.assertRaisesRegex(ValueError, 'dedicated'):
            register.record(200)
        self.branch.return_value = register.BRANCH
        body = json.loads(self.file.read_text())
        body['extra'] = 'unexpected'
        self.file.write_text(json.dumps(body))
        with self.assertRaisesRegex(ValueError, 'structure'):
            register.record(9999999)
