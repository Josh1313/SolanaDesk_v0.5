"""Redacted operational diagnostics, independent of wallet journals."""
import sys
import traceback
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path


def _record(root: Path, exc: Exception, level: str, message: str) -> None:
    """Keep frame locations without exception text, source lines or locals."""
    frames = [
        f"{frame.f_globals.get('__name__')}.{frame.f_code.co_qualname}:{line}"
        for frame, line in traceback.walk_tb(exc.__traceback__)
    ]
    timestamp = datetime.now(timezone.utc).isoformat()
    code = getattr(exc, 'winerror', None) or getattr(exc, 'errno', None)
    record = f"{timestamp} {level} {type(exc).__name__} code={code} {message} {' -> '.join(frames)}"
    try:
        directory = root / 'logs'
        directory.mkdir(exist_ok=True)
        with (directory / 'logger.txt').open('a', encoding='utf-8') as stream:
            print(record, file=stream)
    except OSError:
        # A broken log destination must not turn a report warning into a shutdown.
        with suppress(OSError, ValueError):
            if sys.stderr is not None:
                print(record, file=sys.stderr)


def log_engine_failure(root: Path, exc: Exception) -> None:
    _record(root, exc, 'ERROR', 'engine stopped')


def log_report_warning(root: Path, exc: OSError) -> None:
    _record(root, exc, 'WARNING', 'latest.json publication failed')
