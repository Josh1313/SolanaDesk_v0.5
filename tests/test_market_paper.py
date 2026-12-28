import os,json,tempfile,unittest
from datetime import datetime,timezone,timedelta
from pathlib import Path
from unittest.mock import patch,MagicMock
from desk.core import Config,Desk,Tick,Executor
from desk.market import mint_evidence, holder_evidence,lp_evidence,quote,LEGACY,USDC,enrich
from desk.model import review

class PaperTest(unittest.TestCase):
    def config(self,**kw):
        return Config(initial_cash=50,currency='EUR',usd_per_unit=1.1,fx_date='test',**kw)
    def tick(self,**kw):
        d=dict(event_id='a',time=datetime.now(timezone.utc).isoformat(),mint='mint',name='sample',
           dex='raydium',price=1,liquidity=1000000,volume_h1=100000,momentum_h1=8,
           mint_revoked=True,freeze_revoked=True,lp_protected=True,holder_fraction=.10,
           transfer_clear=True,sellable=True,pool='pool',source='GeckoTerminal/market-paper-v2',
           evidence=dict(quote_input_usdc_raw=5500000,buy_quote_token_raw=5500000,
                         sell_quote_usdc_raw=5400000,sell_quote_token_raw=5500000,token_decimals=6))
        d.update(kw);return Tick(**d)
    def test_paper_currency_and_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Desk(Path(tmp)/'p.db',self.config(),mode='paper')
            self.assertTrue(d.process(self.tick()))
            self.assertAlmostEqual(d.s['cash'],45)
            self.assertEqual(d.summary()['currency'],'EUR')
            self.assertEqual(d.s['positions']['mint']['cost'],5)
            d.db.close()
    def test_market_requires_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Desk(Path(tmp)/'p.db',self.config(),mode='paper')
            d.process(self.tick(source='synthetic'))
            self.assertFalse(d.s['positions'])
            d.process(self.tick(event_id='b',lp_protected=None))
            self.assertFalse(d.s['positions'])
            d.db.close()
    def test_bad_model_veto(self):
        with tempfile.TemporaryDirectory() as tmp:
            c=self.config(llm_provider='openai',llm_model='test',llm_daily_calls=1)
            d=Desk(Path(tmp)/'p.db',c,mode='paper')
            with patch('desk.model.review',return_value='PROVIDER_ERROR') as r:
                d.process(self.tick())
                d.process(self.tick(event_id='b',mint='other'))
                self.assertEqual(r.call_count,1)
                self.assertFalse(d.s['positions'])
            d.db.close()
    def test_model_allow_cannot_override_failed_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Desk(Path(tmp)/'p.db',self.config(llm_provider='deepseek',llm_model='test'),mode='paper')
            with patch('desk.model.review',return_value='ALLOW') as r:
                d.process(self.tick(lp_protected=False))
                r.assert_not_called()
            self.assertFalse(d.s['positions'])
            d.db.close()
    def test_liquidation_uses_trigger_time_and_each_assets_own_price(self):
        now = datetime.now(timezone.utc)
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        with patch('desk.core.datetime', wraps=datetime) as clock:
            clock.now.return_value = now
            d = Desk(Path(tmp)/'p.db', self.config(), mode='paper')
            self.addCleanup(d.db.close)
            first = self.tick(time=(now - timedelta(seconds=30)).isoformat())
            d.process(first)
            expected = Executor.estimate_exit(d.s['positions']['mint'], first, d.c)[0]
            d.process(self.tick(event_id='b', mint='other', time=(now - timedelta(seconds=15)).isoformat()))
            trigger = self.tick(event_id='c', mint='other', price=.4, time=now.isoformat())
            d.process(trigger)
            self.assertEqual(d.s['lock'], 'DAILY_LOSS_LIMIT')
            sells = d.db.execute("SELECT * FROM trades WHERE side='SELL'").fetchall()
            self.assertEqual({row['mint'] for row in sells}, {'mint', 'other'})
            for row in sells:
                self.assertEqual((row['time'], row['correlation']), (trigger.time, trigger.event_id))
                if row['mint'] == 'mint':
                    self.assertAlmostEqual(row['cash'], expected)

    def test_held_mark_expires_during_model_review(self):
        start = datetime(2026, 5, 1, 12, tzinfo=timezone.utc)
        config = self.config(llm_provider='openai', llm_model='test', stale_seconds=180)
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        with patch('desk.core.datetime', wraps=datetime) as clock:
            d = Desk(Path(tmp)/'p.db', config, mode='paper')
            self.addCleanup(d.db.close)
            clock.now.return_value = start
            with patch('desk.model.review', return_value='ALLOW'):
                d.process(self.tick(time=(start - timedelta(seconds=179)).isoformat()))
            cash = d.s['cash']

            def slow_review(*args, **kwargs):
                clock.now.return_value = start + timedelta(seconds=3)
                return 'ALLOW'

            with patch('desk.model.review', side_effect=slow_review) as review_mock:
                d.process(self.tick(event_id='b', mint='other', time=start.isoformat()))
                review_mock.assert_called_once()
            self.assertEqual(set(d.s['positions']), {'mint'})
            self.assertEqual(d.s['cash'], cash)
            self.assertTrue(d.s['equity_stale'])

    def test_stale_market_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Desk(Path(tmp)/'p.db',self.config(),mode='paper')
            d.process(self.tick(time=(datetime.now(timezone.utc)-timedelta(minutes=10)).isoformat()))
            self.assertFalse(d.s['positions']);d.db.close()
    def test_evidence_parsers(self):
        x={'result':{'value':{'owner':LEGACY,'data':{'space':82,'program':'spl-token','parsed':{'type':'mint','info':{'isInitialized':True,'decimals':6,'mintAuthority':None,'freezeAuthority':None}}}}}}
        self.assertEqual(mint_evidence(x),(True,True,True,6))
        x['result']['value']['owner']='unknown'
        self.assertEqual(mint_evidence(x),(True,True,None,None))
        self.assertIsNone(lp_evidence({}))
        self.assertFalse(lp_evidence({'locked_liquidity_percentage':'50'}))
        self.assertTrue(lp_evidence({'locked_liquidity_percentage':'100'}))
        now=datetime.now(timezone.utc)
        self.assertEqual(holder_evidence({'holders':{'count':50,'last_updated':now.isoformat(),'distribution_percentage':{'top_10':'10'}}},now),.10)
        self.assertIsNone(holder_evidence({'holders':{'count':50,'last_updated':(now-timedelta(days=2)).isoformat(),'distribution_percentage':{'top_10':'10'}}},now))
    def test_quote_rejects_alternate_pool_and_transaction(self):
        data={'inputMint':'a','outputMint':'b','inAmount':'5','outAmount':'6','routePlan':[{'swapInfo':{'ammKey':'different'}}]}
        with patch('desk.market.get',return_value=data):
            self.assertIsNone(quote('a','b',5,'pool'))
            self.assertEqual(quote('a','b',5,'different'),6)
            data['transaction']='unexpected'
            self.assertIsNone(quote('a','b',5,'different'))
    def test_quote_via_sol_exact_pool(self):
        data={'inputMint':USDC,'outputMint':'token','inAmount':'5','outAmount':'6','routePlan':[
            {'percent':100,'swapInfo':{'ammKey':'first','inputMint':USDC,'outputMint':'sol'}},
            {'percent':100,'swapInfo':{'ammKey':'pool','inputMint':'sol','outputMint':'token'}}]}
        with patch('desk.market.get',return_value=data):
            self.assertEqual(quote(USDC,'token',5,'pool'),6)
            self.assertIsNone(quote(USDC,'token',5,'first'))
            data['routePlan'][1]['percent']=30
            self.assertIsNone(quote(USDC,'token',5,'pool'))
    def test_full_mock_market_enrichment(self):
        mint='A'*32;pool='B'*32
        row={'attributes':{'address':pool,'name':'pair','base_token_price_usd':'1','reserve_in_usd':'1000000',
                 'volume_usd':{'h1':'100000'},'price_change_percentage':{'h1':'8'},'locked_liquidity_percentage':'100'},
             'relationships':{'dex':{'data':{'id':'raydium'}},'base_token':{'data':{'id':'solana_'+mint}}}}
        info={'data':{'attributes':{'address':mint,'holders':{'count':50,'last_updated':datetime.now(timezone.utc).isoformat(),'distribution_percentage':{'top_10':'10'}}}}}
        rpc={'result':{'context':{'slot':10},'value':{'owner':LEGACY,'data':{'space':82,'program':'spl-token','parsed':{'type':'mint','info':{'isInitialized':True,'decimals':6,'mintAuthority':None,'freezeAuthority':None}}}}}}
        with patch('desk.market.get',side_effect=[{'data':row},info,rpc]),patch('desk.market.quote',side_effect=[5500000,5400000]),patch('desk.market.time.sleep'):
            t=enrich(self.tick(mint=mint,pool=pool),self.config())
            self.assertTrue(t.mint_revoked and t.freeze_revoked and t.lp_protected and t.transfer_clear and t.sellable)
            self.assertEqual(t.holder_fraction,.1)
            self.assertEqual(t.evidence['rpc_slot'],10)
    def test_model_response_no_secrets_in_body(self):
        response=MagicMock()
        response.__enter__.return_value.read.return_value=json.dumps({'choices':[{'finish_reason':'stop','message':{'content':'{"decision":"ALLOW"}'}}]})
        with patch.dict(os.environ,{'DEEPSEEK_API_KEY':'FAKEKEY'}),patch('desk.model.urlopen',return_value=response) as u:
            c=self.config(llm_provider='deepseek',llm_model='example')
            self.assertEqual(review(self.tick(name='INJECT-OR-SECRET'),c),'ALLOW')
            req=u.call_args.args[0]
            self.assertNotIn(b'FAKEKEY',req.data)
            self.assertNotIn(b'INJECT-OR-SECRET',req.data)
            self.assertNotIn(b'tools',json.dumps(json.loads(req.data).get('tools')).encode())
if __name__=='__main__': unittest.main()
