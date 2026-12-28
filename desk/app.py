"""Local interactive demo-wallet controller. No funded-wallet access or real execution."""
import argparse, json, math, secrets, threading, time, uuid, webbrowser, re, hmac, sqlite3
import os
import subprocess
from pathlib import Path
from dataclasses import asdict,replace
from datetime import datetime,timezone
from zoneinfo import ZoneInfo
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import urlparse
from .core import Config,Desk,Logger,Tick,Filter,STRATEGIES
from .engine_log import log_engine_failure
from .fx import reference
from .locking import acquire
from .market import MarketUnavailable, paper_cycle
from .fixtures import ticks
from . import parallel
from .model import review,review_shadow
from .diagnostics import Diagnostics
from .web import snapshot,profile_summary
from .wallet_watch import watch,valid_pubkey

HTML=Path(__file__).with_name('app.html')
def now(): return datetime.now(timezone.utc).isoformat()
def local_day(c):
    return datetime.now(timezone.utc).astimezone(ZoneInfo(c.timezone)).date().isoformat()
def paper_settings(body,config):
    # Explicit whitelist: frontend cannot mutate capital, FX, safety gates or daily loss.
    changes={}
    if 'strategy' in body:
        if body['strategy'] not in STRATEGIES:raise ValueError('Unknown paper strategy.')
        changes['strategy']=body['strategy']
    for field in ('profit_lock','hwm_drawdown'):
        if field in body:
            value=body[field]
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or not 0<=value<1:
                raise ValueError('Profit cap and equity drawdown must be fractions between 0 and 1.')
            changes[field]=float(value)
    if 'loss_streak_limit' in body:
        if type(body['loss_streak_limit']) is not int or body['loss_streak_limit'] not in (0,3):
            raise ValueError('Loss streak threshold must be disabled or three consecutive losses.')
        changes['loss_streak_limit']=body['loss_streak_limit']
    if 'cooldown_seconds' in body:
        if type(body['cooldown_seconds']) is not int or body['cooldown_seconds']!=10800:
            raise ValueError('Cooldown duration is three hours.')
        changes['cooldown_seconds']=body['cooldown_seconds']
    return replace(config,**changes)

def shadow_setting(body,profile):
    enabled=body.get('shadow_enabled',profile.get('shadow_enabled',False))
    if type(enabled) is not bool:raise ValueError('Shadow Analyst requires an explicit on/off choice.')
    if enabled and (profile['mode']!='paper' or profile['config']['llm_provider']=='none'):
        raise ValueError('Shadow Analyst requires an API model in Market Paper.')
    return enabled

def atomic_json(path,body):
    temp=path.with_suffix('.tmp')
    temp.write_text(json.dumps(body,indent=2),encoding='utf-8')
    temp.replace(path)

