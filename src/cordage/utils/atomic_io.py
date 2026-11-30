"""Atomic file writes.

Writes go to a temporary file in the same directory, are flushed and
fsynced, and are then atomically renamed into place. The directory is
fsynced after the rename so the rename itself is durable. If anything
fails, the temporary file is removed and the target is left untouched.
"""

import os
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import TextIO

from cordage.utils.log import logger


def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


@contextmanager
def atomic_write(path: Path) -> Generator[TextIO, None, None]:
    """Yield a text file handle to a temp file next to `path`.

    On clean exit, the file is flushed, fsynced and atomically renamed
    to `path`, and the directory is fsynced so the rename is durable. On
    error, the temporary file is removed and `path` is left untouched.
    """
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    fp = open(tmp, "w", encoding="utf-8")
    try:
        yield fp
        fp.flush()
        os.fsync(fp.fileno())
        fp.close()
        os.replace(tmp, path)
        _fsync_dir(path.parent)
    except BaseException:
        try:
            fp.close()
        except Exception:
            logger.debug("Could not close temporary file %s", tmp, exc_info=True)
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
