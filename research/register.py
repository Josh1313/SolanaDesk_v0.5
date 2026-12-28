"""Count completed shared paper scans. The optional update rewrites one catalog file only."""
import argparse
import json
import os
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / 'research' / 'comparisons.json'
BRANCH = 'research/registry'
STRATEGIES = {'adaptive': 'S003', 'trend': 'S004', 'recovery': 'S005'}
MARKER = 'Market cycle completed: shared scan'


def count_shared(root: Path) -> int:
    """Compare scan IDs across independent read-only journal snapshots."""
    scans = []
    baseline = None
    for strategy in STRATEGIES:
        uri = (root / f'{strategy}.sqlite').resolve().as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.execute('BEGIN')
            row = db.execute('SELECT body FROM state WHERE id=1').fetchone()
            state = json.loads(row[0]) if row else {}
            config = state.get('config', {})
            if state.get('mode') != 'paper' or config.get('strategy') != strategy:
                raise ValueError('Expected the original three paper journals in their correct slots.')
            common = {k: v for k, v in config.items() if k != 'strategy'}
            if baseline is not None and common != baseline:
                raise ValueError('Comparison settings differ between journals.')
            baseline = common
            rows = db.execute(
                """SELECT DISTINCT correlation FROM logs
                   WHERE agent='SCOUT' AND message=? AND length(trim(correlation))>0""",
                (MARKER,))
            scans.append({row[0] for row in rows})
    matched = set.intersection(*scans)
    if not matched:
        raise ValueError('No common completed scans found. Check the journals before publishing.')
    return len(matched)


def record(count: int) -> bool:
    """Keep local journal contents out of Git. Do not accumulate overlapping audit windows."""
    branch = subprocess.check_output(
        ['git', 'branch', '--show-current'], cwd=ROOT, text=True).strip()
    if branch != BRANCH:
        raise ValueError('Run --record only in the dedicated research/registry checkout.')
    current = json.loads(CATALOG.read_text(encoding='utf-8'))
    previous = current['C001']['shared_completed_scans']
    if previous is not None and (type(previous) is not int or previous < 0 or count < previous):
        raise ValueError('Invalid or decreasing total. Check for a different experiment or backup.')
    def catalog(total):
        return {'C001': {'strategies': list(STRATEGIES.values()), 'shared_completed_scans': total}}
    if current != catalog(previous):
        raise ValueError('Unexpected catalog structure. Review the research branch first.')
    if count == previous:
        return False
    temp = None
    try:
        with NamedTemporaryFile(mode='w', encoding='utf-8', newline='\n',
                                dir=CATALOG.parent, delete=False) as stream:
            temp = Path(stream.name)
            stream.write(json.dumps(catalog(count), indent=2) + '\n')
        temp.replace(CATALOG)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    local = os.environ.get('LOCALAPPDATA')
    default = Path(local) / 'SolanaAutonomousDesk/parallel' if local else None
    parser.add_argument('--root', type=Path, default=default, required=default is None)
    parser.add_argument('--record', action='store_true', help='Update research/comparisons.json locally')
    args = parser.parse_args()
    try:
        count = count_shared(args.root)
        changed = record(count) if args.record else False
    except (OSError, sqlite3.Error, subprocess.CalledProcessError, KeyError, TypeError,
            AttributeError, json.JSONDecodeError) as exc:
        parser.error(f'Cannot verify the journals or catalog ({type(exc).__name__}).')
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps({'comparison': 'C001', 'shared_completed_scans': count, 'changed': changed}))


if __name__ == '__main__':
    main()
