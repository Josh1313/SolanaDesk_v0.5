"""Public market discovery/quote-only research adapters. No wallet or signing."""
from datetime import datetime, timezone
from dataclasses import replace
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from email.utils import parsedate_to_datetime
from threading import Lock
import json, uuid, math, time, os, re
from .core import Tick

ROOT='https://api.geckoterminal.com/api/v2/networks/solana'
ENDPOINT=ROOT+'/new_pools?page=1&include=base_token,dex'
FEEDS=(
    ('new pools',ENDPOINT),
    ('trending pools',ROOT+'/trending_pools?page=1&include=base_token,dex'),
    ('top pools',ROOT+'/pools?page=1&include=base_token,dex'),
)
RPC='https://api.mainnet-beta.solana.com'
ORDER='https://api.jup.ag/swap/v2/order'
USDC='EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v'
LEGACY='TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA'
BASE58=re.compile(r'^[1-9A-HJ-NP-Za-km-z]{32,44}$')

# Shared request budget per public provider. A cooldown applies across feeds/enrichment
# calls, not just to the request that got a 429. No immediate reattempt in a cycle.
class ProviderBackoff(RuntimeError):
    code=429
    def __init__(self,seconds):
        self.backoff_seconds=max(1,math.ceil(seconds))
        super().__init__('Provider rate limit cooldown')

class MarketUnavailable(RuntimeError):
    def __init__(self,health):
        self.health=health
        super().__init__('All public market feeds unavailable')

class RateBudget:
    def __init__(self,interval):
        self.interval=interval
        self.next_request=0.0
        self.blocked_until=0.0
        self.strikes=0
        self.lock=Lock()
    def reserve(self):
        with self.lock:
            now=time.monotonic()
            if now<self.blocked_until: raise ProviderBackoff(self.blocked_until-now)
            delay=max(0.0,self.next_request-now)
            if delay: time.sleep(delay)
            self.next_request=max(time.monotonic(),self.next_request)+self.interval
    def succeeded(self):
        with self.lock: self.strikes=0
    def limited(self,retry_after=None):
        with self.lock:
            self.strikes=min(4,self.strikes+1)
            # Start with one full poll interval, exponentially back off to 5 minutes.
            # A longer server retry-after is honored without sleeping/blocking our engine.
            duration=min(300,60*2**(self.strikes-1))
            if retry_after is not None:
                try:
                    value=float(retry_after)
                except (TypeError,ValueError):
                    try: value=(parsedate_to_datetime(retry_after)-datetime.now(timezone.utc)).total_seconds()
                    except (TypeError,ValueError,OverflowError): value=0
                if math.isfinite(value): duration=max(duration,min(value,86400))
            now=time.monotonic()
            self.blocked_until=max(self.blocked_until,now+duration)
            return max(1,math.ceil(self.blocked_until-now))

_BUDGETS={urlsplit(ROOT).hostname: RateBudget(3.0),
          urlsplit(RPC).hostname: RateBudget(0.5),
          urlsplit(ORDER).hostname: RateBudget(2.2)}

def error_detail(stage,exc):
    # Never include exception text (may contain URLs or keys), bodies, or headers.
    return {'stage':stage,'error':type(exc).__name__,'http_status':getattr(exc,'code',None),
            'backoff_seconds':getattr(exc,'backoff_seconds',None)}

def get(url, payload=None, headers=None):
    req=Request(url,data=json.dumps(payload).encode() if payload is not None else None,
                headers={'Accept':'application/json','Content-Type':'application/json',
                         'User-Agent':'SolanaDeskResearch/0.5',**(headers or {})})
    budget=_BUDGETS.get(urlsplit(url).hostname)
    if budget: budget.reserve()
    try:
        with urlopen(req,timeout=12) as res: result=json.load(res)
    except HTTPError as exc:
        if budget and exc.code==429:
            exc.backoff_seconds=budget.limited(exc.headers.get('Retry-After') if exc.headers else None)
        raise
    if budget: budget.succeeded()
    return result

def optional_pct(a,field):
    try:
        raw = a['price_change_percentage'][field]
        if isinstance(raw, bool): return None
        value=float(raw)
        return value if math.isfinite(value) else None
    except (ValueError,TypeError,KeyError): return None

