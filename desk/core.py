"""Paper-only event pipeline. There are deliberately no wallet or order APIs."""
from dataclasses import dataclass, asdict
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
import json, math, sqlite3, uuid

STRATEGIES = ("adaptive", "trend", "recovery", "momentum", "pullback")

@dataclass(frozen=True)
class Config:
    initial_cash: float = 1000.0
    position_fraction: float = .10
    total_fraction: float = .30
    stop_loss: float = .08
    activation: float = .15
    trailing: float = .10
    profit_lock: float | None = .25
    loss_lock: float = .03
    min_volume: float = 40000
    min_liquidity: float = 20000
    max_holder_fraction: float = .25
    fee_rate: float = .003
    fixed_fee: float = .10
    base_slippage: float = .002
    max_entry_slippage: float = .03
    stale_seconds: int = 180
    timezone: str = 'Europe/Madrid'
    version: str = 'paper-baseline-2'
    currency: str = 'USD'
    usd_per_unit: float = 1.0
    fx_date: str = 'USD'
    llm_provider: str = 'none'
    llm_model: str = ''
    llm_daily_calls: int = 10
    strategy: str = 'momentum'
    hwm_drawdown: float = 0.0
    loss_streak_limit: int = 0
    cooldown_seconds: int = 10800

    def __post_init__(self):
        if not math.isfinite(self.initial_cash) or self.initial_cash<=0:
            raise ValueError('initial_cash must be positive')
        for field in ('position_fraction','total_fraction','stop_loss','activation','trailing','loss_lock','max_holder_fraction','fee_rate','base_slippage','max_entry_slippage'):
            value=getattr(self,field)
            if not math.isfinite(value) or not 0<value<1:
                raise ValueError(field+' must be between zero and one')
        if self.profit_lock is not None and (not valid_number(self.profit_lock) or not 0<=self.profit_lock<1):
            raise ValueError('profit_lock must be zero (disabled), null, or a fraction below one')
        if not valid_number(self.hwm_drawdown) or not 0<=self.hwm_drawdown<1:
            raise ValueError('hwm_drawdown must be zero (disabled) or a fraction below one')
        if self.strategy not in STRATEGIES:
            raise ValueError('Unsupported strategy')
        if type(self.loss_streak_limit) is not int or not 0<=self.loss_streak_limit<=100:
            raise ValueError('loss_streak_limit must be an integer from zero (disabled) to 100')
        if type(self.cooldown_seconds) is not int or self.cooldown_seconds<10800:
            raise ValueError('cooldown_seconds must be at least three hours (10800 seconds)')
        if self.position_fraction>self.total_fraction:
            raise ValueError('position allocation must not exceed portfolio allocation')
        if not all(math.isfinite(x) and x>=0 for x in (self.fixed_fee,self.min_liquidity,self.min_volume)):
            raise ValueError('Fees and market limits must be nonnegative')
        if self.stale_seconds<1: raise ValueError('stale_seconds must be positive')
        ZoneInfo(self.timezone)
        if self.currency not in ('USD','EUR') or not math.isfinite(self.usd_per_unit) or self.usd_per_unit<=0:
            raise ValueError('Invalid account FX configuration')
        if self.currency=='USD' and self.usd_per_unit!=1: raise ValueError('USD conversion must be 1')
        if self.llm_provider not in ('none','openai','deepseek') or not 1<=self.llm_daily_calls<=100:
            raise ValueError('Invalid model configuration')
        if self.llm_provider!='none' and not self.llm_model: raise ValueError('Specify a model ID')

@dataclass(frozen=True)
class Tick:
    event_id: str
    time: str
    mint: str
    name: str
    dex: str
    price: float
    liquidity: float
    volume_h1: float
    momentum_h1: float
    mint_revoked: bool | None
    freeze_revoked: bool | None
    lp_protected: bool | None
    holder_fraction: float | None
    transfer_clear: bool | None
    source: str = 'synthetic'
    sellable: bool | None = None
    pool: str | None = None
    evidence: dict | None = None
    momentum_m5: float | None = None
    momentum_h6: float | None = None

    @property
    def dt(self):
        value = datetime.fromisoformat(self.time.replace('Z','+00:00'))
        if value.tzinfo is None:
            raise ValueError('Timestamp must include a timezone')
        return value

