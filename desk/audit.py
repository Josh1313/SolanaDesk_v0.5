"""Read the shared Adaptive entry screen from completed paper scans without starting the app."""
import argparse
import json
import os
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from .diagnostics import Funnel


def audit(path: Path, scans: int = 100) -> dict:
    """Use one consistent read snapshot. Never count the shared feed three times."""
    if not 1 <= scans <= 500:
        raise ValueError('Choose between 1 and 500 completed scans.')
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('BEGIN')
        row = db.execute('SELECT body FROM state WHERE id=1').fetchone()
        state = json.loads(row[0]) if row else {}
        config = state.get('config', {})
        if state.get('mode') != 'paper' or config.get('strategy') != 'adaptive':
            raise ValueError('Expected the Adaptive market-paper journal.')
        completed = dict(db.execute(
            """SELECT correlation,time FROM logs WHERE agent='SCOUT'
               AND message='Market cycle completed: shared scan' AND correlation IS NOT NULL
               ORDER BY id DESC LIMIT ?""", (scans,)))
        if not completed:
            raise ValueError('No completed shared scan in this journal.')
        funnel = Funnel()
        security = Counter()
        # Held-position refreshes may retain the original entry scan ID.
        # Only count new discoveries and entry checks for this audit.
        placeholders = ','.join('?' for _ in completed)
        query = f"""SELECT body FROM observations
                    WHERE json_extract(body,'$.evidence.scan_id') IN ({placeholders})
                    ORDER BY rowid"""
        for (body,) in db.execute(query, tuple(completed)):
            event = json.loads(body)
            evidence = event['evidence']
            if evidence.get('kind') == 'held':
                continue
            if evidence.get('stage') == 'enrichment':
                security[evidence.get('security_status', 'unrecorded')] += 1
            funnel.add(event, evidence['scan_id'], config['max_holder_fraction'])
        if set(funnel.scans) != set(completed):
            raise ValueError('Incomplete discovery evidence for one or more completed scans.')
        counts = funnel.export(set(completed))
        # This is an entry audit, not a trade, position or model activity report.
        for key in list(counts):
            if key.startswith(('paper_', 'held_', 'practice_', 'eligible_model_', 'shadow_', 'model_')):
                del counts[key]
        return dict(scope='adaptive shared entry screen', completed_scans=len(completed),
                    first_completion=completed[next(reversed(completed))],
                    last_completion=completed[next(iter(completed))],
                    recorded_security_status=dict(security), funnel=counts)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    root = os.environ.get('LOCALAPPDATA')
    default = Path(root) / 'SolanaAutonomousDesk/parallel/adaptive.sqlite' if root else None
    parser.add_argument('--journal', type=Path, default=default, required=default is None)
    parser.add_argument('--scans', type=int, default=100)
    args = parser.parse_args()
    try:
        result = audit(args.journal, args.scans)
    except (OSError, sqlite3.Error, KeyError, TypeError, json.JSONDecodeError) as exc:
        parser.error(f'Cannot read the existing Adaptive journal ({type(exc).__name__}).')
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