def tick(row, source='GeckoTerminal/public-discovery'):
    a=row['attributes']; rel=row['relationships']
    dex=rel['dex']['data']['id']
    mint=rel['base_token']['data']['id'].removeprefix('solana_')
    pool=a['address']
    if not ('raydium' in dex.lower() or 'pump' in dex.lower()) or not BASE58.fullmatch(mint) or not BASE58.fullmatch(pool):
        return None
    hourly = optional_pct(a, 'h1')
    if hourly is None: return None
    t=Tick(str(uuid.uuid4()),datetime.now(timezone.utc).isoformat(),mint,a['name'],dex,
           float(a['base_token_price_usd']),float(a['reserve_in_usd']),
           float(a['volume_usd']['h1']),hourly,
           None,None,None,None,None,source,None,pool,
           momentum_m5=optional_pct(a,'m5'),momentum_h6=optional_pct(a,'h6'))
    if not all(math.isfinite(x) for x in (t.price,t.liquidity,t.volume_h1,t.momentum_h1)) or t.price<=0 or t.liquidity<0 or t.volume_h1<0:
        return None
    return t

def fetch():
    """Independent, bounded market scanner. Deduplicate pool addresses across feeds."""
    pools={};health={}
    for label,url in FEEDS:
        count=0
        try:
            response=get(url)
            for row in response['data']:
                try:
                    t=tick(row)
                    if not t:continue
                    # The target universe is Raydium/Pump venues, not every Solana token.
                    count+=1
                    previous=pools.get(t.pool)
                    labels=list(previous.evidence['discovery_feeds']) if previous else []
                    if label not in labels:labels.append(label)
                    pools[t.pool]=replace(t,evidence={'discovery_feeds':labels})
                except (ValueError,TypeError,KeyError):pass
            health[label]={'status':'ok','target_pools':count}
        except Exception as exc:
            health[label]={'status':'unavailable',**error_detail('discovery',exc)}
    if not any(x['status']=='ok' for x in health.values()):
        raise MarketUnavailable(health)
    return [replace(t,evidence={**(t.evidence or {}),'feed_health':health}) for t in pools.values()]

def mint_evidence(result):
    value=result['result']['value']
    data=value['data']
    info=data['parsed']['info']
    if data['parsed']['type']!='mint' or info.get('isInitialized') is not True: return None,None,None,None
    mint=None if 'mintAuthority' not in info else info['mintAuthority'] is None
    freeze=None if 'freezeAuthority' not in info else info['freezeAuthority'] is None
    legacy=value['owner']==LEGACY and data['program']=='spl-token' and data['space']==82
    # Unknown extensions cannot be certified. Only the plain SPL token program is supported.
    decimals=info.get('decimals') if legacy else None
    return mint,freeze,True if legacy else None,decimals

def holder_evidence(info,now):
    h=info.get('holders') or {}
    try:
        updated=datetime.fromisoformat(h['last_updated'].replace('Z','+00:00'))
        age=(now-updated).total_seconds()
        top=float(h['distribution_percentage']['top_10'])/100
        if age<0 or age>86400 or not 0<=top<=1 or not h['count']: return None
        return top
    except (ValueError,TypeError,KeyError,AttributeError): return None

def lp_evidence(attributes):
    try:
        value=float(attributes['locked_liquidity_percentage'])
        if not math.isfinite(value) or not 0<=value<=100: return None
        # Indexed daily pool-specific proxy, not a proof of irrevocable liquidity.
        return value>=99.999
    except (ValueError,TypeError,KeyError): return None

def quote(input_mint,output_mint,amount,pool):
    # Quote only: no taker, receiver, payer, signer, transaction, or execute call.
    params=urlencode(dict(inputMint=input_mint,outputMint=output_mint,amount=str(amount)))
    headers={}
    if os.environ.get('JUPITER_API_KEY'): headers['x-api-key']=os.environ['JUPITER_API_KEY']
    result=get(ORDER+'?'+params,headers=headers)
    if result.get('errorCode') or result.get('transaction') or result.get('inputMint')!=input_mint or result.get('outputMint')!=output_mint:
        return None
    plan=result.get('routePlan') or []
    # A SOL-quoted pool normally needs a USDC -> SOL -> token route.
    # Require a simple unsplit route and the token-facing leg to be the exact observed pool.
    if not 1<=len(plan)<=3: return None
    if len(plan)==1:
        if plan[0]['swapInfo']['ammKey']!=pool: return None
    else:
        steps=[x['swapInfo'] for x in plan]
        if any(x.get('percent')!=100 and x.get('bps')!=10000 for x in plan): return None
        if steps[0].get('inputMint')!=input_mint or steps[-1].get('outputMint')!=output_mint: return None
        if any(a.get('outputMint')!=b.get('inputMint') or not a.get('outputMint') for a,b in zip(steps,steps[1:])): return None
        leg=steps[-1] if input_mint==USDC else steps[0] if output_mint==USDC else {}
        if leg.get('ammKey')!=pool: return None
    if int(result['inAmount'])!=amount or int(result['outAmount'])<=0: return None
    return int(result['outAmount'])

