import sqlite3,tempfile,unittest
from unittest.mock import patch
from datetime import datetime,timedelta,timezone
from dataclasses import replace
from pathlib import Path
from desk.core import Desk,Config,Tick,Filter,Executor
from desk.diagnostics import Diagnostics
from desk.web import profile_summary, snapshot
from desk.fixtures import ticks

class TestDesk(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/'test.sqlite'
        self.d=Desk(self.path)
        self.t=datetime(2026,1,1,12,tzinfo=timezone.utc)
    def tearDown(self):
        self.d.db.close();self.tmp.cleanup()
    def tick(self,i,price=1,mint='A',**kw):
        base=Tick(str(i),(self.t+timedelta(seconds=i*10)).isoformat(),mint,mint,'test',price,1e7,1e5,5,True,True,True,.10,True,'synthetic',True)
        return replace(base,**kw)
    def test_profit_lock_restart(self):
        self.d.process(self.tick(1))
        self.d.process(self.tick(2,4,momentum_h1=0))
        self.assertEqual(self.d.s['lock'],'PROFIT_TARGET_REACHED')
        self.assertFalse(self.d.s['positions'])
        self.assertGreater(self.d.equity(),1250)
        self.d.db.close();self.d=Desk(self.path)
        self.d.process(self.tick(3,mint='B'))
        self.assertFalse(self.d.s['positions'])
        self.assertEqual(self.d.s['lock'],'PROFIT_TARGET_REACHED')
        self.t+=timedelta(days=1)
        self.d.process(self.tick(4,mint='C'))
        self.assertIsNone(self.d.s['lock'])
        self.assertIn('C',self.d.s['positions'])
    def test_daily_loss_lock(self):
        self.d.process(self.tick(1))
        self.d.process(self.tick(2,.5,momentum_h1=0))
        self.assertEqual(self.d.s['lock'],'DAILY_LOSS_LIMIT')
        self.assertFalse(self.d.s['positions'])
        self.d.process(self.tick(3,mint='B'))
        self.assertFalse(self.d.s['positions'])
    def test_unknown_rejected(self):
        self.d.process(self.tick(1,lp_protected=None))
        self.assertFalse(self.d.s['positions'])
        self.assertIn('unknown',self.d.db.execute('SELECT reason FROM candidates').fetchone()[0])
    def test_duplicate_and_out_of_order(self):
        t=self.tick(2);self.assertTrue(self.d.process(t))
        self.assertFalse(self.d.process(t));self.assertFalse(self.d.process(self.tick(1)))
        self.assertEqual(self.d.db.execute('SELECT COUNT(*) FROM trades').fetchone()[0],1)
    def test_cash_and_exposure(self):
        for i,k in enumerate('ABCDE',1): self.d.process(self.tick(i,mint=k))
        eq=self.d.equity()
        exposure=sum(p['qty']*self.d.mark(k).price for k,p in self.d.s['positions'].items())
        self.assertLessEqual(exposure,eq*.30+.01)
        self.assertGreaterEqual(self.d.s['cash'],0)
        self.assertAlmostEqual(sum(x['cash'] for x in self.d.db.execute('SELECT cash FROM trades'))+1000,self.d.s['cash'])
    def test_failed_exit_stays_locked(self):
        self.d.process(self.tick(1))
        self.d.process(self.tick(2,4,momentum_h1=0,sellable=False))
        self.assertEqual(self.d.s['lock'],'PROFIT_TARGET_REACHED')
        self.assertIn('A',self.d.s['positions'])
        self.d.process(self.tick(3,mint='B'))
        self.assertNotIn('B',self.d.s['positions'])
        self.d.process(self.tick(4,4,momentum_h1=0))
        self.assertFalse(self.d.s['positions'])
    def test_stale_open_blocks_entry(self):
        self.d.process(self.tick(1))
        self.d.process(self.tick(100,mint='B'))
        self.assertNotIn('B',self.d.s['positions'])
    def test_scan_mode_cannot_open(self):
        self.d.db.close()
        self.path=Path(self.tmp.name)/'scan.sqlite'
        self.d=Desk(self.path,mode='scan')
        self.d.process(self.tick(1))
        self.assertFalse(self.d.s['positions'])
        self.assertEqual(self.d.equity(),1000)
    def test_replay_and_snapshot(self):
        for t in ticks(): self.d.process(t)
        s=self.d.summary();self.assertEqual(s['closed'],3)
        self.assertAlmostEqual(s['cash'],1000+s['realized'])
        self.assertEqual(snapshot(self.path)['trade_totals']['closed'],3)
    def test_trailing_stop(self):
        self.d.process(self.tick(1))
        self.d.process(self.tick(2,1.3,momentum_h1=0))
        self.d.process(self.tick(3,1.15,momentum_h1=0))
        self.assertFalse(self.d.s['positions'])
        self.assertEqual(self.d.db.execute("SELECT reason FROM trades WHERE side='SELL'").fetchone()[0],'TRAILING_STOP')
    def test_config_immutable(self):
        with self.assertRaises(ValueError):Desk(self.path,Config(initial_cash=500))

    def test_journal_connections_close_without_garbage_collection(self):
        # Retain references so even on Linux a leaked handle cannot pass by accident.
        connect = sqlite3.connect
        connections = []

        def capture(*args, **kwargs):
            db = connect(*args, **kwargs)
            connections.append(db)
            self.addCleanup(db.close)
            return db

        with patch.object(sqlite3, 'connect', side_effect=capture):
            snapshot(self.path)
            profile_summary(self.path)
            Diagnostics().collect(self.path, self.d.c, self.d.s)
            with self.assertRaises(ValueError):
                Desk(self.path, Config(initial_cash=500))
        self.assertTrue(connections)
        for db in connections:
            with self.assertRaises(sqlite3.ProgrammingError):
                db.execute('SELECT 1')
        self.assertEqual(self.d.db.execute('SELECT COUNT(*) FROM state').fetchone()[0], 1)
if __name__=='__main__':unittest.main()
