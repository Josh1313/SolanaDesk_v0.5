import os,json,tempfile,unittest,threading,socket
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from http.server import ThreadingHTTPServer
from desk.wallet_watch import watch,valid_pubkey,amount_text,rpc,LEGACY,TOKEN_2022
from desk.market import fetch,FEEDS
from desk.app import Controller,make_handler
OWNER='11111111111111111111111111111111'
MINT='So11111111111111111111111111111111111111112'

class WalletTest(unittest.TestCase):
    def row(self,amount,program=LEGACY,owner=OWNER,state='initialized'):
        return {'account':{'owner':program,'data':{'parsed':{'type':'account','info':{'owner':owner,'mint':MINT,
                    'tokenAmount':{'amount':str(amount),'decimals':6},'state':state}}}}}
    def test_validate_pubkey(self):
        self.assertTrue(valid_pubkey(OWNER));self.assertTrue(valid_pubkey(MINT))
        self.assertFalse(valid_pubkey('2'*32));self.assertFalse(valid_pubkey('secret words'))
        self.assertFalse(valid_pubkey('A'*88))
        self.assertEqual(amount_text(123456789012345678901234567890,9),'123456789012345678901.234567890')
    def test_watch_aggregates_and_validates(self):
        native={'context':{'slot':10},'value':1234567890}
        a={'context':{'slot':11},'value':[self.row(1000000),self.row(2000000,state='frozen'),self.row(0)]}
        b={'context':{'slot':12},'value':[self.row(1,program=TOKEN_2022)]}
        with patch('desk.wallet_watch.rpc',side_effect=[native,a,b]) as r:
            x=watch(OWNER)
            self.assertEqual(x['native_sol'],'1.234567890')
            self.assertEqual(x['tokens'][0]['quantity'],'3.000000')
            self.assertEqual(x['tokens'][0]['frozen_accounts'],1)
            self.assertEqual(x['tokens'][1]['quantity'],'0.000001')
            self.assertTrue(x['complete'])
            self.assertEqual([a.args[0] for a in r.call_args_list],['getBalance','getTokenAccountsByOwner','getTokenAccountsByOwner'])
    def test_partial_balance_never_fabricated(self):
        with patch('desk.wallet_watch.rpc',side_effect=[RuntimeError(),RuntimeError(),RuntimeError()]):
            x=watch(OWNER);self.assertIsNone(x['native_sol']);self.assertFalse(x['complete']);self.assertEqual(len(x['errors']),3)
    def test_no_signing_rpc(self):
        with patch('desk.wallet_watch.get') as g:
            with self.assertRaises(ValueError):rpc('sendTransaction',[])
            g.assert_not_called()
    def test_three_feed_dedupe_and_partial_failure(self):
        row={'attributes':{'address':'B'*32,'name':'pair','base_token_price_usd':'1','reserve_in_usd':'1000000',
                 'volume_usd':{'h1':'100000'},'price_change_percentage':{'h1':'8'}},
             'relationships':{'dex':{'data':{'id':'raydium'}},'base_token':{'data':{'id':'solana_'+MINT}}}}
        with patch('desk.market.get',side_effect=[{'data':[row]},{'data':[row]},RuntimeError()]),patch('desk.market.time.sleep'):
            result=fetch();self.assertEqual(len(result),1)
            self.assertEqual(result[0].evidence['discovery_feeds'],['new pools','trending pools'])
            self.assertEqual(result[0].evidence['feed_health']['top pools']['status'],'unavailable')
        with patch('desk.market.get',side_effect=RuntimeError()),patch('desk.market.time.sleep'):
            with self.assertRaises(RuntimeError):fetch()
    def test_watch_http_isolated_from_wallet_journal(self):
        with tempfile.TemporaryDirectory() as tmp:
            c=Controller(tmp)
            with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
            server=ThreadingHTTPServer(('127.0.0.1',port),make_handler(c,'token',port));threading.Thread(target=server.serve_forever,daemon=True).start()
            def post(path,body,csrf='token'):
                req=Request(f'http://127.0.0.1:{port}'+path,data=json.dumps(body).encode(),headers={'Content-Type':'application/json','X-Desk-CSRF':csrf})
                try:
                    with urlopen(req,timeout=5) as r:return r.status,json.load(r)
                except HTTPError as r:return r.code,json.load(r)
            try:
                self.assertEqual(post('/api/wallet/watch',{'address':OWNER},'wrong')[0],403)
                self.assertEqual(post('/api/wallet/watch',{'address':'password'})[0],400)
                with patch('desk.app.watch',return_value={'address':OWNER,'native_sol':'0','tokens':[]}) as call:
                    code,res=post('/api/wallet/watch',{'address':OWNER});self.assertEqual(code,200);self.assertEqual(res['address'],OWNER);call.assert_called_once_with(OWNER)
                self.assertFalse(c.profiles());self.assertNotIn(OWNER,json.dumps(c.status()))
                self.assertEqual(list(Path(tmp).iterdir()),[])
                self.assertEqual(post('/api/wallet/sign',{})[0],404)
                self.assertEqual(post('/api/order/live',{})[0],404)
            finally:server.shutdown();server.server_close()
if __name__=='__main__':unittest.main()
