"""One teaching controller per database, including across desktop/web processes."""
from pathlib import Path
import os


class RuntimeLock:
    def __init__(self, database):
        self.path=Path(str(Path(database).resolve())+'.teacher.lock')
        self.file=None

    def acquire(self):
        self.file=self.path.open('a+b')
        if self.path.stat().st_size==0:
            self.file.write(b'0');self.file.flush()
        self.file.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(self.file.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(self.file,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as exc:
            self.file.close();self.file=None
            raise RuntimeError('Another EduLink window already controls teaching for this database. Close it before starting this one.') from exc
        return self

    def release(self):
        if not self.file:return
        self.file.seek(0)
        if os.name=='nt':
            import msvcrt
            msvcrt.locking(self.file.fileno(),msvcrt.LK_UNLCK,1)
        else:
            import fcntl
            fcntl.flock(self.file,fcntl.LOCK_UN)
        self.file.close();self.file=None
