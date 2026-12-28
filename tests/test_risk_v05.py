import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from dataclasses import replace

from desk.core import Config, Desk, Tick, Risk, numeric_failures, Filter


START=datetime(2026,1,1,22,55,tzinfo=timezone.utc)


def tick(n,mint='A',price=1,momentum=5,seconds=None,**kw):
    t=Tick(str(n),(START+timedelta(seconds=n*10 if seconds is None else seconds)).isoformat(),mint,mint,
           'test',price,1e7,1e6,momentum,True,True,True,.10,True,'synthetic',True)
    return replace(t,**kw)


class RiskV05Test(unittest.TestCase):
    def test_config_contract(self):
        self.assertEqual(Config().profit_lock,.25)
        self.assertIsNone(Risk.threshold(1300,1000,Config(profit_lock=None)))
        self.assertIsNone(Risk.threshold(1300,1000,Config(profit_lock=0)))
        self.assertEqual(Risk.threshold(970,1000,Config(profit_lock=0)), 'DAILY_LOSS_LIMIT')
        self.assertEqual(Risk.threshold(1140,1000,Config(profit_lock=0,hwm_drawdown=.05),1200),'HWM_DRAWDOWN_LIMIT')
        for kwargs in ({'strategy':'breakout'},{'profit_lock':-1},{'hwm_drawdown':1},{'cooldown_seconds':60},{'loss_streak_limit':1.5}):
            with self.assertRaises(ValueError): Config(**kwargs)

    def test_uncapped_growth_then_hwm_lock(self):
        d=Desk(':memory:',Config(profit_lock=0,hwm_drawdown=.05))
        self.addCleanup(d.db.close)
        d.process(tick(1))
        d.process(tick(2,price=4,momentum=0))
        self.assertGreater(d.equity(),1250)
        self.assertIsNone(d.s['lock'])
        peak=d.s['day_hwm']
        d.process(tick(3,price=3.3,momentum=0))
        self.assertEqual(d.s['lock'],'HWM_DRAWDOWN_LIMIT')
        self.assertFalse(d.s['positions'])
        self.assertAlmostEqual(d.s['day_hwm'],peak)
        d.process(tick(4,mint='B'))
        self.assertFalse(d.s['positions'])
        d.process(tick(5,mint='B',seconds=3600))
        self.assertIsNone(d.s['lock'])
        self.assertIn('B',d.s['positions'])
        self.assertGreaterEqual(d.s['peak'],peak)

    def test_stale_price_cannot_set_hwm_or_position_peak(self):
        d=Desk(':memory:',Config(profit_lock=0,hwm_drawdown=.05))
        self.addCleanup(d.db.close)
        d.process(tick(1))
        peak=d.s['day_hwm'];position_peak=d.s['positions']['A']['peak']
        d.process(tick(2,price=10,momentum=0,evidence={'price_fresh':False}))
        self.assertTrue(d.s['equity_stale'])
        self.assertEqual(d.s['day_hwm'],peak)
        self.assertEqual(d.s['positions']['A']['peak'],position_peak)
        d.process(tick(3,price=1.01,momentum=0))
        self.assertFalse(d.s['equity_stale'])
        self.assertIsNone(d.s['lock'])

    def test_cooldown_blocks_entries_not_exits_and_survives_midnight(self):
        c=Config(profit_lock=0,position_fraction=.02,loss_streak_limit=3,cooldown_seconds=10800)
        d=Desk(':memory:',c);self.addCleanup(d.db.close)
        d.process(tick(1,mint='OPEN'))
        for i,mint in enumerate('ABC',2):
            d.process(tick(i*2,mint=mint))
            d.process(tick(i*2+1,mint=mint,price=.90,momentum=0))
        self.assertEqual(d.s['loss_streak'],3)
        deadline=datetime.fromisoformat(d.s['cooldown_until'])
        self.assertGreaterEqual(deadline-(START+timedelta(seconds=90)),timedelta(hours=3))
        d.process(tick(10,mint='NEW'));self.assertNotIn('NEW',d.s['positions'])
        d.process(tick(11,mint='OPEN',price=.90,momentum=0))
        self.assertNotIn('OPEN',d.s['positions'])
        self.assertEqual(d.s['loss_streak'],4)
        deadline=d.s['cooldown_until']
        d.process(tick(12,mint='MIDNIGHT',seconds=301))
        self.assertEqual(d.s['cooldown_until'],deadline)
        self.assertNotIn('MIDNIGHT',d.s['positions'])
        d.process(tick(13,mint='AFTER',seconds=11000))
        self.assertIn('AFTER',d.s['positions'])
        self.assertIsNone(d.s['cooldown_until'])
        self.assertEqual(d.s['loss_streak'],0)

    def test_restart_migration_and_cooldown(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'risk.db'
            c=Config(position_fraction=.02,profit_lock=0,loss_streak_limit=3)
            d=Desk(p,c)
            for i,m in enumerate('ABC',1):
                d.process(tick(i*2,mint=m));d.process(tick(i*2+1,mint=m,price=.9,momentum=0))
            deadline=d.s['cooldown_until'];d.db.close()
            d=Desk(p,c)
            self.assertEqual(d.s['cooldown_until'],deadline)
            self.assertEqual(d.s['loss_streak'],3)
            d.process(tick(8,mint='NEW',seconds=400));self.assertFalse(d.s['positions'])
            d.db.close()
            p2=Path(tmp)/'legacy.db'
            d=Desk(p2)
            with d.db:
                old=json.loads(json.dumps(d.s))
                for key in ('strategy','hwm_drawdown','loss_streak_limit','cooldown_seconds'): old['config'].pop(key)
                for key in ('day_hwm','loss_streak','cooldown_until','equity_stale'): old.pop(key)
                d.db.execute('UPDATE state SET body=? WHERE id=1',(json.dumps(old),))
                d.db.execute('DROP TABLE model_calls')
                d.db.execute('CREATE TABLE model_calls (id INTEGER PRIMARY KEY,day TEXT NOT NULL,time TEXT NOT NULL,correlation TEXT NOT NULL,decision TEXT NOT NULL)')
                d.db.execute("INSERT INTO model_calls(day,time,correlation,decision) VALUES('2026-01-01','t','c','ALLOW')")
            d.db.close()
            d=Desk(p2)
            self.assertEqual(d.s['config']['strategy'],'momentum')
            self.assertEqual(d.s['day_hwm'],1000)
            row=d.db.execute('SELECT kind,detail FROM model_calls').fetchone()
            self.assertEqual(row['kind'],'eligible');self.assertIsNone(row['detail'])
            d.db.close()

    def test_pullback_requires_features_and_safety(self):
        c=Config(strategy='pullback')
        self.assertTrue(numeric_failures(tick(1,momentum=-4),c))
        signal=tick(2,momentum=-4,momentum_h6=12,momentum_m5=1)
        self.assertFalse(numeric_failures(signal,c))
        self.assertFalse(Filter.reasons(signal,c))
        self.assertIn('unknown: holder concentration (unverified)',Filter.reasons(replace(signal,holder_fraction=None),c))
        self.assertIn('failed: holder concentration above limit',Filter.reasons(replace(signal,holder_fraction=.5),c))
        d=Desk(':memory:',c);self.addCleanup(d.db.close)
        d.process(replace(signal,lp_protected=False))
        self.assertFalse(d.s['positions'])
        self.assertEqual(d.db.execute("SELECT COUNT(*) FROM logs WHERE agent='ANALYST'").fetchone()[0],0)
        d.process(replace(signal,event_id='3',time=tick(3).time))
        self.assertIn('A',d.s['positions'])


if __name__=='__main__': unittest.main()
