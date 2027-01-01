# SPDX-License-Identifier: GPL-3.0-or-later
"""Run blocking work away from GTK and deliver results on the main loop."""

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Event

from gi.repository import GLib

from bioscope import logger

_WORKERS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="bioscope-io")


def in_background[T](
    function: Callable[[], T],
    done: Callable[[T], object],
    failed: Callable[[], None] | None = None,
) -> Future[None]:
    """Run something that may wait for a disk, and hand the result to the main loop."""

    def deliver(result: T) -> bool:
        done(result)
        return GLib.SOURCE_REMOVE

    def run() -> None:
        try:
            GLib.idle_add(deliver, function())
        except Exception:
            logger.exception("Background task failed")
            if failed:
                GLib.idle_add(failed)

    return _WORKERS.submit(run)


class BackgroundTask:
    """Deliver only the latest result on the GTK thread, even after dispatch."""

    def __init__(self) -> None:
        self._stop: Event | None = None
        self._future: Future[None] | None = None

    @property
    def pending(self) -> bool:
        return self._stop is not None

    def cancel(self) -> None:
        if self._stop is not None:
            self._stop.set()
            if self._future is not None:
                self._future.cancel()
            self._clear()

    def _clear(self) -> None:
        self._stop = None
        self._future = None

    def start[T](
        self,
        work: Callable[[Event], T],
        done: Callable[[T], None],
        failed: Callable[[], None] | None = None,
    ) -> None:
        self.cancel()
        stop = self._stop = Event()

        def complete(result: T) -> None:
            if not stop.is_set():
                self._clear()
                done(result)

        def error() -> None:
            if not stop.is_set():
                self._clear()
                if failed:
                    failed()

        self._future = in_background(lambda: work(stop), complete, error)
