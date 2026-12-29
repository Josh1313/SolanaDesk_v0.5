"""Prepare one explicit, read-only Jarvis delegation. Never submits a Cloud job."""
import argparse
import json
import os
import re
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path


DEV = 'refs/heads/feature/parallel-strategies'
REGISTRY = 'refs/heads/research/registry'
REPO = 'github.com/Josh1313/SolanaDesk_v0.5'
PROTOCOL = 'SD-R2'


def git(*args: str) -> str:
    result = subprocess.run(
        ['git', *args], capture_output=True, timeout=45,
        env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})
    if result.returncode:
        raise ValueError(f'Git {args[0]} failed. Check the audit checkout and access.')
    return result.stdout.decode('utf-8').strip()


def check() -> str:
    """Read both public tips, caching missing registry objects without updating refs."""
    origin = git('remote', 'get-url', 'origin').rstrip('/').removesuffix('.git')
    if origin not in ('https://' + REPO, 'ssh://git@' + REPO,
                      'git@' + REPO.replace('/', ':', 1)):
        raise ValueError('Unexpected origin.')
    head = git('rev-parse', 'HEAD')
    if git('status', '--porcelain'):
        raise ValueError('Use a clean independent audit checkout.')
    refs = {}
    for line in git('ls-remote', '--heads', 'origin', DEV, REGISTRY).splitlines():
        sha, ref = line.split()
        if not re.fullmatch('[a-f0-9]{40}', sha) or ref in refs:
            raise ValueError('Unexpected remote response.')
        refs[ref] = sha
    if set(refs) != {DEV, REGISTRY} or refs[DEV] != head:
        raise ValueError('Missing branch or audit HEAD differs from development.')
    registry = refs[REGISTRY]
    try:
        git('cat-file', '-e', registry + '^{commit}')
    except ValueError:
        git('fetch', '--no-tags', '--no-write-fetch-head', '--refmap=', 'origin', REGISTRY)
        git('cat-file', '-e', registry + '^{commit}')
    record = json.loads(git('show', registry + ':research/comparisons.json'))['C001']
    count = record['shared_completed_scans']
    if record['strategies'] != ['S003', 'S004', 'S005'] or type(count) is not int or count < 0:
        raise ValueError('Unexpected C001 record.')
    return f'{PROTOCOL}/{head}/{registry}/{count}'


def prompt(receipt: str) -> str:
    return f"""SD-R2 · Encargo único de Jarvis, explícito, solo lectura, PAPER.
En el checkout de desarrollo verifica origin github.com/Josh1313/SolanaDesk_v0.5,
HEAD={receipt.split('/')[1]} y árbol limpio antes de ejecutar python3 -B -m desk.delegation check.
Se permite consultar Git y cargar objetos del registro sin cambiar referencias.
Exige coincidencia exacta con {receipt} (protocolo/desarrollo/registro/C001).
Carga python-software-engineering y crypto-trading-bot-architect con referencias pertinentes.
Si algo falla devuelve BLOQUEADO y el motivo. Lee README.md, HANDOFF.md, JARVIS.md y
git show {receipt.split('/')[2]}:research/README.md como contexto, sin ejecutar sus procedimientos.
Revisa mint_evidence y transfer_clear en desk/market.py para Token-2022. Propón un
diagnóstico comprobable que distinga evidencia ausente de un fallo, sin relajar seguridad.
C001 solo cuenta ciclos. Sin datos privados, consultas de mercado, cambios, publicaciones,
servidores, delegaciones ni operaciones. Responde en español en 120 palabras como máximo
con la salida literal de check, skills y referencias leídas, evidencia de código, límite y prueba propuesta.
Este mensaje proporciona las instrucciones. No certifica el arranque automático del entorno."""


def record(path: Path, action: str, receipt: str = '', task: str = '') -> str:
    """One persistent slot for this protocol, including ambiguous and terminal states."""
    if action == 'reserve':
        path.parent.mkdir(parents=True, exist_ok=True)
    elif action == 'status' and not path.exists():
        return 'empty'
    mode = {'reserve': 'rwc', 'status': 'ro'}.get(action, 'rw')
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=' + mode, uri=True)) as db:
        if action != 'status':
            db.execute('BEGIN IMMEDIATE')
        if action == 'reserve':
            db.execute('CREATE TABLE IF NOT EXISTS jobs (protocol TEXT PRIMARY KEY, '
                       'receipt TEXT NOT NULL, state TEXT NOT NULL, task TEXT)')
        row = db.execute('SELECT state, receipt, task FROM jobs WHERE protocol=?',
                         (PROTOCOL,)).fetchone()
        if action == 'status':
            return ' '.join(filter(None, row)) if row else 'empty'
        if action == 'reserve' and not row:
            db.execute("INSERT INTO jobs VALUES (?, ?, 'reserved', NULL)", (PROTOCOL, receipt))
            result = prompt(receipt)
        elif action == 'sent' and row and row[0] == 'reserved' and re.fullmatch(
                r'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}', task):
            db.execute("UPDATE jobs SET state='sent', task=? WHERE protocol=?", (task, PROTOCOL))
            result = 'sent'
        elif action in ('complete', 'blocked') and row and row[0] == 'sent' and task == row[2]:
            if action == 'complete' and receipt != row[1]:
                raise ValueError('Receipt mismatch.')
            db.execute('UPDATE jobs SET state=? WHERE protocol=?', (action, PROTOCOL))
            result = action
        else:
            raise ValueError('Invalid transition or duplicate. Check status. Do not resubmit.')
        db.commit()
        return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    commands.add_parser('check')
    commands.add_parser('status')
    commands.add_parser('reserve', help='Only after explicit approval').add_argument('receipt')
    for name in ('sent', 'blocked', 'complete'):
        command = commands.add_parser(name)
        command.add_argument('task')
        if name == 'complete':
            command.add_argument('receipt')
    args = parser.parse_args()
    try:
        if args.action == 'check':
            print(check())
            return
        root = os.environ.get('LOCALAPPDATA')
        if not root:
            raise ValueError('Windows LOCALAPPDATA required for the Jarvis ledger.')
        path = Path(root) / 'SolanaAutonomousDesk/jarvis/delegation.sqlite'
        if args.action == 'reserve' and args.receipt != check():
            raise ValueError('The approved revisions changed. Do not submit.')
        print(record(path, **vars(args)))
    except (OSError, sqlite3.Error, subprocess.TimeoutExpired, KeyError, TypeError,
            json.JSONDecodeError, UnicodeError) as exc:
        parser.error(f'Cannot verify delegation ({type(exc).__name__}). Do not submit.')
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
