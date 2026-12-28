"""Incremental, read-only paper-journal diagnostics. No order or network APIs."""
from bisect import bisect_left
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import json
import sqlite3

COUNTS = (
    'discoveries','numeric_pass','numeric_reject','enrichment_attempted','enrichment_errors',
    'security_pass','security_reject','security_unknown','security_before_quote_pass',
    'holder_limit','holder_unknown','quote_not_reached','quote_attempted','quote_passed',
    'held_refreshes','held_refresh_errors','held_quote_passed','numeric_recheck_reject','practice_events','eligible_model_calls','shadow_model_calls','model_tests',
    'paper_buys','paper_sells',
)

class Funnel:
    def __init__(self):
        self.counts=Counter(dict.fromkeys(COUNTS,0))
        self.numeric_failures=Counter()
        self.only_numeric_failure=Counter()
        self.multiple_numeric_failures=0
        self.missing_numeric_reasons=0
        self.eligible_mints=set()
        self.api_errors=Counter()
        self.gate_failures=Counter()
        self.mints=set()
        self.scans={}
        self.events=set()

    def add(self,t,scan,limit,remember_events=False):
        e=t.get('evidence') or {}
        source=t.get('source')
        stage=e.get('stage') or ('discovery' if source=='GeckoTerminal/public-discovery' else 'enrichment' if source=='GeckoTerminal/market-paper-v2' else 'practice')
        if remember_events:self.events.add(t['event_id'])
        if stage=='practice':
            self.counts['practice_events']+=1
            return
        if stage=='enrichment' and e.get('kind')=='held':
            self.counts['held_refreshes']+=1
            if e.get('enrichment_error') or e.get('error_details') or e.get('errors'):
                self.counts['held_refresh_errors']+=1
                for item in e.get('error_details') or []:
                    self.api_errors['held '+str(item.get('stage','enrichment'))+': '+str(item.get('http_status') or item.get('error') or 'unavailable')]+=1
            if e.get('quote_status')=='passed' and t.get('sellable') is True:self.counts['held_quote_passed']+=1
            return
        summary=e.get('scan_summary') or {}
        if scan and scan not in self.scans:
            selected=summary.get('selected_for_enrichment')
            if selected is None and summary.get('numeric_candidates') is not None:
                selected=min(summary['numeric_candidates'],summary.get('max_enrich',4))
            self.scans[scan]=[int(selected or 0),0]
            for feed,health in (e.get('feed_health') or {}).items():
                if health.get('status')!='ok':
                    self.api_errors[feed+': '+str(health.get('http_status') or health.get('error') or 'unavailable')]+=1
        if stage=='discovery':
            self.counts['discoveries']+=1
            self.mints.add(t['mint'])
            prefilter=e.get('prefilter','')
            passed=e.get('numeric_pass',prefilter.startswith('market discovery only'))
            self.counts['numeric_pass' if passed else 'numeric_reject']+=1
            if passed:
                self.eligible_mints.add(t['mint'])
            else:
                # Legacy journals only kept a semicolon-delimited prefilter string.
                reasons = set(e.get('numeric_failures') or prefilter.split('; ')) - {''}
                self.numeric_failures.update(reasons)
                if len(reasons) == 1:
                    self.only_numeric_failure.update(reasons)
                elif reasons:
                    self.multiple_numeric_failures += 1
                else:
                    self.missing_numeric_reasons += 1
            return
        if stage!='enrichment':return
        self.counts['enrichment_attempted']+=1
        if scan:self.scans[scan][1]+=1
        details=e.get('error_details') or []
        errors=e.get('errors') or []
        if e.get('enrichment_error') or details or errors:
            self.counts['enrichment_errors']+=1
            for item in details:
                self.api_errors[str(item.get('stage','enrichment'))+': '+str(item.get('http_status') or item.get('error') or 'unavailable')]+=1
            if not details:
                for item in errors:self.api_errors['legacy enrichment: '+str(item)]+=1
        holder=t.get('holder_fraction')
        if holder is None:self.counts['holder_unknown']+=1;self.gate_failures['holders: not verified']+=1
        elif not 0<=holder<=limit:self.counts['holder_limit']+=1;self.gate_failures['holders: above limit']+=1
        for key,label in (('mint_revoked','mint authority'),('freeze_revoked','freeze authority'),('lp_protected','LP protection'),('transfer_clear','transfer restrictions')):
            if t.get(key) is not True:
                self.gate_failures[label+(': unknown' if t.get(key) is None else ': failed')]+=1
        actual_pass=all(t.get(k) is True for k in ('mint_revoked','freeze_revoked','lp_protected','transfer_clear')) and holder is not None and 0<=holder<=limit
        security_pass=(e['security_status']=='passed_before_route' if 'security_status' in e else actual_pass)
        if security_pass:self.counts['security_before_quote_pass']+=1
        explicit_fail=any(t.get(k) is False for k in ('mint_revoked','freeze_revoked','lp_protected','transfer_clear')) or (holder is not None and not 0<=holder<=limit)
        uncertain=any(t.get(k) is None for k in ('mint_revoked','freeze_revoked','lp_protected','transfer_clear')) or holder is None
        # Static gate outcomes may overlap: a known holder violation and another unknown gate.
        if explicit_fail:self.counts['security_reject']+=1
        if uncertain or e.get('security_status') in ('unknown','error'):self.counts['security_unknown']+=1
        recheck=e.get('numeric_recheck_failures') or []
        if recheck:
            self.counts['numeric_recheck_reject']+=1
            for reason in recheck:self.gate_failures['refresh: '+reason]+=1
        q=e.get('quote_status')
        if q is None:
            q='passed' if t.get('sellable') is True else 'roundtrip_failed' if t.get('sellable') is False else 'not_reached'
        if q=='not_reached':self.counts['quote_not_reached']+=1
        else:self.counts['quote_attempted']+=1
        if q=='passed' and t.get('sellable') is True:
            self.counts['quote_passed']+=1
            if security_pass:self.counts['security_pass']+=1
        elif q!='not_reached':self.gate_failures['route: '+q]+=1

    def export(self,completed=None):
        completed=completed or set()
        return dict(self.counts,unique_tokens=len(self.mints),
            unique_numeric_pass_tokens=len(self.eligible_mints),
            only_numeric_failure=dict(self.only_numeric_failure),
            multiple_numeric_failures=self.multiple_numeric_failures,
            missing_numeric_reasons=self.missing_numeric_reasons,
            enrichment_selected=sum(v[0] for v in self.scans.values()),
            unrecorded_enrichment=sum(max(0,v[0]-v[1]) for k,v in self.scans.items() if k in completed),
            numeric_failures=dict(self.numeric_failures),api_errors=dict(self.api_errors),gate_failures=dict(self.gate_failures))