class Controller:
    def __init__(self,root,cycle=paper_cycle,fx=reference,training_delay=1.2):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
        self.comparison_root = self.root.parent / 'parallel' if self.root.name == 'wallets' else self.root / 'parallel'
        self.comparing = False
        self.resume_monitor = False
        self.comparison = None
        self.focus = 'adaptive'
        self.cycle=cycle;self.fx=fx;self.training_delay=training_delay
        self.lock=threading.RLock()
        self.thread=None;self.stop_event=threading.Event();self.paused=threading.Event()
        self.selected=None;self.key=None;self.tested=False
        self.phase='STOPPED';self.last_cycle=None;self.next_cycle=None
        self.last_error=None;self.cycle_count=0;self.cycle_observations=0
        self.connected_models={}
        self.diagnostics=None;self.last_feed_health=None
        self.wallet_read_lock=threading.Lock();self.wallet_read_last=0.0
    def _active(self): return self.thread is not None and self.thread.is_alive()
    def _path(self,ident):
        if not isinstance(ident,str) or not re.fullmatch(r'[a-f0-9]{32}',ident): raise ValueError('Invalid demo wallet')
        p=self.root/ident
        if not p.is_dir() or not (p/'profile.json').is_file(): raise ValueError('Demo wallet does not exist')
        return p
    def _profile(self,ident):
        profile=json.loads((self._path(ident)/'profile.json').read_text(encoding='utf-8'))
        # Defaults normalize old profiles while Desk independently verifies their journal.
        profile['config']=asdict(Config(**profile['config']))
        profile.setdefault('shadow_enabled',False)
        return profile
    def _db(self,ident): return self._path(ident)/'journal.sqlite'
    def profiles(self):
        out=[]
        for p in self.root.iterdir():
            if p.is_dir() and re.fullmatch(r'[a-f0-9]{32}',p.name) and (p/'profile.json').exists():
                profile=self._profile(p.name)
                try:
                    profile.update(profile_summary(p/'journal.sqlite'))
                except Exception:
                    profile['equity']=None;profile['positions']=None
                out.append(profile)
        return sorted(out,key=lambda a:a['created'],reverse=True)
    def create(self,body):
        with self.lock:
            if self._active(): raise ValueError('Stop the current engine before creating another wallet.')
            name=body.get('name','').strip()
            if not 1<=len(name)<=60: raise ValueError('Enter a wallet name (1–60 characters).')
            mode=body.get('mode')
            if mode not in ('paper','practice'): raise ValueError('Only Market Paper and Practice are available.')
            capital=float(body.get('capital',50))
            if not math.isfinite(capital) or not 1<=capital<=1000000: raise ValueError('Virtual capital must be between EUR 1 and EUR 1,000,000.')
            provider=body.get('provider','none');model=body.get('model','').strip()
            if provider not in ('none','openai','deepseek'): raise ValueError('Unknown model provider.')
            if provider!='none' and not re.fullmatch(r'[A-Za-z0-9._:/-]{1,120}',model): raise ValueError('Enter the exact model ID from your provider.')
            limit=int(body.get('daily_calls',10))
            if not 1<=limit<=100: raise ValueError('Model calls must be between 1 and 100 per day.')
            if mode=='practice' and provider!='none': raise ValueError('Practice uses the deterministic analyst. Create a Market Paper wallet for an API model.')
            try: rate,day=self.fx() if mode=='paper' else (1,'PRACTICE-FICTIONAL')
            except Exception: raise ValueError('Could not get the current ECB exchange reference. Try again when online.') from None
            config=Config(initial_cash=capital,currency='EUR',usd_per_unit=rate,fx_date=day,
                          llm_provider=provider,llm_model=model if provider!='none' else '',llm_daily_calls=limit)
            config=paper_settings(body,config)
            profile=dict(mode=mode,config=asdict(config))
            shadow=shadow_setting(body,profile)
            ident=uuid.uuid4().hex;path=self.root/ident;path.mkdir()
            d=Desk(path/'journal.sqlite',config,'paper' if mode=='paper' else 'replay')
            d.db.close()
            profile=dict(id=ident,name=name,mode=mode,created=now(),config=asdict(config),shadow_enabled=shadow)
            atomic_json(path/'profile.json',profile)
            self.select(ident)
            return self.status()
    def select(self,ident):
        with self.lock:
            if self.comparing:
                if ident not in parallel.RULES:
                    raise ValueError('Choose an active comparison strategy.')
                self.focus = ident
                return self.status()
            if self._active(): raise ValueError('Stop the engine before switching wallets.')
            self._profile(ident)
            self.selected=ident;self.key=None;self.tested=False
            self.phase='STOPPED';self.last_cycle=None;self.next_cycle=None;self.last_error=None
            self.cycle_count=0;self.cycle_observations=0
            self.paused.clear();self.diagnostics=Diagnostics();self.last_feed_health=None
            return self.status()
    def configure(self,body):
        with self.lock:
            if self._active():raise ValueError('Stop the engine before editing settings.')
            if not self.selected:raise ValueError('Select a wallet first.')
            ident=self.selected;profile=self._profile(ident)
            current=Config(**profile['config']);updated=paper_settings(body,current)
            shadow=shadow_setting(body,profile)
            path=self._db(ident);writer=acquire(path);d=None
            try:
                # A writer lock also prevents another app process from racing settings.
                d=Desk(path,current,'paper' if profile['mode']=='paper' else 'replay')
                if d.s['positions']:raise ValueError('Settings require a flat simulated wallet.')
                changed=updated!=current
                if changed and (d.s.get('day') or d.s.get('lock') or d.db.execute('SELECT 1 FROM observations LIMIT 1').fetchone() or d.db.execute('SELECT 1 FROM trades LIMIT 1').fetchone()):
                    raise ValueError('This journal has trading history. Create a new demo wallet to change strategy or risk rules.')
                profile['config']=asdict(updated);profile['shadow_enabled']=shadow
                old_config=d.s['config']
                try:
                    with d.db:
                        if changed:
                            d.s['config']=asdict(updated)
                            d.save()
                        atomic_json(self._path(ident)/'profile.json',profile)
                except Exception:
                    d.s['config']=old_config
                    # If the profile was replaced but database commit failed, preserve the old rules.
                    profile['config']=asdict(current)
                    atomic_json(self._path(ident)/'profile.json',profile)
                    raise
            finally:
                if d:d.db.close()
                writer.close()
            return self.status()
    def set_key(self,key):
        with self.lock:
            if self._active(): raise ValueError('Stop the engine before changing model credentials.')
            if not self.selected: raise ValueError('Select a wallet first.')
            config=Config(**self._profile(self.selected)['config'])
            if config.llm_provider=='none': raise ValueError('This wallet uses the deterministic analyst.')
            if not isinstance(key,str) or not 8<=len(key.strip())<=500: raise ValueError('Enter a valid-length provider API key.')
            self.key=key.strip();self.tested=False
            return self.status()
    def clear_key(self):
        with self.lock:
            if self._active(): raise ValueError('Stop the engine before clearing the model key.')
            self.key=None;self.tested=False
            return self.status()
    def test_key(self):
        with self.lock:
            if self._active(): raise ValueError('Stop the engine before testing credentials.')
            if not self.selected or not self.key: raise ValueError('Enter the model key first.')
            c=Config(**self._profile(self.selected)['config'])
            if c.llm_provider=='none': raise ValueError('No model provider configured.')
            # Explicitly requested test. No wallet address, token identity or balance sent.
            t=Tick('connection-test',now(),'TEST','TEST','synthetic',1,100000,50000,5,True,True,True,.15,True,'synthetic',True)
            # Tests consume the same persistent per-wallet API-call budget as review and shadow.
            path=self._db(self.selected);writer=acquire(path);d=None
            try:
                d=Desk(path,c,'paper')
                day=local_day(c)
                rowid=self._reserve_call(d,day,now(),str(uuid.uuid4()),'test')
                if rowid is None:raise ValueError('Daily model call budget reached; try tomorrow.')
                result=review(t,c,api_key=self.key)
                with d.db:d.db.execute('UPDATE model_calls SET decision=? WHERE id=?',(result,rowid))
            finally:
                if d:d.db.close()
                writer.close()
            self.tested=result in ('ALLOW','VETO')
            self.connected_models[self.selected]=result
            return dict(ok=self.tested,status=result,**self.status())
    def start_comparison(self, *, resume_only=False):
        with self.lock:
            if self._active():
                raise ValueError('Stop the current engine before comparing strategies.')
            # Retrying a failed resume must never fall back to creating missing journals.
            resume_only = resume_only or (self.comparing and self.resume_monitor)
            self.comparing = True
            self.resume_monitor = resume_only
            self.comparison_diagnostics = {name: Diagnostics() for name in parallel.RULES}
            self.key = None
            self.tested = False
            self.comparison = None
            self.stop_event = threading.Event()
            self.paused.clear()
            self.phase = 'OPENING COMPARISON'
            self.last_error = self.last_cycle = self.next_cycle = None
            self.cycle_count = self.cycle_observations = 0
            self.thread = threading.Thread(target=self._compare, args=(resume_only,), daemon=True, name='comparison')
            self.thread.start()
            return self.status()

    def leave_comparison(self):
        with self.lock:
            if self._active():
                raise ValueError('Stop monitoring all strategies before returning.')
            self.comparing = False
            self.comparison = None
            self.paused.clear()
            self.phase = 'STOPPED'
            self.last_error = self.last_cycle = self.next_cycle = None
            self.cycle_count = self.cycle_observations = 0
            return self.status()

    def _compare(self, resume_only=False):
        root = self.comparison_root
        try:
            with parallel.portfolios(root, resume_only=resume_only) as desks:
                for desk in desks.values():
                    desk.entry_allowed = lambda: not self.paused.is_set() and not self.stop_event.is_set()
                summary = parallel.report(desks, {}, 'starting')
                while True:
                    with self.lock:
                        self.comparison = summary
                        if self.stop_event.is_set():
                            break
                        if summary['status'] != 'starting':
                            self.last_cycle = summary['time']
                            self.cycle_count += 1
                            self.cycle_observations = summary.get('discovered', 0)
                            self.phase = 'WAITING FOR NEXT SCAN'
                            self.next_cycle = time.time() + 60
                    if self.next_cycle and self.stop_event.wait(60):
                        break
                    self.phase = 'SCANNING LIVE MARKET'
                    self.next_cycle = None
                    summary = parallel.run_cycle(root, desks)
        except Exception as exc:
            self.phase = 'ERROR'
            hint = ('Check saved settings, all three journals and other launchers.' if resume_only
                    else 'Check ECB access and close any other comparison launcher.')
            self.last_error = f'Comparison stopped ({type(exc).__name__}). {hint}'
            log_engine_failure(self.root, exc)
        finally:
            self.next_cycle = None
            if self.phase != 'ERROR':
                self.phase = 'STOPPED'

    def _comparison_status(self):
        summary = self.comparison
        wallets = []
        data = profile = None
        if summary:
            for name, result in summary['strategies'].items():
                wallets.append(dict(id=name, name=name.title(), mode='paper', equity=result['equity_eur']))
            path = self.comparison_root / (self.focus + '.sqlite')
            data = snapshot(path)
            config = Config(**data['state']['config'])
            profile = dict(id=self.focus, name=self.focus.title(), mode='paper', config=asdict(config),
                           shadow_enabled=False)
            diag = self.comparison_diagnostics[self.focus]
            data['funnel'], data['model_usage'], data['shadow_reviews'] = diag.collect(path, config, data['state'])
            data['latest_feed_health'] = summary.get('feed_health', {})
        return dict(comparing=True, comparison=summary, wallets=wallets, selected=profile,
                    resume_monitor=self.resume_monitor,
                    data=data, active=self._active(), paused=self.paused.is_set(), phase=self.phase,
                    last_cycle=self.last_cycle, next_cycle=self.next_cycle, error=self.last_error,
                    cycles=self.cycle_count, cycle_observations=self.cycle_observations,
                    server_time=now(), live_enabled=False)

    def start(self):
        with self.lock:
            if self._active(): raise ValueError('Engine is already running.')
            if not self.selected: raise ValueError('Create or select a demo wallet first.')
            profile=self._profile(self.selected);c=Config(**profile['config'])
            if c.llm_provider!='none' and not self.key: raise ValueError('Load the model API key or create a deterministic wallet.')
            self.stop_event=threading.Event();self.paused.clear()
            self.last_error=None;self.phase='STARTING';self.next_cycle=None
            self.thread=threading.Thread(target=self._worker,args=(profile,self.key),daemon=True,name='paper-engine')
            self.thread.start()
            return self.status()
    def pause(self):
        with self.lock:
            if not self._active(): raise ValueError('Start the engine first.')
            self.paused.set()
            return self.status()
    def resume(self):
        with self.lock:
            if not self._active(): raise ValueError('Start the engine first.')
            self.paused.clear()
            return self.status()
    def stop(self,ack=False):
        with self.lock:
            if not self._active(): return self.status()
            if self.comparing and not ack:
                raise ValueError('Confirm stopping all three portfolios.')
            if not self.comparing and not ack and snapshot(self._db(self.selected))['state']['positions']:
                raise ValueError('Open simulated positions will not be monitored after stopping. Confirm stop, or use Pause entries to keep risk monitoring.')
            # Prevent new entries immediately; current event may finish if already committed.
            self.paused.set();self.stop_event.set();self.phase='STOPPING';self.next_cycle=None
            return self.status()
    @staticmethod
    def _reserve_call(d,day,stamp,correlation,kind,reserve=0):
        # Record an attempted request before making it. Failures still use budget.
        with d.db:
            count=d.db.execute('SELECT COUNT(*) FROM model_calls WHERE day=?',(day,)).fetchone()[0]
            if count>=d.c.llm_daily_calls-reserve:return None
            return d.db.execute("INSERT INTO model_calls(day,time,correlation,decision,kind) VALUES(?,?,?,'ATTEMPTED',?)",
                                (day,stamp,correlation,kind)).lastrowid

    def _perform_shadow(self,d,p,key,samples):
        if not p.get('shadow_enabled') or not key or d.c.llm_provider=='none' or not samples or self.stop_event.is_set():
            return
        day=local_day(d.c)
        previous=d.db.execute("SELECT COUNT(*) n,MAX(time) last FROM model_calls WHERE day=? AND kind='shadow'",(day,)).fetchone()
        if previous['n']>=min(3,max(0,d.c.llm_daily_calls-1)):return
        if previous['last'] and (datetime.now(timezone.utc)-datetime.fromisoformat(previous['last'])).total_seconds()<1800:return
        # Select one rejected candidate, favouring a detailed snapshot, then a distinct token.
        history=set()
        for row in d.db.execute("SELECT o.body FROM model_calls m JOIN observations o ON o.id=m.correlation WHERE m.day=? AND m.kind='shadow'",(day,)):
            history.add(json.loads(row['body'])['mint'])
        candidates=[t for t in samples if t.mint not in history]
        if not candidates:return
        t=max(candidates,key=lambda x:(x.source=='GeckoTerminal/market-paper-v2',sum(v is not None for v in (x.holder_fraction,x.lp_protected,x.mint_revoked,x.freeze_revoked)),x.volume_h1))
        rowid=self._reserve_call(d,day,now(),t.event_id,'shadow',reserve=1)
        if rowid is None:return
        verdict,detail=review_shadow(t,d.c,api_key=key)
        with d.db:
            d.db.execute('UPDATE model_calls SET decision=?,detail=? WHERE id=?',(verdict,detail,rowid))
            Logger.event(d.db,now(),'SHADOW',f'Diagnostic only: {verdict}'+(': '+detail if detail else ''),t.event_id)
    def _worker(self,p,key):
        ident=p['id'];d=None;writer=None
        try:
            path=self._db(ident)
            writer=acquire(path)
            d=Desk(path,Config(**p['config']),'paper' if p['mode']=='paper' else 'replay',model_key=key)
            d.entry_allowed=lambda:not self.paused.is_set() and not self.stop_event.is_set()
            if p['mode']=='practice':
                self.phase='PRACTICE RUN'
                run=uuid.uuid4().hex[:8]
                # Each run is a new labeled, synthetic scenario. Keep any open synthetic token
                # from a stopped run in its own historical account, never silently merge.
                if d.s['positions']:
                    raise ValueError('This practice run has unresolved synthetic positions. Create a fresh practice wallet.')
                for t in ticks():
                    if self.stop_event.is_set():break
                    sample=replace(t,event_id=run+'-'+t.event_id,time=now(),mint=run+'-'+t.mint,
                                   name=t.name+' (fictional)',source='synthetic-practice')
                    d.process(sample);self.cycle_observations+=1
                    if self.stop_event.wait(self.training_delay): break
                self.cycle_count+=1;self.last_cycle=now()
                if not self.stop_event.is_set(): self.phase='PRACTICE COMPLETE'
            else:
                while not self.stop_event.is_set():
                    self.phase='SCANNING LIVE MARKET';self.next_cycle=None
                    observed=0;scan_id=None;shadow_samples=[]
                    try:
                        for t in self.cycle(d.c,d.s['positions'],d.s['marks']):
                            if self.stop_event.is_set(): break
                            processed=d.process(t);observed+=1
                            e=t.evidence or {};scan_id=e.get('scan_id') or scan_id
                            if e.get('feed_health'):self.last_feed_health=e['feed_health']
                            if p.get('shadow_enabled') and processed and e.get('kind')!='held' and t.source in ('GeckoTerminal/public-discovery','GeckoTerminal/market-paper-v2'):
                                # Query the deterministic filter; this cannot authorize or affect an entry.
                                if Filter.reasons(t,d.c):shadow_samples.append(t)
                        if not self.stop_event.is_set():
                            self._perform_shadow(d,p,key,shadow_samples)
                            with d.db: Logger.event(d.db,now(),'SCOUT',f'Market cycle completed: {observed} observations; simulated orders only',scan_id)
                            self.last_error=None
                            self.last_cycle=now();self.cycle_count+=1;self.cycle_observations=observed
                    except MarketUnavailable as exc:
                        self.last_error='Market cycle unavailable ('+type(exc).__name__+'); no data fabricated.'
                        self.last_feed_health=exc.health
                        with d.db: Logger.event(d.db,now(),'SCOUT',self.last_error)
                    if self.stop_event.is_set():break
                    self.phase='WAITING FOR NEXT SCAN' if not self.last_error else 'RETRY WAIT'
                    self.next_cycle=time.time()+60
                    self.stop_event.wait(60)
        except Exception as exc:
            self.phase='ERROR'
            self.last_error='Engine stopped ('+type(exc).__name__+'). Monitoring stopped. Check the engine log before restarting.'
            log_engine_failure(self.root, exc)
        finally:
            if d: d.db.close()
            if writer: writer.close()
            self.next_cycle=None
            if self.phase not in ('ERROR','PRACTICE COMPLETE'): self.phase='STOPPED'
    def watch_public(self,address):
        if not valid_pubkey(address): raise ValueError('Enter a valid Solana public address (not a private key).')
        with self.wallet_read_lock:
            if time.monotonic()-self.wallet_read_last<5:raise ValueError('Please wait a few seconds before refreshing the public wallet.')
            self.wallet_read_last=time.monotonic()
            # Do not persist the address, holdings or responses, nor pass them to the model.
            return watch(address)
    def status(self):
        with self.lock:
            if self.comparing:
                return self._comparison_status()
            p=self._profile(self.selected) if self.selected else None
            data=snapshot(self._db(self.selected)) if self.selected else None
            active=self._active()
            editable=False;shadow_editable=False
            if data:
                if self.diagnostics is None:self.diagnostics=Diagnostics()
                data['funnel'],data['model_usage'],data['shadow_reviews']=self.diagnostics.collect(self._db(self.selected),Config(**p['config']),data['state'])
                if self.last_feed_health is not None:data['latest_feed_health']=self.last_feed_health
                shadow_editable=not active and not data['state']['positions']
                editable=shadow_editable and not data['state'].get('day') and not data['state'].get('lock') and data['observation_count']==0 and not data['trades']
            return dict(wallets=self.profiles(),selected=p,active=active,paused=self.paused.is_set(),
                        settings_editable=editable,shadow_editable=shadow_editable,phase=self.phase,last_cycle=self.last_cycle,next_cycle=self.next_cycle,
                        error=self.last_error,cycles=self.cycle_count,cycle_observations=self.cycle_observations,
                        model_key_loaded=bool(self.key),model_tested=self.tested,data=data,
                        server_time=now(),live_enabled=False)

    def report(self):
        # Deliberately exclude API credentials, Phantom public-address monitor responses,
        # complete position marks, and model-generated detail. This is a compact summary.
        status=self.status()
        if status.get('comparison'):
            return status['comparison']
        if not status['selected']:raise ValueError('Select a demo wallet first.')
        data=status['data'];state=data['state']
        return dict(version='0.5',created=now(),paper_only=True,
            wallet=dict(name=status['selected']['name'],mode=status['selected']['mode'],
                        config=status['selected']['config'],shadow_enabled=status['selected']['shadow_enabled']),
            engine=dict(phase=status['phase'],cycles=status['cycles'],active=status['active'],error=status['error']),
            risk={k:state.get(k) for k in ('day','baseline','cash','lock','day_hwm','loss_streak','cooldown_until','equity_stale')},
            funnel=data['funnel'],model_usage=data['model_usage'],feed_health=data['latest_feed_health'],
            scan_summary=data['latest_scan_summary'],trade_totals=data['trade_totals'],
            max_drawdown=data['max_drawdown'],sessions=data['sessions'])

