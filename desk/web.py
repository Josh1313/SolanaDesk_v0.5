"""Read-only, localhost dashboard. No mutation endpoints."""
from contextlib import closing
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json, sqlite3
from pathlib import Path

HTML=Path(__file__).with_name('dashboard.html')
def snapshot(path):
    with closing(sqlite3.connect(f'file:{Path(path).resolve().as_posix()}?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row
        body=db.execute('SELECT body FROM state WHERE id=1').fetchone()
        if body is None: return {}
        state=json.loads(body['body'])
        # Only send quotes for open positions; never return the entire historical mint cache.
        state['marks']={m: state.get('marks',{}).get(m) for m in state.get('positions',{}) if m in state.get('marks',{})}
        def rows(sql): return [dict(r) for r in db.execute(sql)]
        return dict(state=state,logs=rows('SELECT * FROM logs ORDER BY id DESC LIMIT 300'),
            counts=rows('SELECT agent,COUNT(*) n FROM logs GROUP BY agent'),
            observation_count=db.execute('SELECT COUNT(*) FROM observations').fetchone()[0],
            latest_feed_health=next((json.loads(r['body']).get('evidence',{}).get('feed_health') for r in db.execute('SELECT body FROM observations ORDER BY rowid DESC LIMIT 100') if json.loads(r['body']).get('evidence') and json.loads(r['body'])['evidence'].get('feed_health')),{}),
            latest_scan_summary=next((json.loads(r['body']).get('evidence',{}).get('scan_summary') for r in db.execute('SELECT body FROM observations ORDER BY rowid DESC LIMIT 100') if json.loads(r['body']).get('evidence') and json.loads(r['body'])['evidence'].get('scan_summary')),{}),
            decision_counts=rows('SELECT decision,COUNT(*) n FROM candidates GROUP BY decision'),
            model_calls=rows('SELECT decision,COUNT(*) n FROM model_calls GROUP BY decision'),
            trades=rows('SELECT * FROM trades ORDER BY id DESC LIMIT 300'),
            trade_totals=dict(db.execute("SELECT COUNT(CASE WHEN side='SELL' THEN 1 END) closed,COUNT(CASE WHEN side='SELL' AND pnl>0 THEN 1 END) wins,COALESCE(SUM(fee),0) fees,COALESCE(SUM(slippage),0) slip,COALESCE(SUM(pnl),0) realized, AVG(CASE WHEN side='SELL' THEN pnl END) expectancy, COALESCE(SUM(CASE WHEN side='SELL' AND pnl>0 THEN pnl ELSE 0 END),0) gross_profit, COALESCE(SUM(CASE WHEN side='SELL' AND pnl<0 THEN -pnl ELSE 0 END),0) gross_loss FROM trades").fetchone()),
            max_drawdown=db.execute('SELECT COALESCE(MAX(drawdown),0) FROM equity').fetchone()[0],
            candidates=rows('SELECT * FROM candidates ORDER BY time DESC LIMIT 200'),
            equity=rows('SELECT * FROM (SELECT * FROM equity ORDER BY id DESC LIMIT 1500) ORDER BY id'),
            sessions=rows('SELECT * FROM sessions ORDER BY day DESC LIMIT 90'))

def profile_summary(path):
    """Lightweight selector metadata; avoid fetching journal/log rows for every wallet."""
    with closing(sqlite3.connect(f'file:{Path(path).resolve().as_posix()}?mode=ro',uri=True)) as db:
        r=db.execute("SELECT json_extract(body, '$.cash'), (SELECT count(*) FROM json_each(body, '$.positions')) FROM state WHERE id=1").fetchone()
        if r is None: return dict(equity=None,positions=None)
        eq=db.execute('SELECT equity FROM equity ORDER BY id DESC LIMIT 1').fetchone()
        return dict(equity=eq[0] if eq else r[0],positions=r[1])

def serve(path,port=8765):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path=='/':
                payload=HTML.read_bytes(); kind='text/html; charset=utf-8'
            elif self.path=='/api/state':
                try:
                    payload=json.dumps(snapshot(path),allow_nan=False).encode()
                except Exception as exc:
                    payload=json.dumps({'error':str(exc)}).encode()
                kind='application/json'
            else:
                self.send_error(404);return
            self.send_response(200);self.send_header('Content-Type',kind)
            self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(payload)))
            self.end_headers();self.wfile.write(payload)
        def log_message(self,*args): pass
    print(f'Dashboard at http://127.0.0.1:{port} (read only)',flush=True)
    ThreadingHTTPServer(('127.0.0.1',port),Handler).serve_forever()
