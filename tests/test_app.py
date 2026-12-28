import json,tempfile,time,unittest,threading,socket,sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from http.server import ThreadingHTTPServer
from datetime import datetime,timezone,timedelta
from dataclasses import replace
from zoneinfo import ZoneInfo
from desk.app import Controller,make_handler
from desk.market import MarketUnavailable
from desk.core import Desk,Config,Tick
from desk.model import review as model_review,review_shadow as model_shadow_review

class AppTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.c=Controller(self.temp.name,cycle=lambda *args:iter(()),fx=lambda:(1.1,'test'),training_delay=.002)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        self.port=port;self.root=f'http://127.0.0.1:{port}';self.token='test_csrf'
        self.server=ThreadingHTTPServer(('127.0.0.1',port),make_handler(self.c,self.token,port))
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
    def tearDown(self):
        self.c.stop_event.set()
        if self.c.thread:self.c.thread.join(timeout=3)
        self.server.shutdown();self.server.server_close();self.thread.join()
        self.temp.cleanup()
    def req(self,path,body=None,token=True,origin=None):
        headers={}
        if body is not None:headers['Content-Type']='application/json'
        if token:headers['X-Desk-CSRF']=self.token
        if origin:headers['Origin']=origin
        request=Request(self.root+path,data=None if body is None else json.dumps(body).encode(),headers=headers)
        try:
            with urlopen(request,timeout=5) as r:
                return r.status,r.read().decode()
        except HTTPError as r:return r.code,r.read().decode()
    def data(self,path,body=None):
        code,s=self.req(path,body);self.assertEqual(code,200,s);return json.loads(s)
    def create(self,name='Test',mode='practice',provider='none',model=''):
        return self.data('/api/wallet/create',dict(name=name,mode=mode,capital=50,provider=provider,model=model,daily_calls=10))
    def test_browser_setup_and_practice(self):
        code,html=self.req('/');self.assertEqual(code,200);self.assertIn(self.token,html)
        self.assertIn('Real Money / LIVE',html);self.assertIn('New demo wallet',html)
        self.assertIn('AI analyst setup',html)
        state=self.create();self.assertEqual(state['data']['state']['cash'],50)
        self.data('/api/engine/start',{})
        for _ in range(100):
            if not self.c._active(): break
            time.sleep(.025)
        state=self.data('/api/status')
        self.assertEqual(state['phase'],'PRACTICE COMPLETE')
        self.assertEqual(state['data']['trade_totals']['closed'],3)
        self.assertEqual(len(state['data']['state']['positions']),0)
        self.assertTrue(all('fictional' in t['name'] for t in state['data']['trades']))
        other=self.create('Fresh Market','paper')
        self.assertEqual(other['data']['state']['cash'],50)
        self.assertEqual(other['data']['trade_totals']['closed'],0)
        self.data('/api/wallet/select',{'id':state['selected']['id']})
        self.assertEqual(self.data('/api/status')['data']['trade_totals']['closed'],3)
    def test_unexpected_journal_failure_stops_engine(self):
        self.create('Market', 'paper')
        self.c.cycle = lambda *args: iter([object()])
        with patch.object(Desk, 'process', side_effect=sqlite3.DatabaseError('private detail')):
            self.c.start()
            self.c.thread.join(timeout=1)
        status = self.c.status()
        self.assertEqual(status['phase'], 'ERROR')
        self.assertFalse(status['active'])
        self.assertIsNone(status['next_cycle'])
        log = (Path(self.temp.name)/'logs'/'logger.txt').read_text()
        self.assertIn('DatabaseError', log)
        self.assertIn('Controller._worker', log)
        self.assertNotIn('private detail', log + json.dumps(status))

    def test_feed_outage_keeps_retry_schedule(self):
        self.create('Market', 'paper')
        health = {'new': {'status': 'unavailable'}}
        def outage(*args):
            raise MarketUnavailable(health)
        self.c.cycle = outage
        self.c.start()
        for _ in range(100):
            status = self.c.status()
            if status['next_cycle'] or not status['active']:
                break
            time.sleep(.01)
        self.assertEqual(status['phase'], 'RETRY WAIT')
        self.assertIsNotNone(status['next_cycle'])
        self.assertEqual(status['data']['latest_feed_health'], health)

    def test_new_market_strategies_are_selectable(self):
        for strategy in ('trend', 'recovery', 'adaptive'):
            state = self.data('/api/wallet/create', dict(name=strategy, mode='paper',
                                                         capital=200, strategy=strategy))
            self.assertEqual(state['selected']['config']['strategy'], strategy)
            self.assertFalse(state['active'])

    def test_comparison_controls_and_return_to_original_wallet(self):
        original = self.create('Original', 'paper')['selected']['id']
        with patch('desk.parallel.reference', return_value=(1.1, 'test')), patch(
                'desk.parallel.scan', return_value=dict(discovered=46, eligible_for_checks=0,
                                                       numeric_failures={'insufficient liquidity': 12})):
            self.assertEqual(self.req('/api/comparison/start', {}, token=False)[0], 403)
            self.data('/api/comparison/start', {})
            for _ in range(100):
                status = self.data('/api/status')
                if status['cycles']:
                    break
                time.sleep(.01)
            self.assertEqual(status['comparison']['discovered'], 46)
            self.assertEqual(len(status['wallets']), 3)
            self.assertEqual(self.data('/api/report')['numeric_failures']['insufficient liquidity'], 12)
            self.assertEqual(self.data('/api/wallet/select', {'id':'trend'})['selected']['id'], 'trend')
            self.assertEqual(self.req('/api/wallet/settings', {'strategy':'momentum'})[0], 400)
            self.assertTrue(self.data('/api/engine/pause', {})['paused'])
            self.assertFalse(self.data('/api/engine/resume', {})['paused'])
            self.assertEqual(self.req('/api/comparison/leave', {})[0], 400)
            self.assertEqual(self.req('/api/engine/stop', {})[0], 400)
            self.data('/api/engine/stop', {'ack':True})
            self.c.thread.join(timeout=3)
            state = self.data('/api/comparison/leave', {})
            self.assertEqual(state['selected']['id'], original)
            self.assertEqual(state['data']['observation_count'], 0)

    def test_controls(self):
        self.create('Market','paper');self.data('/api/engine/start',{})
        self.assertTrue(self.data('/api/engine/pause',{})['paused'])
        self.assertFalse(self.data('/api/engine/resume',{})['paused'])
        self.data('/api/engine/stop',{})
        for _ in range(100):
            if not self.c._active(): break
            time.sleep(.025)
        self.assertFalse(self.data('/api/status')['active'])
    def test_secret_and_model_errors(self):
        state=self.create('Model','paper','openai','test-model');ident=state['selected']['id']
        code,_=self.req('/api/engine/start',{});self.assertEqual(code,400)
        fake='test-fake-key-123456'
        state=self.data('/api/model/key',{'key':fake});self.assertTrue(state['model_key_loaded'])
        self.assertNotIn(fake,json.dumps(state))
        self.assertEqual(self.req('/api/report',token=False)[0],403)
        report=self.data('/api/report');self.assertTrue(report['paper_only'])
        self.assertNotIn(fake,json.dumps(report));self.assertIn('funnel',report)
        for p in Path(self.temp.name).rglob('*'):
            if p.is_file():self.assertNotIn(fake.encode(),p.read_bytes())
        with patch('desk.app.review',return_value='ALLOW') as r:
            state=self.data('/api/model/test',{})
            self.assertTrue(state['ok']);self.assertEqual(r.call_args.kwargs['api_key'],fake)
        self.data('/api/wallet/select',{'id':ident})
        self.assertFalse(self.data('/api/status')['model_key_loaded'])
    def test_settings_only_untouched_and_paper_safety_immutable(self):
        state=self.create('Config','paper');ident=state['selected']['id']
        self.assertTrue(state['settings_editable'])
        state=self.data('/api/wallet/settings',{'strategy':'pullback','profit_lock':0,'hwm_drawdown':.05,
                        'loss_streak_limit':3,'cooldown_seconds':10800,'min_volume':0,'max_holder_fraction':.99,'loss_lock':.9})
        c=state['selected']['config']
        self.assertEqual(c['strategy'],'pullback');self.assertEqual(c['profit_lock'],0)
        self.assertEqual(c['hwm_drawdown'],.05);self.assertEqual(c['loss_streak_limit'],3)
        self.assertEqual(c['loss_lock'],.03);self.assertEqual(c['max_holder_fraction'],.25)
        self.assertEqual(c['min_volume'],40000);self.assertEqual(state['data']['state']['config'],c)
        self.assertEqual(self.req('/api/wallet/settings',{'loss_streak_limit':2})[0],400)
        self.assertEqual(self.req('/api/wallet/settings',{'strategy':'live'})[0],400)
        self.data('/api/engine/start',{})
        self.assertEqual(self.req('/api/wallet/settings',{'strategy':'momentum'})[0],400)
        self.data('/api/engine/stop',{})
        for _ in range(100):
            if not self.c._active():break
            time.sleep(.025)
        d=Desk(self.c._db(ident),Config(**c),'paper')
        t=Tick('old-observation',datetime.now(timezone.utc).isoformat(),'mint','mint','raydium',1,1e6,1e5,5,False,True,True,.1,True,'synthetic',True)
        d.process(t);d.db.close()
        self.assertFalse(self.data('/api/status')['settings_editable'])
        self.assertEqual(self.req('/api/wallet/settings',{'strategy':'momentum'})[0],400)
        # Reopening history keeps the original risk/strategy configuration.
        self.assertEqual(self.data('/api/status')['selected']['config']['strategy'],'pullback')

    def test_shadow_opting_in_shared_budget_and_separate_telemetry(self):
        state=self.data('/api/wallet/create',dict(name='Diagnostic',mode='paper',capital=50,provider='deepseek',
                        model='test-model',daily_calls=2,shadow_enabled=True))
        self.assertTrue(state['selected']['shadow_enabled'])
        fake='test-fake-key-123456';self.data('/api/model/key',{'key':fake})
        now=datetime.now(timezone.utc).isoformat();scan='test-scan'
        desc=Tick('d1',now,'mint','mint','raydium',1,1e6,1e5,5,None,None,None,None,None,'GeckoTerminal/public-discovery',None,'pool',
                  {'scan_id':scan,'stage':'discovery','numeric_pass':True,'prefilter':'market discovery only',
                   'scan_summary':{'numeric_candidates':1,'max_enrich':4,'selected_for_enrichment':1}})
        enrich=replace(desc,event_id='e1',time=datetime.now(timezone.utc).isoformat(),
                       source='GeckoTerminal/market-paper-v2',holder_fraction=.40,
                       evidence={'scan_id':scan,'stage':'enrichment','kind':'entry','security_status':'rejected',
                                 'quote_status':'not_reached','enrichment_attempted':True,'scan_summary':{'numeric_candidates':1,'selected_for_enrichment':1}})
        self.c.cycle=lambda *args:iter((desc,enrich))
        with patch('desk.app.review_shadow',return_value=('INSUFFICIENT_EVIDENCE','Top holder exceeds the configured limit.')) as r:
            self.data('/api/engine/start',{})
            for _ in range(100):
                if self.c.cycle_count:break
                time.sleep(.025)
            self.data('/api/engine/stop',{})
            for _ in range(100):
                if not self.c._active():break
                time.sleep(.025)
            self.assertEqual(r.call_count,1)
        state=self.data('/api/status');d=state['data']
        self.assertEqual(d['model_usage']['shadow'],1);self.assertEqual(d['model_usage']['eligible'],0)
        self.assertEqual(d['shadow_reviews'][0]['decision'],'INSUFFICIENT_EVIDENCE')
        self.assertEqual(d['funnel']['cycle']['discoveries'],1)
        self.assertEqual(d['funnel']['cycle']['enrichment_attempted'],1)
        self.assertEqual(d['funnel']['cycle']['holder_limit'],1)
        self.assertEqual(d['funnel']['cycle']['quote_not_reached'],1)
        self.assertEqual(d['funnel']['cycle']['shadow_model_calls'],1)
        self.assertEqual(d['trade_totals']['closed'],0);self.assertEqual(len(d['trades']),0)
        self.assertEqual(d['state']['cash'],50);self.assertFalse(d['state']['positions'])
        with patch('desk.app.review',return_value='ALLOW') as r:
            self.assertTrue(self.data('/api/model/test',{})['ok'])
            self.assertEqual(self.req('/api/model/test',{})[0],400)
            self.assertEqual(r.call_count,1)
        self.assertEqual(self.data('/api/status')['data']['model_usage']['total'],2)
        self.assertFalse(self.data('/api/wallet/settings',{'shadow_enabled':False})['selected']['shadow_enabled'])
        self.assertFalse(self.data('/api/status')['settings_editable'])

    def test_status_during_incomplete_legacy_migration(self):
        state = self.create('Legacy', 'paper')
        path = self.c._db(state['selected']['id'])
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('DROP TABLE model_calls')
            db.execute('CREATE TABLE model_calls (id INTEGER PRIMARY KEY, day TEXT, time TEXT, correlation TEXT, decision TEXT, kind TEXT)')
        self.assertEqual(self.data('/api/status')['data']['shadow_reviews'], [])

    def test_legacy_config_and_telemetry_migration(self):
        state=self.create('Legacy','paper');ident=state['selected']['id']
        profile_path=self.c._path(ident)/'profile.json';p=json.loads(profile_path.read_text())
        for field in ('strategy','hwm_drawdown','loss_streak_limit','cooldown_seconds'):
            p['config'].pop(field)
        p.pop('shadow_enabled');profile_path.write_text(json.dumps(p))
        path=self.c._db(ident)
        with closing(sqlite3.connect(path)) as db, db:
            body=json.loads(db.execute('SELECT body FROM state').fetchone()[0]);body['config']=p['config']
            for field in ('day_hwm','loss_streak','cooldown_until','equity_stale'):body.pop(field)
            db.execute('UPDATE state SET body=?',(json.dumps(body),))
            db.execute('DROP TABLE model_calls')
            db.execute('CREATE TABLE model_calls (id INTEGER PRIMARY KEY,day TEXT NOT NULL,time TEXT NOT NULL,correlation TEXT NOT NULL,decision TEXT NOT NULL)')
            now=datetime.now(timezone.utc)
            day=now.astimezone(ZoneInfo('Europe/Madrid')).date().isoformat()
            db.execute('INSERT INTO model_calls(day,time,correlation,decision) VALUES(?,?,?,?)',(day,now.isoformat(),'legacy','ALLOW'))
        state=self.data('/api/wallet/select',{'id':ident})
        self.assertEqual(state['selected']['config']['strategy'],'momentum')
        self.assertFalse(state['selected']['shadow_enabled'])
        self.assertEqual(state['data']['model_usage']['eligible'],1)
        self.data('/api/engine/start',{});self.data('/api/engine/stop',{})
        for _ in range(100):
            if not self.c._active():break
            time.sleep(.025)
        state=self.data('/api/status')
        self.assertEqual(state['data']['model_usage']['eligible'],1)
        self.assertEqual(state['data']['state']['day_hwm'],50)
        self.assertEqual(state['data']['state']['cash'],50)
    def test_csrf_and_live_disabled(self):
        body=dict(name='Live',mode='live',capital=50,provider='none')
        self.assertEqual(self.req('/api/wallet/create',body,token=False)[0],403)
        self.assertEqual(self.req('/api/wallet/create',body,origin='https://evil.invalid')[0],403)
        self.assertEqual(self.req('/api/wallet/create',body)[0],400)
        self.assertEqual(self.req('/api/order/live',{})[0],404)
        self.assertFalse(self.data('/api/status')['live_enabled'])