def utc_now():
    return datetime.now(timezone.utc).isoformat()

def enrich(t,c,held_qty=None):
    """Emit one unique, fail-closed observation for every attempted enrichment.

    A failed detail refresh retains the last known price for diagnostics only. Its
    receipt timestamp isn't evidence of a fresh price or a fresh route.
    """
    previous=t.evidence or {}
    event_id=str(uuid.uuid4())
    evidence={'price_source':'GeckoTerminal pool data; receipt time, not exchange tick timestamp',
              'holder_source':'GeckoTerminal reported top 10 addresses; not beneficial owners',
              'lp_source':'GeckoTerminal daily locked-liquidity percentage; not on-chain proof',
              'quote_source':'Jupiter V2 quote only; no guaranteed fill',
              'pool':t.pool,'errors':[],'error_details':[],
              'discovery_feeds':previous.get('discovery_feeds',[]),
              'feed_health':previous.get('feed_health',{}),
              'scan_summary':previous.get('scan_summary',{}),
              'scan_id':previous.get('scan_id'),
              'discovery_event_id':t.event_id,
              'numeric_pass':previous.get('numeric_pass'),
              'kind':'held' if held_qty is not None else 'entry',
              'stage':'enrichment','enrichment_attempted':True,'enrichment_error':False,
              'security_status':'not_reached','quote_status':'not_reached',
              'price_fresh':False,'price_observed_at':previous.get('price_observed_at',t.time),
              'enrichment_started_at':utc_now()}
    updated=replace(t,event_id=event_id,time=utc_now(),source='GeckoTerminal/market-paper-v2',
                    mint_revoked=None,freeze_revoked=None,lp_protected=None,holder_fraction=None,
                    transfer_clear=None,sellable=None,evidence=evidence)
    stage='pool_detail'
    def failure(exc):
        evidence['enrichment_error']=True
        evidence['errors'].append(type(exc).__name__)
        evidence['error_details'].append(error_detail(stage,exc))
        if stage.startswith('quote_'): evidence['quote_status']='error'
        else: evidence['security_status']='error'
    try:
        row=get(ROOT+'/pools/'+t.pool)['data']
        detail=tick(row,updated.source)
        if detail is None or detail.mint!=t.mint or detail.pool!=t.pool:
            evidence['enrichment_error']=True
            evidence['errors'].append('pool identity mismatch')
            evidence['error_details'].append({'stage':stage,'error':'identity_mismatch','http_status':None,'backoff_seconds':None})
            evidence['security_status']='error'
            return updated
        a=row['attributes']
        evidence.update(locked_liquidity_percentage=a.get('locked_liquidity_percentage'),
                        price_fresh=True,price_observed_at=detail.time)
        updated=replace(detail,event_id=event_id,lp_protected=lp_evidence(a),evidence=evidence)
        stage='holder_info'
        try:
            info=get(ROOT+'/tokens/'+t.mint+'/info')['data']['attributes']
            if info.get('address')!=t.mint:
                raise ValueError('token identity mismatch')
            evidence['holder_updated']=(info.get('holders') or {}).get('last_updated')
            updated=replace(updated,holder_fraction=holder_evidence(info,datetime.now(timezone.utc)))
        except Exception as exc:
            failure(exc)
            if held_qty is None: return updated
            # Holder evidence governs entry safety, not a held-position exit. Keep error
            # visible but proceed to fresh RPC/program and exact-pool exit quote checks.
        stage='mint_rpc'
        rpc=get(RPC,{'jsonrpc':'2.0','id':1,'method':'getAccountInfo',
                    'params':[t.mint,{'encoding':'jsonParsed','commitment':'finalized'}]})
        mint,freeze,transfer,decimals=mint_evidence(rpc)
        evidence['rpc_slot']=rpc['result']['context']['slot']
        updated=replace(updated,mint_revoked=mint,freeze_revoked=freeze,transfer_clear=transfer)
        program_valid=isinstance(decimals,int) and not isinstance(decimals,bool) and 0<=decimals<=12
        static_safe=(all(v is True for v in (mint,freeze,transfer,updated.lp_protected)) and
                     updated.holder_fraction is not None and 0<=updated.holder_fraction<=c.max_holder_fraction and program_valid)
        if evidence['security_status']!='error':
            gates=(mint,freeze,transfer,updated.lp_protected)
            holder=updated.holder_fraction
            explicitly_failed=any(g is False for g in gates) or (holder is not None and holder>c.max_holder_fraction)
            evidence['security_status']=('passed_before_route' if static_safe else
                                         'rejected' if explicitly_failed else 'unknown')
        if not program_valid: return updated
        if held_qty is not None:
            # Refresh only the matching-size sell quote; paper ledger never sends an order.
            stage='quote_sell'
            amount=int(held_qty*10**decimals)
            sell=quote(t.mint,USDC,amount,t.pool) if amount>0 else None
            evidence.update(sell_quote_usdc_raw=sell,sell_quote_token_raw=amount,
                            token_decimals=decimals,quote_status='passed' if sell else 'sell_probe_failed')
            return replace(updated,sellable=sell is not None)
        if not static_safe: return updated
        from .core import numeric_failures
        evidence['numeric_recheck_failures']=numeric_failures(updated,c)
        if evidence['numeric_recheck_failures']:
            evidence['quote_skipped_reason']='refreshed market data no longer satisfies strategy or liquidity/volume minimums'
            return updated
        # All deterministic safety gates above must pass before any entry quote probe.
        # A fixed-size two-sided route probe, not the eventual fill.
        stage='quote_buy'
        amount=int(c.initial_cash*c.position_fraction*c.usd_per_unit*1_000_000)
        evidence.update(quote_input_usdc_raw=amount,token_decimals=decimals)
        buy=quote(USDC,t.mint,amount,t.pool)
        evidence['buy_quote_token_raw']=buy
        if not buy:
            evidence['quote_status']='buy_probe_failed'
            return replace(updated,sellable=False)
        stage='quote_sell'
        sell=quote(t.mint,USDC,buy,t.pool)
        evidence.update(sell_quote_usdc_raw=sell,sell_quote_token_raw=buy)
        if sell is None:
            evidence['quote_status']='sell_probe_failed'
            return replace(updated,sellable=False)
        evidence['roundtrip_return']=sell/amount-1
        if sell/amount < 1-2*c.max_entry_slippage:
            evidence['quote_status']='roundtrip_failed'
            return replace(updated,sellable=False)
        evidence['quote_status']='passed'
        return replace(updated,sellable=True)
    except Exception as exc:
        failure(exc)
        return updated
    finally:
        evidence['enrichment_finished_at']=utc_now()

