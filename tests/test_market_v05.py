import json,unittest
from datetime import datetime,timezone
from email.message import Message
from unittest.mock import patch
from urllib.error import HTTPError
from desk.core import Config
from desk.market import (ROOT,RPC,ORDER,LEGACY,RateBudget,ProviderBackoff,MarketUnavailable,
                         tick,enrich,paper_cycle,fetch,get)
from urllib.parse import urlsplit

MINT='A'*32
POOL='B'*32

def row(h1=8,m5=2,h6=10):
    return {'attributes':{'address':POOL,'name':'pair','base_token_price_usd':'1','reserve_in_usd':'1000000',
                 'volume_usd':{'h1':'100000'},'price_change_percentage':{'h1':str(h1),'m5':str(m5),'h6':str(h6)},
                 'locked_liquidity_percentage':'100'},
             'relationships':{'dex':{'data':{'id':'raydium'}},'base_token':{'data':{'id':'solana_'+MINT}}}}
def holders(top=10):
    return {'data':{'attributes':{'address':MINT,'holders':{'count':50,'last_updated':datetime.now(timezone.utc).isoformat(),'distribution_percentage':{'top_10':str(top)}}}}}
def rpc():
    return {'result':{'context':{'slot':10},'value':{'owner':LEGACY,'data':{'space':82,'program':'spl-token','parsed':{'type':'mint','info':{'isInitialized':True,'decimals':6,'mintAuthority':None,'freezeAuthority':None}}}}}}
def err(status=429,retry='120'):
    headers=Message();headers['Retry-After']=retry
    return HTTPError('https://example.invalid/?secret=TEST_SECRET',status,'TEST_SECRET',headers,None)