class Diagnostics:
    def __init__(self):
        self.rowid=0
        self.logid=0
        self.lifetime=Funnel()
        self.days={}
        self.cycle=Funnel()
        self.scan_id=None
        self.completed=set()
        self.legacy_ends=[]
        self.loaded_legacy=False

    def collect(self,path,config,state):
        zone=ZoneInfo(config.timezone)
        today=datetime.now(timezone.utc).astimezone(zone).date().isoformat()
        session_day=state.get('day') or today
        with closing(sqlite3.connect(f'file:{path.resolve().as_posix()}?mode=ro',uri=True)) as db:
            db.row_factory=sqlite3.Row
            db.execute('BEGIN')
            for row in db.execute("SELECT id,time,correlation FROM logs WHERE id>? AND agent='SCOUT' AND message LIKE 'Market cycle completed:%' ORDER BY id",(self.logid,)):
                if not self.loaded_legacy:self.legacy_ends.append(row['time'])
                self.completed.add(row['correlation'])
            if not self.loaded_legacy:
                self.legacy_ends.sort()
                self.completed.update('legacy-'+str(i) for i in range(len(self.legacy_ends)))
                self.loaded_legacy=True
            self.logid=db.execute('SELECT COALESCE(MAX(id),0) FROM logs').fetchone()[0]
            for row in db.execute('SELECT rowid,body FROM observations WHERE rowid>? ORDER BY rowid',(self.rowid,)):
                t=json.loads(row['body']);e=t.get('evidence') or {}
                stamp=datetime.fromisoformat(t['time'].replace('Z','+00:00'))
                day=stamp.astimezone(zone).date().isoformat()
                scan=e.get('scan_id')
                if not scan and t.get('source','').startswith('GeckoTerminal/'):
                    scan='legacy-'+str(bisect_left(self.legacy_ends,t['time']))
                if scan and scan!=self.scan_id:
                    self.scan_id=scan;self.cycle=Funnel()
                self.lifetime.add(t,scan,config.max_holder_fraction)
                if day not in self.days:self.days[day]=Funnel()
                self.days[day].add(t,scan,config.max_holder_fraction)
                if scan:self.cycle.add(t,scan,config.max_holder_fraction,remember_events=True)
                self.rowid=row['rowid']
            out=dict(lifetime=self.lifetime.export(self.completed),
                     session=self.days.get(session_day,Funnel()).export(self.completed),
                     cycle=self.cycle.export(self.completed),cycle_id=self.scan_id,session_day=session_day,
                     cycle_complete=self.scan_id in self.completed)
            kinds={r['name'] for r in db.execute('PRAGMA table_info(model_calls)')}
            kind="kind" if 'kind' in kinds else "'eligible'"
            names={'eligible':'eligible_model_calls','shadow':'shadow_model_calls','test':'model_tests'}
            def fill_counts(key,model_where='',model_args=(),trade_where='',trade_args=()):
                for row in db.execute(f'SELECT {kind} k,COUNT(*) n FROM model_calls '+model_where+' GROUP BY k',model_args):
                    if row['k'] in names:out[key][names[row['k']]]=row['n']
                for row in db.execute('SELECT side,COUNT(*) n FROM trades '+trade_where+' GROUP BY side',trade_args):
                    if row['side'] in ('BUY','SELL'):out[key]['paper_'+row['side'].lower()+'s']=row['n']
            fill_counts('lifetime')
            # Trade timestamps are UTC ISO. A session is the Madrid calendar day, including DST.
            # Filter SQL by explicit UTC boundaries rather than substring of timestamp.
            start=datetime.fromisoformat(session_day).replace(tzinfo=zone).astimezone(timezone.utc).isoformat()
            from datetime import timedelta
            end=(datetime.fromisoformat(session_day)+timedelta(days=1)).replace(tzinfo=zone).astimezone(timezone.utc).isoformat()
            fill_counts('session','WHERE day=?',(session_day,),'WHERE time>=? AND time<?',(start,end))
            if self.cycle.events:
                ids=tuple(self.cycle.events)
                clause='WHERE correlation IN ('+','.join('?' for _ in ids)+')'
                # Individual scans are bounded. Guard malformed legacy data from SQLite's variable limit.
                if len(ids)<=900:fill_counts('cycle',clause,ids,clause,ids)
            usage={'eligible':0,'shadow':0,'test':0}
            for row in db.execute(f'SELECT {kind} k,COUNT(*) n FROM model_calls WHERE day=? GROUP BY k',(today,)):
                if row['k'] in usage:usage[row['k']]=row['n']
            usage['total']=sum(usage.values());usage['limit']=config.llm_daily_calls
            usage['remaining']=max(0,usage['limit']-usage['total'])
            usage['shadow_limit']=min(3,max(0,usage['limit']-1))
            usage['day']=today
            reviews=[]
            if {'kind', 'detail'} <= kinds:
                for row in db.execute("SELECT time,decision,detail FROM model_calls WHERE kind='shadow' ORDER BY id DESC LIMIT 20"):
                    reviews.append(dict(row))
            # Keep recent days only; timestamp order ensures finished earlier sessions won't recur.
            for old in sorted(self.days)[:-3]:self.days.pop(old,None)
            return out,usage,reviews
