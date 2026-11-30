"""Atomic file writes.

Writes go to a temporary file in the same directory, are flushed, and
are then atomically renamed into place. Readers therefore never observe
a half-written file. (No fsync: durability across a power loss is not
guaranteed; use a filesystem or backup strategy if you need that.)
"""

import os
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import TextIO

from cordage.utils.log import logger


@contextmanager
def atomic_write(path: Path) -> Generator[TextIO, None, None]:
    """Yield a text file handle to a temp file next to `path`.

    On clean exit, the file is flushed and atomically renamed to
    `path`. On error, the temporary file is removed and `path` is
    left untouched.
    """
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    fp = open(tmp, "w", encoding="utf-8")
    try:
        yield fp
        fp.flush()
        fp.close()
        os.replace(tmp, path)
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
