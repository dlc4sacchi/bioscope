# SPDX-License-Identifier: GPL-3.0-or-later
"""Bound local logs and keep media addresses out of shared diagnostics."""

import logging
import re
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import TextIO

_LOG_LIMIT = 1_000_000
_URI = re.compile(r"\b[a-zA-Z][a-zA-Z0-9+.-]*://[^\r\n]*")


def redact(text: str) -> str:
    """Credentials and signed tokens can appear anywhere in a media URI."""
    return _URI.sub("[URI]", text)


class _Formatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        # Redact after interpolation, including any exception text.
        return redact(super().format(record))


def handlers(path: Path | None, stream: TextIO | None = None) -> list[logging.Handler]:
    output: list[logging.Handler] = [logging.StreamHandler(stream)]
    if path:
        try:
            output.append(
                RotatingFileHandler(
                    path, maxBytes=_LOG_LIMIT, backupCount=1, encoding="utf-8"
                )
            )
        except OSError as error:
            print(f"Cannot open log file: {error}", file=stream or sys.stderr)
    formatter = _Formatter("%(levelname)s: %(name)s:%(lineno)d %(message)s")
    for handler in output:
        handler.setFormatter(formatter)
    return output


def debug_info(path: Path) -> str:
    """Older versions wrote unbounded logs containing full URLs."""
    with path.open("rb") as log:
        if log.seek(0, 2) > _LOG_LIMIT:
            log.seek(-_LOG_LIMIT, 2)
            log.readline()  # Discard the partial line, which may contain a token.
        else:
            log.seek(0)
        return redact(log.read().decode(errors="replace"))