def valid_number(x):
    return isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x)

class Scout:
    @staticmethod
    def validate(t):
        if not t.event_id or not t.mint:
            raise ValueError('Missing event ID or token mint')
        if not all(valid_number(x) for x in (t.price,t.liquidity,t.volume_h1,t.momentum_h1)):
            raise ValueError('Missing or non-finite market data')
        if t.price <= 0 or t.liquidity < 0 or t.volume_h1 < 0:
            raise ValueError('Invalid price, liquidity, or volume')
        _ = t.dt

class Filter:
    @staticmethod
    def reasons(t,c):
        problems=[]
        if t.source=='GeckoTerminal/public-discovery' and t.evidence and t.evidence.get('prefilter'):
            return ['not checked: '+t.evidence['prefilter']]
        for value,label in [
            (t.mint_revoked,'mint authority revocation'),
            (t.freeze_revoked,'freeze authority revocation'),
            (t.lp_protected,'pool-specific liquidity protection'),
            (t.transfer_clear,'transfer restrictions')]:
            if value is not True:
                problems.append(('unknown: ' if value is None else 'failed: ')+label)
        if t.sellable is not True:
            status=(t.evidence or {}).get('quote_status')
            labels={'not_reached':'not checked: sell-side route',
                    'buy_probe_failed':'failed: buy-side route',
                    'sell_probe_failed':'failed: sell-side route',
                    'roundtrip_failed':'failed: round-trip quote cost',
                    'error':'unknown: sell-side route (quote error)'}
            problems.append(labels.get(status,('unknown: ' if t.sellable is None else 'failed: ')+'sell-side liquidity'))
        if (t.evidence or {}).get('price_fresh') is False:
            problems.append('unknown: fresh market observation')
        if not valid_number(t.holder_fraction) or not 0 <= t.holder_fraction <= 1:
            problems.append('unknown: holder concentration (unverified)')
        elif t.holder_fraction>c.max_holder_fraction:
            problems.append('failed: holder concentration above limit')
        if t.volume_h1<c.min_volume: problems.append('insufficient hourly volume')
        if t.liquidity<c.min_liquidity: problems.append('insufficient liquidity')
        return problems

def signal_name(strategy: str, hourly: float) -> str:
    """Adaptive selects a single hypothesis. Each branch can still reject."""
    if strategy == 'adaptive':
        return 'trend' if hourly >= 0 else 'recovery'
    return strategy


def confirmation_failures(t: Tick, signal: str) -> list[str]:
    """Separate overlapping returns into consecutive 5h, 55m and 5m windows."""
    h6, h1, m5 = t.momentum_h6, t.momentum_h1, t.momentum_m5
    if not all(valid_number(r) and r > -100 for r in (h6, h1, m5)):
        return ['missing or invalid 6h, 1h or 5m return']
    prior_hours = 100 * (h6 - h1) / (100 + h1)
    prior_minutes = 100 * (h1 - m5) / (100 + m5)
    reasons = []
    if not 2 <= prior_hours <= 40:
        reasons.append('prior 5h trend outside +2% to +40%')
    if not 0.5 <= m5 <= 4:
        reasons.append('last 5m confirmation outside +0.5% to +4%')
    if signal == 'trend':
        if not 1 <= prior_minutes <= 10:
            reasons.append('prior 55m trend outside +1% to +10%')
    else:
        if not -8 <= prior_minutes <= -2:
            reasons.append('prior 55m dip outside -8% to -2%')
        if h1 >= 0 or h6 <= 0:
            reasons.append('recovery requires a negative hour and positive 6h return')
    return reasons