class MarketDiagnosticsTest(unittest.TestCase):
    def test_early_failure_has_distinct_event_and_unknown_fields(self):
        t=tick(row()); c=Config()
        with patch('desk.market.get',side_effect=err()),patch('desk.market.quote') as quote:
            a=enrich(t,c);b=enrich(t,c)
        self.assertNotEqual(t.event_id,a.event_id);self.assertNotEqual(a.event_id,b.event_id)
        self.assertIsNone(a.sellable);self.assertIsNone(a.lp_protected)
        self.assertEqual(a.evidence['price_observed_at'],t.time);self.assertFalse(a.evidence['price_fresh'])
        self.assertEqual(a.evidence['stage'],'enrichment');self.assertEqual(a.evidence['discovery_event_id'],t.event_id)
        self.assertEqual(a.evidence['security_status'],'error');self.assertEqual(a.evidence['quote_status'],'not_reached')
        self.assertEqual(a.evidence['error_details'][0]['http_status'],429)
        self.assertEqual(a.evidence['error_details'][0]['stage'],'pool_detail')
        self.assertNotIn('TEST_SECRET',json.dumps(a.evidence));quote.assert_not_called()
    def test_cycle_emits_all_selected_attempts_even_on_early_failure(self):
        t=tick(row()); c=Config()
        with patch('desk.market.fetch',return_value=[t]),patch('desk.market.get',side_effect=err()):
            d,e=list(paper_cycle(c,{},{}))
        self.assertTrue(d.evidence['numeric_pass']);self.assertEqual(d.evidence['stage'],'discovery')
        self.assertEqual(d.evidence['scan_id'],e.evidence['scan_id'])
        self.assertEqual(d.evidence['scan_summary']['selected_for_enrichment'],1)
        self.assertEqual(e.evidence['discovery_event_id'],d.event_id)
        self.assertTrue(e.evidence['enrichment_error'])
    def test_holder_rejection_not_a_quote_failure(self):
        t=tick(row());c=Config()
        with patch('desk.market.get',side_effect=[{'data':row()},holders(35),rpc()]),patch('desk.market.quote') as quote:
            enriched=enrich(t,c)
        self.assertEqual(enriched.evidence['security_status'],'rejected')
        self.assertEqual(enriched.evidence['quote_status'],'not_reached');quote.assert_not_called()
    def test_actual_no_route_and_transport_error_separately_labeled(self):
        t=tick(row());c=Config()
        with patch('desk.market.get',side_effect=[{'data':row()},holders(),rpc()]),patch('desk.market.quote',return_value=None):
            a=enrich(t,c)
        self.assertEqual(a.evidence['security_status'],'passed_before_route');self.assertEqual(a.evidence['quote_status'],'buy_probe_failed')
        self.assertIs(a.sellable,False)
        with patch('desk.market.get',side_effect=[{'data':row()},holders(),rpc()]),patch('desk.market.quote',side_effect=err()):
            b=enrich(t,c)
        self.assertEqual(b.evidence['security_status'],'passed_before_route');self.assertEqual(b.evidence['quote_status'],'error')
        self.assertIsNone(b.sellable);self.assertEqual(b.evidence['error_details'][0]['stage'],'quote_buy')
    def test_retry_after_suppresses_subsequent_requests_one_provider_not_others(self):
        budgets={urlsplit(ROOT).hostname: RateBudget(3),urlsplit(RPC).hostname:RateBudget(0.5),urlsplit(ORDER).hostname:RateBudget(2.2)}
        with patch('desk.market._BUDGETS',budgets),patch('desk.market.time.monotonic',return_value=100),patch('desk.market.urlopen',side_effect=err()) as call:
            with self.assertRaises(HTTPError):get(ROOT+'/pools')
            with self.assertRaises(ProviderBackoff) as sup:get(ROOT+'/tokens')
            self.assertEqual(sup.exception.code,429);self.assertEqual(sup.exception.backoff_seconds,120)
            self.assertEqual(call.call_count,1)
            with self.assertRaises(HTTPError):get(RPC)
            self.assertEqual(call.call_count,2)
    def test_all_unavailable_reports_health(self):
        with patch('desk.market.get',side_effect=ProviderBackoff(80)):
            with self.assertRaises(MarketUnavailable) as got:fetch()
        self.assertEqual(len(got.exception.health),3)
        self.assertEqual(got.exception.health['top pools']['backoff_seconds'],80)
    def test_pullback_optional_features_missing_fail_closed(self):
        t=tick(row(-5,1,7)); c=Config(strategy='pullback')
        self.assertEqual(t.momentum_m5,1);self.assertEqual(t.momentum_h6,7)
        r=row(-5,1,7); del r['attributes']['price_change_percentage']['h6']; missing=tick(r)
        with patch('desk.market.fetch',return_value=[missing]),patch('desk.market.enrich') as attempt:
            result=list(paper_cycle(c,{},{}))
        self.assertEqual(len(result),1);self.assertFalse(result[0].evidence['numeric_pass']);attempt.assert_not_called()
    def test_drifting_numeric_candidate_does_not_probe_quotes(self):
        t=tick(row());c=Config()
        with patch('desk.market.get',side_effect=[{'data':row(-30)},holders(),rpc()]),patch('desk.market.quote') as quote:
            rejected=enrich(t,c)
        self.assertEqual(rejected.evidence['security_status'],'passed_before_route')
        self.assertEqual(rejected.evidence['quote_status'],'not_reached')
        self.assertTrue(rejected.evidence['numeric_recheck_failures']);quote.assert_not_called()
    def test_hold_exit_probe_even_if_holder_info_unavailable(self):
        t=tick(row());c=Config()
        with patch('desk.market.get',side_effect=[{'data':row()},err(),rpc()]),patch('desk.market.quote',return_value=1) as quote:
            held=enrich(t,c,held_qty=1)
        self.assertEqual(held.evidence['kind'],'held');self.assertEqual(held.evidence['security_status'],'error')
        self.assertEqual(held.evidence['quote_status'],'passed');self.assertTrue(held.sellable)
        quote.assert_called_once()

if __name__=='__main__':unittest.main()