def make_handler(controller,token,port):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass # no request bodies or secrets in logs
        def _host(self):
            return self.headers.get('Host','') in (f'127.0.0.1:{port}',f'localhost:{port}')
        def send(self,status,payload,kind='application/json; charset=utf-8',download_name=None):
            body=payload if isinstance(payload,bytes) else json.dumps(payload,allow_nan=False).encode()
            self.send_response(status);self.send_header('Content-Type',kind)
            self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Referrer-Policy','no-referrer');self.send_header('X-Frame-Options','DENY')
            self.send_header('Content-Security-Policy',"default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            if download_name:self.send_header('Content-Disposition','attachment; filename="'+download_name+'"')
            self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
        def do_GET(self):
            if not self._host():self.send(403,{'error':'Local host required.'});return
            if self.path=='/':
                self.send(200,HTML.read_bytes().replace(b'__CSRF__',token.encode()),'text/html; charset=utf-8')
            elif self.path=='/api/status':
                try:self.send(200,controller.status())
                except Exception:self.send(500,{'error':'Local journal unavailable. Try again.'})
            elif self.path=='/api/report':
                # Require the local app token, preventing arbitrary external-page downloads.
                if not hmac.compare_digest(self.headers.get('X-Desk-CSRF',''),token):
                    self.send(403,{'error':'Local application authorization required.'});return
                try:self.send(200,controller.report(),download_name='paper-diagnostics.json')
                except ValueError as exc:self.send(400,{'error':str(exc)})
                except Exception:self.send(500,{'error':'Local journal unavailable. Try again.'})
            else:self.send(404,{'error':'Unknown endpoint'})
        def do_POST(self):
            supplied=self.headers.get('X-Desk-CSRF','')
            origin=self.headers.get('Origin')
            if not self._host() or origin not in (None,f'http://127.0.0.1:{port}',f'http://localhost:{port}') or not hmac.compare_digest(supplied,token):
                self.send(403,{'error':'Local application authorization required.'});return
            try:
                if self.headers.get_content_type()!='application/json': raise ValueError('JSON required')
                length=int(self.headers.get('Content-Length',0))
                if not 0<length<=16000: raise ValueError('Invalid request size')
                body=json.loads(self.rfile.read(length))
                if not isinstance(body,dict):raise ValueError('JSON object required')
                actions={'/api/comparison/start':controller.start_comparison,
                         '/api/comparison/leave':controller.leave_comparison,
                         '/api/wallet/create':lambda:controller.create(body),
                         '/api/wallet/select':lambda:controller.select(body.get('id')),
                         '/api/wallet/settings':lambda:controller.configure(body),
                         '/api/wallet/watch':lambda:controller.watch_public(body.get('address')),
                         '/api/model/key':lambda:controller.set_key(body.get('key')),
                         '/api/model/clear':controller.clear_key,
                         '/api/model/test':controller.test_key,
                         '/api/engine/start':controller.start,'/api/engine/pause':controller.pause,
                         '/api/engine/resume':controller.resume,
                         '/api/engine/stop':lambda:controller.stop(body.get('ack') is True)}
                if self.path not in actions:self.send(404,{'error':'Disabled or unknown operation'});return
                with controller.lock:
                    if controller.comparing and self.path not in {
                        '/api/comparison/start', '/api/comparison/leave', '/api/wallet/select',
                        '/api/wallet/watch', '/api/engine/pause', '/api/engine/resume', '/api/engine/stop'
                    }:
                        raise ValueError('Return to single wallet mode first.')
                    result = actions[self.path]()
                self.send(200,result)
            except (ValueError,TypeError,KeyError) as exc:
                # Validation text is generated locally. Avoid reflecting arbitrary exception data.
                msg=str(exc) if isinstance(exc,ValueError) and not isinstance(exc,json.JSONDecodeError) else 'Invalid request.'
                if len(msg)>250:msg='Invalid request.'
                self.send(400,{'error':msg})
            except Exception:
                self.send(500,{'error':'Local operation failed. No live order was placed.'})
    return Handler

def open_dashboard(url: str) -> None:
    """Prefer installed Chrome on Windows. Jarvis reuses the actual profile via --no-browser."""
    try:
        if os.name == 'nt':
            for key in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA'):
                folder = os.environ.get(key)
                if folder:
                    chrome = Path(folder) / 'Google/Chrome/Application/chrome.exe'
                    if chrome.is_file():
                        subprocess.Popen([str(chrome), url])
                        return
        if webbrowser.open(url):
            return
    except (OSError, webbrowser.Error):
        pass
    print('Browser unavailable. Open the printed address in the Chrome profile with Phantom.', flush=True)


def main():
    parser=argparse.ArgumentParser(description='Solana Desk interactive paper-only application')
    parser.add_argument('--root',default='data/wallets')
    parser.add_argument('--port',type=int,default=8765)
    parser.add_argument('--no-browser',action='store_true')
    parser.add_argument('--resume-comparison', action='store_true',
                        help='Start the existing three paper journals on the requested port only')
    args=parser.parse_args()
    controller=Controller(args.root)
    if not args.resume_comparison:
        wallets=controller.profiles()
        if wallets: controller.select(wallets[0]['id'])
    token=secrets.token_urlsafe(32)
    server=None
    attempts = 1 if args.resume_comparison else 10
    for port in range(args.port,min(args.port+attempts,65536)):
        try:
            server=ThreadingHTTPServer(('127.0.0.1',port),make_handler(controller,token,port))
            break
        except OSError: continue
    if server is None: raise RuntimeError('No available localhost port. Close an older desk and retry.')
    print(f'Open http://127.0.0.1:{port} — virtual wallets only. Ctrl+C exits.',flush=True)
    try:
        if args.resume_comparison:
            controller.start_comparison(resume_only=True)
        if not args.no_browser:
            open_dashboard(f'http://127.0.0.1:{port}')
        server.serve_forever()
    except KeyboardInterrupt:pass
    finally:
        controller.stop_event.set();controller.paused.set()
        if controller.thread:controller.thread.join(timeout=20)
        server.server_close()
if __name__=='__main__':main()
