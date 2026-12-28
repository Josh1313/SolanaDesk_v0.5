"""One writer per journal; OS releases the advisory lock when a process exits."""
import os
def acquire(path):
    f=open(str(path)+'.writer.lock','a+b')
    try:
        if os.name=='nt':
            import msvcrt
            f.seek(0)
            if not f.read(1): f.seek(0); f.write(b'1');f.flush()
            f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
    except OSError:
        f.close(); raise RuntimeError('Another writer is already running for this journal') from None
    return f