class Analyst:
    @staticmethod
    def score(t,c):
        # Predeclared signal hypotheses for comparison, not validated strategies.
        score = t.momentum_h1
        reasons = []
        if c.strategy in ('adaptive', 'trend', 'recovery'):
            return score, confirmation_failures(t, signal_name(c.strategy, score))
        if c.strategy=='momentum':
            if not 1 <= score <= 20: reasons.append('outside baseline momentum range (1–20%)')
        else:
            # Rebound after an hourly correction in a positive six-hour interval.
            # Both additional source intervals must be independently present.
            if not valid_number(t.momentum_h6) or not valid_number(t.momentum_m5):
                reasons.append('pullback requires verified h6 and m5 price-change features')
            else:
                if t.momentum_h6<=0: reasons.append('pullback requires positive h6 change')
                if not -10<=score<=-2: reasons.append('outside pullback h1 correction range (-10% to -2%)')
                if t.momentum_m5<=0: reasons.append('pullback requires positive m5 rebound')
        return score,reasons

def numeric_failures(t,c):
    """Cheap pre-enrichment screen; never substitutes for the safety filter."""
    reasons=[]
    if t.volume_h1<c.min_volume: reasons.append('insufficient hourly volume')
    if t.liquidity<c.min_liquidity: reasons.append('insufficient liquidity')
    reasons.extend(Analyst.score(t,c)[1])
    return reasons

class Executor:
    @staticmethod
    def slip(notional,t,c):
        if t.liquidity <= 0: return 1.0
        # Simplified stressed impact, not an actual AMM quote.
        return min(.99,c.base_slippage+2*notional*c.usd_per_unit/t.liquidity)

    @classmethod
    def estimate_exit(cls,p,t,c):
        notional=p['qty']*t.price/c.usd_per_unit
        slip=cls.slip(notional,t,c)
        proceeds=notional*(1-slip)
        evidence=t.evidence or {}
        # Quote-derived upper bound, plus conservative costs. Only quote the matching pool and size.
        if t.source=='GeckoTerminal/market-paper-v2':
            raw=evidence.get('sell_quote_token_raw')
            cash_raw=evidence.get('sell_quote_usdc_raw')
            decimals=evidence.get('token_decimals')
            if isinstance(raw,int) and raw>0 and isinstance(cash_raw,int) and cash_raw>0 and isinstance(decimals,int):
                quoted_qty=raw/10**decimals
                if p['qty']<=quoted_qty+1/10**decimals:
                    quote_proceeds=cash_raw/1e6/c.usd_per_unit*p['qty']/quoted_qty
                    proceeds=min(proceeds,quote_proceeds)
        fee=min(proceeds,proceeds*c.fee_rate+c.fixed_fee)
        return proceeds-fee,fee,max(0,notional-proceeds)

    @classmethod
    def buy(cls,budget,t,c):
        # Total debited cash, including fees, never exceeds allocated budget.
        notional=(budget-c.fixed_fee)/(1+c.fee_rate)
        if notional<=0: return None
        slip=cls.slip(notional,t,c)
        if slip>c.max_entry_slippage: return None
        price=t.price/c.usd_per_unit
        qty=notional/(price*(1+slip))
        if t.source=='GeckoTerminal/market-paper-v2':
            e=t.evidence or {}
            try:
                quoted_cash=e['quote_input_usdc_raw']/1e6/c.usd_per_unit
                quoted_qty=e['buy_quote_token_raw']/10**e['token_decimals']
                if not 0<notional<=quoted_cash or quoted_qty<=0: return None
                qty=min(qty,quoted_qty*notional/quoted_cash)
            except (TypeError,KeyError,ValueError,ZeroDivisionError): return None
            if qty<=0 or 1-qty*price/notional>c.max_entry_slippage: return None
        fee=notional*c.fee_rate+c.fixed_fee
        return dict(qty=qty,cost=budget,entry=notional/qty,peak=price,
                    fee=fee,slippage=notional-qty*price)

