"""Rotating output streams; each run owns its file and two older segments."""

import logging
from logging.handlers import RotatingFileHandler

TELEOP_LOG_BYTES = 20 * 1024 * 1024
TASK_LOG_BYTES = 8 * 1024 * 1024
BACKUP_COUNT = 2


class RotatingLog(RotatingFileHandler):
    """Keep output verbatim, including partial lines from subprocess reads.

    Rotation happens between writes, so a single oversized write can exceed
    the threshold. No files belonging to other runs are removed.
    """

    terminator = ""

    def __init__(self, path, *, max_bytes):
        super().__init__(path, maxBytes=max_bytes, backupCount=BACKUP_COUNT,
                         encoding="utf-8")
        self.setFormatter(logging.Formatter("%(message)s"))

    def write(self, text):
        if text:
            self.handle(logging.LogRecord("webui.output", logging.INFO, "", 0,
                                          text, (), None))

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