def paper_cycle(c,positions,marks,max_enrich=4):
    """Refresh held pools first; cap enrichment for new candidates to limit rate."""
    from .core import numeric_failures
    from collections import Counter
    scan_id=str(uuid.uuid4())
    held=set(positions); seen=set()
    for mint in sorted(held):
        # Desk.process can liquidate multiple positions between generator yields.
        if mint not in positions: continue
        old=Tick(**marks[mint]); previous=old.evidence or {}
        yield enrich(replace(old,evidence={**previous,'scan_id':scan_id,'scan_summary':{},'numeric_pass':None}),
                     c,held_qty=positions[mint]['qty'])
        seen.add(mint)
    rows=fetch()
    rows.sort(key=lambda t:(t.volume_h1,t.liquidity),reverse=True)
    by_mint={}
    for t in rows:
        if t.mint not in seen and t.mint not in by_mint:by_mint[t.mint]=t
    rows=list(by_mint.values())
    classified=[(t,numeric_failures(t,c)) for t in rows]
    numeric_count=sum(not reasons for _,reasons in classified)
    counts=Counter(reason for _,reasons in classified for reason in reasons)
    scan_summary={'unique_mints':len(rows),'numeric_candidates':numeric_count,'max_enrich':max_enrich,
                  'selected_for_enrichment':min(max_enrich,numeric_count),'numeric_failures':dict(counts),
                  'strategy':c.strategy}
    eligible=[]
    for t,failed in sorted(classified,key=lambda pair:pair[0].dt):
        reason='; '.join(failed) if failed else 'market discovery only; separate security/route verification required'
        e={**(t.evidence or {}),'stage':'discovery','scan_id':scan_id,'numeric_pass':not failed,
           'prefilter':reason,'numeric_failures':failed,'scan_summary':scan_summary,
           'enrichment_attempted':False,'price_fresh':True,'price_observed_at':t.time}
        yield replace(t,evidence=e)
        if not failed:eligible.append(replace(t,evidence=e))
    # Rotate through eligible pairs by poll epoch instead of continuously enriching only the
    # most active four. Limit work to protect rate budgets and prioritize already-held pools.
    eligible.sort(key=lambda t:(t.volume_h1,t.liquidity),reverse=True)
    if eligible:
        offset=(int(time.time()//60)*max_enrich)%len(eligible)
        eligible=eligible[offset:]+eligible[:offset]
    for t in eligible[:max_enrich]:
        yield enrich(t,c)