class Risk:
    @staticmethod
    def threshold(eq,baseline,c,day_hwm=None):
        if baseline<=0: return 'ACCOUNT_DEPLETED'
        if eq<=baseline*(1-c.loss_lock)+1e-8: return 'DAILY_LOSS_LIMIT'
        if c.profit_lock and eq>=baseline*(1+c.profit_lock)-1e-8: return 'PROFIT_TARGET_REACHED'
        if c.hwm_drawdown and day_hwm is not None and day_hwm>0 and eq<=day_hwm*(1-c.hwm_drawdown)+1e-8:
            return 'HWM_DRAWDOWN_LIMIT'
        return None

    @staticmethod
    def exit_reason(p,t,c):
        price=t.price/c.usd_per_unit
        p['peak']=max(p['peak'],price)
        if price<=p['entry']*(1-c.stop_loss): return 'STOP_LOSS'
        if p['peak']>=p['entry']*(1+c.activation) and price<=p['peak']*(1-c.trailing):
            return 'TRAILING_STOP'
        return None

class Logger:
    @staticmethod
    def event(db,t,agent,message,correlation=None):
        db.execute('INSERT INTO logs(time,agent,message,correlation) VALUES(?,?,?,?)',
                   (t,agent,message,correlation or str(uuid.uuid4())))