class ModelOutputTest(unittest.TestCase):
    def test_selected_hypothesis_numeric_only_and_bounded_shadow(self):
        from unittest.mock import MagicMock
        c=Config(strategy='pullback',llm_provider='deepseek',llm_model='research')
        t=Tick('event',datetime.now(timezone.utc).isoformat(),'MINT-NOT-SENT','NAME-NOT-SENT','raydium',
            1,1e6,1e5,-3,True,True,True,.2,True,'synthetic',True,momentum_m5=2,momentum_h6=12)
        response=MagicMock()
        response.__enter__.return_value.read.return_value=json.dumps({'choices':[{
            'finish_reason':'stop','message':{'content':json.dumps({'decision':'ALLOW'})}}]})
        with patch('desk.model.urlopen',return_value=response) as u:
            self.assertEqual(model_review(t,c,'fake-secret'),'ALLOW')
            body=json.loads(u.call_args.args[0].data)
            sent=json.dumps(body);e=json.loads(body['messages'][1]['content'])
            self.assertEqual(e['strategy'],'pullback');self.assertEqual(e['momentum_h1_percent'],-3)
            self.assertEqual(e['momentum_m5_percent'],2);self.assertEqual(e['momentum_h6_percent'],12)
            self.assertNotIn('NAME-NOT-SENT',sent);self.assertNotIn('MINT-NOT-SENT',sent)
            self.assertNotIn('fake-secret',sent)
        response.__enter__.return_value.read.return_value=json.dumps({'choices':[{
            'finish_reason':'stop','message':{'content':json.dumps({'assessment':'RESEARCH_ONLY','detail':'x'*221})}}]})
        with patch('desk.model.urlopen',return_value=response):
            self.assertEqual(model_shadow_review(t,c,'fake-secret'),('INVALID_RESPONSE',None))
        response.__enter__.return_value.read.return_value=json.dumps({'choices':[{
            'finish_reason':'stop','message':{'content':json.dumps({'assessment':'INSUFFICIENT_EVIDENCE','detail':'Missing independent safety verification.'})}}]})
        with patch('desk.model.urlopen',return_value=response):
            self.assertEqual(model_shadow_review(t,c,'fake-secret'),('INSUFFICIENT_EVIDENCE','Missing independent safety verification.'))

class FreshnessTest(unittest.TestCase):
    def test_paper_exit_uses_wall_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Desk(Path(tmp)/'p.db',Config(stale_seconds=5),mode='paper')
            t=Tick('a',(datetime.now(timezone.utc)-timedelta(seconds=30)).isoformat(),'mint','mint','raydium',1,1e6,1e5,5,True,True,True,.1,True,'synthetic',True)
            d.s['positions']['mint']={'qty':1,'cost':1,'entry':1,'peak':1}
            d.s['marks']['mint']={**t.__dict__}
            with d.db:
                self.assertFalse(d.close('mint',t,'STOP_LOSS',t.dt))
            self.assertIn('mint',d.s['positions']);d.db.close()
if __name__=='__main__':unittest.main()
