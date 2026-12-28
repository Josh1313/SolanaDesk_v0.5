import argparse, json, time, sys
from dataclasses import replace,asdict
from datetime import datetime,timezone
from pathlib import Path
from .core import Desk,Tick,Logger,Config,STRATEGIES
from .fixtures import ticks
from .market import fetch,paper_cycle

def main():
    parser=argparse.ArgumentParser(description='Solana paper-only research desk')
    parser.add_argument('command', choices=['demo','replay','scan','paper','init-paper','report','serve','export'])
    parser.add_argument('--db',default='data/desk.sqlite')
    parser.add_argument('--output',help='Path for exported observed JSON Lines')
    parser.add_argument('--input',help='JSON Lines Tick records for chronological replay')
    parser.add_argument('--interval',type=int,default=60)
    parser.add_argument('--cycles',type=int,default=1,help='Scan cycles; 0 means run until interrupted')
    parser.add_argument('--mode',choices=['replay','scan','paper'],default='replay')
    parser.add_argument('--port',type=int,default=8765)
    parser.add_argument('--dashboard',action='store_true',help='Open dashboard and serve locally while polling')
    parser.add_argument('--strategy', choices=STRATEGIES, help='Entry rule for a new journal')
    parser.add_argument('--capital',type=float)
    parser.add_argument('--llm',choices=['none','openai','deepseek'],default='none')
    parser.add_argument('--model',default='')
    parser.add_argument('--model-calls',type=int,default=10)
    parser.add_argument('--config',help='JSON configuration file, immutable per database')
    args=parser.parse_args()
    if (args.capital is not None and args.capital<=0) or args.interval<15 or args.cycles<0: parser.error('Invalid capital, interval or cycles')
    path=Path(args.db);path.parent.mkdir(parents=True,exist_ok=True)
    mode=args.command if args.command in ('scan','paper') else args.mode
    if args.command=='init-paper':
        if not args.config: parser.error('Specify --config with a new filename')
        from .fx import reference
        rate,day=reference()
        config=Config(strategy=args.strategy or "adaptive",initial_cash=args.capital or 50,currency='EUR',usd_per_unit=rate,fx_date=day,
                      llm_provider=args.llm,llm_model=args.model,llm_daily_calls=args.model_calls)
        with open(args.config,'x',encoding='utf-8') as f: json.dump(asdict(config),f,indent=2)
        print(f'Created paper configuration: EUR {config.initial_cash:.2f}; fixed ECB USD/EUR={rate} ({day})')
        return 0
    if mode=='paper' and not args.config and args.command!='serve': parser.error('Use --config from init-paper')
    if args.command in ('demo','replay') and mode!='replay': parser.error('Replay commands require replay mode')
    if args.command=='serve':
        from .web import serve
        serve(path,args.port)
        return
    config=Config(**json.loads(Path(args.config).read_text(encoding='utf-8'))) if args.config else Config()
    if args.strategy: config=replace(config,strategy=args.strategy)
    if args.capital is not None: config=replace(config,initial_cash=args.capital)
    if args.command in ('demo','replay','scan','paper'):
        from .locking import acquire
        writer_lock=acquire(path)
    desk=Desk(path,config,mode)
    if args.dashboard and args.command in ('scan','paper'):
        from .web import serve
        from threading import Thread
        import webbrowser
        Thread(target=serve,args=(path,args.port),daemon=True).start()
        webbrowser.open(f'http://127.0.0.1:{args.port}')
        print('Polling market; Ctrl+C stops the process. Sleeping PC cannot poll.',flush=True)
    if args.command=='export':
        if not args.output: parser.error('--output required')
        with open(args.output,'x',encoding='utf-8') as f:
            for row in desk.db.execute('SELECT body FROM observations ORDER BY rowid'):
                f.write(row['body']+'\n')
        print('Observations exported. Unknown safety fields were preserved.')
        return 0
    if args.command=='demo':
        for t in ticks(): desk.process(t)
    elif args.command=='replay':
        if not args.input: parser.error('--input required')
        with open(args.input,encoding='utf-8') as f:
            for line in f:
                if line.strip(): desk.process(Tick(**json.loads(line)))
    elif args.command in ('scan','paper'):
        count=0
        while args.cycles==0 or count<args.cycles:
            try:
                rows=fetch() if args.command=='scan' else paper_cycle(config,desk.s['positions'],desk.s['marks'])
                observed=0
                for t in rows:
                    desk.process(t)
                    observed+=1
                with desk.db: Logger.event(desk.db,datetime.now(timezone.utc).isoformat(),'SCOUT',f'Market cycle: {observed} observed pools; no real orders permitted')
            except Exception as exc:
                with desk.db: Logger.event(desk.db,datetime.now(timezone.utc).isoformat(),'SCOUT',f'Market cycle failed; no data substituted: {type(exc).__name__}: {exc}')
                print(f'Scan failed: {exc}',file=sys.stderr)
                if args.cycles==1: return 2
            count+=1
            if args.cycles==0 or count<args.cycles: time.sleep(args.interval)
    print(json.dumps(desk.summary(),indent=2))
    return 0

if __name__=='__main__':
    raise SystemExit(main())