class Desk:
    def __init__(self,path,config=Config(),mode='replay',model_key=None):
        if mode not in ('replay','scan','paper'): raise ValueError('Only replay, scan and paper are supported')
        self.c=config
        self.mode=mode
        self.model_key=model_key
        self.entry_allowed=lambda:True
        self.db=sqlite3.connect(path,timeout=10)
        try:
            self._load_journal(config, mode)
        except BaseException:
            # A failed constructor never hands the connection to the caller.
            self.db.close()
            raise

    def _load_journal(self, config: Config, mode: str) -> None:
        self.db.row_factory=sqlite3.Row
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY CHECK(id=1), body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS seen (id TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS observations (id TEXT PRIMARY KEY,time TEXT NOT NULL,body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS logs (id INTEGER PRIMARY KEY,time TEXT,agent TEXT,message TEXT,correlation TEXT);
        CREATE TABLE IF NOT EXISTS trades (id INTEGER PRIMARY KEY,time TEXT,mint TEXT,name TEXT,side TEXT,cash REAL,fee REAL,slippage REAL,pnl REAL,reason TEXT,correlation TEXT);
        CREATE TABLE IF NOT EXISTS equity (id INTEGER PRIMARY KEY,time TEXT,equity REAL,drawdown REAL);
        CREATE TABLE IF NOT EXISTS candidates (mint TEXT PRIMARY KEY,name TEXT,dex TEXT,price REAL,liquidity REAL,volume_h1 REAL,decision TEXT,reason TEXT,time TEXT);
        CREATE TABLE IF NOT EXISTS model_calls (id INTEGER PRIMARY KEY,day TEXT NOT NULL,time TEXT NOT NULL,correlation TEXT NOT NULL,decision TEXT NOT NULL,kind TEXT NOT NULL DEFAULT 'eligible',detail TEXT);
        CREATE TABLE IF NOT EXISTS sessions (day TEXT PRIMARY KEY,baseline REAL,ending_equity REAL,lock TEXT);
        """)
        columns={column['name'] for column in self.db.execute('PRAGMA table_info(model_calls)')}
        with self.db:
            # sqlite3 does not implicitly begin a transaction for ALTER TABLE.
            if not {'kind', 'detail'} <= columns:
                self.db.execute('BEGIN IMMEDIATE')
            if 'kind' not in columns:
                self.db.execute("ALTER TABLE model_calls ADD COLUMN kind TEXT NOT NULL DEFAULT 'eligible'")
            if 'detail' not in columns:
                self.db.execute('ALTER TABLE model_calls ADD COLUMN detail TEXT')
        row=self.db.execute('SELECT body FROM state WHERE id=1').fetchone()
        if row:
            self.s=json.loads(row['body'])
            if Config(**self.s['config'])!=config or self.s['mode']!=mode:
                raise ValueError('Existing journal uses another configuration or mode; use a new database')
            # Old profiles had no optional risk/strategy fields. Normalize only
            # to their unchanged defaults, preserving all positions and locks.
            self.s['config']=asdict(config)
            self.s.setdefault('day_hwm',self.s['baseline'])
            self.s.setdefault('equity_stale',bool(self.s['positions']))
            self.s.setdefault('cooldown_until',None)
            if 'loss_streak' not in self.s:
                streak=0
                for trade in self.db.execute("SELECT pnl FROM trades WHERE side='SELL' ORDER BY id DESC"):
                    if trade['pnl']>1e-8: break
                    if trade['pnl']< -1e-8: streak+=1
                self.s['loss_streak']=streak
            with self.db: self.save()
        else:
            self.s=dict(cash=config.initial_cash,positions={},marks={},day=None,baseline=config.initial_cash,
                        lock=None,peak=config.initial_cash,latest=None,config=asdict(config),mode=mode,
                        day_hwm=config.initial_cash,loss_streak=0,cooldown_until=None,equity_stale=False)
            with self.db: self.save()

    def save(self):
        self.db.execute('INSERT OR REPLACE INTO state(id,body) VALUES(1,?)',(json.dumps(self.s,allow_nan=False),))

    def log(self,t,agent,message):
        Logger.event(self.db,t.time,agent,message,t.event_id)

    def mark(self,mint):
        return Tick(**self.s['marks'][mint])

    def equity(self):
        return self.s['cash']+sum(Executor.estimate_exit(p,self.mark(k),self.c)[0] for k,p in self.s['positions'].items())

    def fresh(self,t,now):
        return (t.evidence or {}).get('price_fresh') is not False and 0<=(now-t.dt).total_seconds()<=self.c.stale_seconds

    def risk_now(self,t):
        return datetime.now(timezone.utc) if self.mode=='paper' else t.dt

    def valuation_stale(self,now):
        return any(not self.fresh(self.mark(k),now) or self.mark(k).sellable is not True for k in self.s['positions'])

    def active_cooldown(self,now):
        value=self.s['cooldown_until']
        return bool(value and now<datetime.fromisoformat(value))

    def expire_cooldown(self,t):
        if self.s['cooldown_until'] and not self.active_cooldown(self.risk_now(t)):
            self.s.update(cooldown_until=None,loss_streak=0)
            self.log(t,'RISK','Loss-streak cooldown elapsed; new streak starts')

    def threshold(self,t):
        eq=self.equity()
        stale=self.valuation_stale(self.risk_now(t))
        self.s['equity_stale']=stale
        # Do not take a stale/missing route as a fresh high-water observation.
        # Existing daily loss/profit rules remain conservative; the *new* HWM
        # condition is only evaluated from current, sellable marks.
        if not stale:
            self.s['day_hwm']=max(self.s['day_hwm'],eq)
            self.s['peak']=max(self.s['peak'],eq)
        return Risk.threshold(eq,self.s['baseline'],self.c,None if stale else self.s['day_hwm'])

    def record_closed_result(self,t,pnl,now):
        if pnl>1e-8:
            self.s['loss_streak']=0
        elif pnl< -1e-8:
            self.s['loss_streak']+=1
            if self.c.loss_streak_limit and self.s['loss_streak']>=self.c.loss_streak_limit:
                deadline=now+timedelta(seconds=self.c.cooldown_seconds)
                previous=self.s['cooldown_until']
                if previous: deadline=max(deadline,datetime.fromisoformat(previous))
                self.s['cooldown_until']=deadline.astimezone(timezone.utc).isoformat()
                self.log(t,'RISK',f'LOSS_STREAK_COOLDOWN: {self.s["loss_streak"]} consecutive net losses; entries paused until {self.s["cooldown_until"]}; exits remain active')

    def close(self,k,t,reason,now,*,trigger: Tick | None = None):
        # A portfolio lock can be triggered by a different asset's observation.
        event = trigger if trigger is not None else t
        if self.mode=='paper': now=datetime.now(timezone.utc)
        self.s['positions'][k]['exit_pending']=reason
        if not self.fresh(t,now) or t.sellable is not True or t.liquidity<=0:
            self.log(event,'RISK',f'Exit pending for {t.name}: stale, unknown sellability or no liquidity; '+reason)
            return False
        p=self.s['positions'][k]
        cash,fee,slip=Executor.estimate_exit(p,t,self.c)
        self.s['cash']+=cash
        del self.s['positions'][k]
        pnl=cash-p['cost']
        self.db.execute('INSERT INTO trades(time,mint,name,side,cash,fee,slippage,pnl,reason,correlation) VALUES(?,?,?,?,?,?,?,?,?,?)',
                        (event.time,k,t.name,'SELL',cash,fee,slip,pnl,reason,event.event_id))
        self.log(event,'EXECUTOR',f'PAPER SELL {t.name}; net P&L {pnl:.2f}; {reason}')
        self.record_closed_result(event,pnl,now)
        return True

    def _liquidate(self, trigger: Tick) -> None:
        for mint in list(self.s['positions']):
            self.close(mint, self.mark(mint), self.s['lock'], trigger.dt, trigger=trigger)

    def process(self,t):
        Scout.validate(t)
        before=json.dumps(self.s)
        try:
            with self.db:
                # Single writer. Duplicate IDs have no side effects.
                if self.db.execute('SELECT 1 FROM seen WHERE id=?',(t.event_id,)).fetchone(): return False
                if self.s['latest'] and t.dt<datetime.fromisoformat(self.s['latest']):
                    self.log(t,'SCOUT','Rejected out-of-order event')
                    self.db.execute('INSERT INTO seen VALUES(?)',(t.event_id,))
                    return False
                self.db.execute('INSERT INTO seen VALUES(?)',(t.event_id,))
                self.db.execute('INSERT INTO observations VALUES(?,?,?)',(t.event_id,t.time,json.dumps(asdict(t),allow_nan=False)))
                self.log(t,'SCOUT',f'{t.dex} {t.name} price={t.price:g} volume1h={t.volume_h1:g}')
                day=t.dt.astimezone(ZoneInfo(self.c.timezone)).date().isoformat()
                if self.s['day']!=day:
                    if self.s['day']:
                        self.db.execute('UPDATE sessions SET ending_equity=?,lock=? WHERE day=?',(self.equity(),self.s['lock'],self.s['day']))
                    # Do not silently resume if previous liquidation is unresolved.
                    keep_lock=self.s['lock'] if self.s['positions'] and self.s['lock'] else None
                    opening=self.equity()
                    self.s.update(day=day,baseline=opening,day_hwm=opening,lock=keep_lock)
                    self.db.execute('INSERT INTO sessions VALUES(?,?,?,?)',(day,self.s['baseline'],self.equity(),keep_lock))
                    self.log(t,'RISK',f'New day; baseline={self.s["baseline"]:.2f}; carry lock={keep_lock}')
                # Midnight cannot shorten a cooldown, and a restarted journal
                # resumes the same deadline. Use event-time in replay only.
                self.expire_cooldown(t)
                self.s['latest']=t.dt.isoformat()
                if self.mode=='paper' and t.mint in self.s['positions'] and self.mark(t.mint).pool!=t.pool:
                    self.log(t,'SCOUT','Ignored alternate pool for open position')
                    self.save()
                    return False
                self.s['marks'][t.mint]=asdict(t)
                c=self.c
                positions=self.s['positions']
                freshness_time=self.risk_now(t)
                stale=self.valuation_stale(freshness_time)
                # Recalculate estimated equity before any new entry or voluntary exit.
                hit=self.threshold(t)
                if hit and not self.s['lock']:
                    self.s['lock']=hit
                    self.log(t,'RISK',f'{hit}; entries locked; attempting liquidation')
                if self.s['lock']:
                    self._liquidate(t)
                elif t.mint in positions:
                    reason=Risk.exit_reason(positions[t.mint],t,c) if self.fresh(t,freshness_time) else None
                    if reason:
                        positions[t.mint]['exit_pending']=reason
                    if positions[t.mint].get('exit_pending'):
                        self.close(t.mint,t,positions[t.mint]['exit_pending'],t.dt)
                # Recheck after risk-managed exits.
                if not self.s['lock']:
                    hit=self.threshold(t)
                    if hit:
                        self.s['lock']=hit
                        self.log(t,'RISK',f'{hit}; entries locked')
                        self._liquidate(t)
                reasons=Filter.reasons(t,c)
                decision='REJECT' if reasons else 'PASS'
                self.log(t,'FILTER',decision+': '+('; '.join(reasons) or 'all configured checks passed'))
                if not reasons:
                    score,reasons=Analyst.score(t,c)
                    self.log(t,'ANALYST',f'{c.strategy}: h1={score:.2f}%; '+('; '.join(reasons) or 'strategy candidate'))
                    if self.mode=='scan': reasons.append('read-only public scan')
                    if self.mode=='paper':
                        if t.source!='GeckoTerminal/market-paper-v2' or not t.pool or not t.evidence:
                            reasons.append('market-paper requires pool-specific source evidence')
                        if not self.fresh(t,datetime.now(timezone.utc)):
                            reasons.append('market quote is stale at decision time')
                    if self.s['lock']: reasons.append(self.s['lock'])
                    if self.active_cooldown(self.risk_now(t)):
                        reasons.append('LOSS_STREAK_COOLDOWN until '+self.s['cooldown_until'])
                    if not self.entry_allowed(): reasons.append('new entries paused by operator')
                    if stale: reasons.append('open position stale or unable to verify exit')
                    if t.mint in positions: reasons.append('position already open; no averaging down')
                    eq=self.equity()
                    exposure=sum(p['qty']*self.mark(k).price/c.usd_per_unit for k,p in positions.items())
                    budget=min(eq*c.position_fraction,max(0,eq*c.total_fraction-exposure),self.s['cash'])
                    if t.source=='GeckoTerminal/market-paper-v2' and t.evidence and type(t.evidence.get('quote_input_usdc_raw')) is int:
                        budget=min(budget,t.evidence['quote_input_usdc_raw']/1e6/c.usd_per_unit)
                    if budget<1: reasons.append('allocation limit or insufficient cash')
                    preview = None
                    # A cheap quote can still be uneconomic once fixed fees are included.
                    if not reasons and c.strategy in ('adaptive', 'trend', 'recovery'):
                        preview = Executor.buy(budget, t, c)
                        if not preview:
                            reasons.append('entry quote or impact outside limits')
                        else:
                            proceeds = Executor.estimate_exit(preview, t, c)[0]
                            if proceeds < budget * (1 - c.stop_loss / 2):
                                reasons.append('estimated round-trip costs exceed half the stop distance')
                    if not reasons and c.llm_provider!='none':
                        from .model import review
                        calls=self.db.execute('SELECT COUNT(*) FROM model_calls WHERE day=?',(day,)).fetchone()[0]
                        if calls>=c.llm_daily_calls:
                            reasons.append('daily model call budget reached')
                        else:
                            verdict=review(t,c,api_key=self.model_key)
                            self.db.execute('INSERT INTO model_calls(day,time,correlation,decision) VALUES(?,?,?,?)',(day,t.time,t.event_id,verdict))
                            self.log(t,'ANALYST',f'{c.llm_provider}/{c.llm_model}: {verdict}')
                            if verdict!='ALLOW': reasons.append('model gate: '+verdict)
                    if not self.entry_allowed() and not reasons: reasons.append('new entries paused by operator')
                    if self.mode == 'paper' and not reasons:
                        decision_time = self.risk_now(t)
                        if not self.fresh(t, decision_time):
                            reasons.append('quote became stale during review')
                        if self.valuation_stale(decision_time):
                            reasons.append('open position became stale during review')
                    if reasons:
                        decision='REJECT'
                        self.log(t,'RISK','; '.join(reasons))
                    else:
                        p = preview or Executor.buy(budget, t, c)
                        if not p:
                            decision='REJECT'; reasons=['estimated entry impact exceeds limit']
                            self.log(t,'RISK',reasons[0])
                        else:
                            # Avoid same-event re-entry after exit.
                            if self.db.execute('SELECT 1 FROM trades WHERE correlation=? AND side="SELL"',(t.event_id,)).fetchone():
                                decision='REJECT'; reasons=['no same-event reentry']
                            else:
                                self.log(t,'RISK',f'Paper allocation approved: {budget:.2f}')
                                positions[t.mint]=p
                                self.s['cash']-=p['cost']
                                self.db.execute('INSERT INTO trades(time,mint,name,side,cash,fee,slippage,pnl,reason,correlation) VALUES(?,?,?,?,?,?,?,?,?,?)',
                                    (t.time,t.mint,t.name,'BUY',-p['cost'],p['fee'],p['slippage'],None,signal_name(c.strategy, score)+'; all gates passed',t.event_id))
                                self.log(t,'EXECUTOR',f'PAPER BUY {t.name}; debit {p["cost"]:.2f}')
                                decision='PAPER BUY'
                self.db.execute('INSERT OR REPLACE INTO candidates VALUES(?,?,?,?,?,?,?,?,?)',
                    (t.mint,t.name,t.dex,t.price,t.liquidity,t.volume_h1,decision,'; '.join(reasons),t.time))
                eq=self.equity()
                # Costs alone can cross a daily limit; latch immediately.
                hit=self.threshold(t)
                if hit and not self.s['lock']:
                    self.s['lock']=hit
                    self.log(t,'RISK',hit+' after execution')
                    self._liquidate(t)
                    eq=self.equity()
                self.threshold(t)
                dd=max(0,1-eq/self.s['peak'])
                self.db.execute('INSERT INTO equity(time,equity,drawdown) VALUES(?,?,?)',(t.time,eq,dd))
                self.db.execute('UPDATE sessions SET ending_equity=?,lock=? WHERE day=?',(eq,self.s['lock'],day))
                self.log(t,'LOGGER',f'Net liquidation equity {eq:.2f}; drawdown {dd:.2%}'+(' (stale mark estimate)' if self.s['equity_stale'] else ''))
                self.save()
            return True
        except Exception:
            self.s=json.loads(before)
            raise

    def summary(self):
        trades=[dict(x) for x in self.db.execute('SELECT * FROM trades ORDER BY id')]
        exits=[t for t in trades if t['side']=='SELL']
        realized=sum(t['pnl'] for t in exits)
        wins=sum(t['pnl']>0 for t in exits)
        eq=self.equity()
        return dict(mode=self.mode,currency=self.c.currency,fx_usd_per_unit=self.c.usd_per_unit,fx_date=self.c.fx_date,initial=self.c.initial_cash,cash=self.s['cash'],equity=eq,
            day=self.s['day'],baseline=self.s['baseline'],daily_return=(eq/self.s['baseline']-1) if self.s['baseline'] else None,
            locked=self.s['lock'],positions=len(self.s['positions']),closed=len(exits),wins=wins,
            strategy=self.c.strategy,day_hwm=self.s['day_hwm'],hwm_floor=(self.s['day_hwm']*(1-self.c.hwm_drawdown) if self.c.hwm_drawdown else None),
            profit_lock=self.c.profit_lock,hwm_drawdown=self.c.hwm_drawdown,loss_streak=self.s['loss_streak'],
            loss_streak_limit=self.c.loss_streak_limit,cooldown_until=self.s['cooldown_until'],equity_stale=self.s['equity_stale'],
            realized=realized,fees=sum(t['fee'] for t in trades),slippage=sum(t['slippage'] for t in trades),
            max_drawdown=self.db.execute('SELECT COALESCE(MAX(drawdown),0) FROM equity').fetchone()[0],
            source='synthetic or user-provided replay' if self.mode=='replay' else ('current public market data, paper estimates only' if self.mode=='paper' else 'public discovery, read-only'))
