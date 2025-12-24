from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable

from .config import PageConfig
from .db import TrackerDB
from .engine import check_one_page


@dataclass
class SchedulerState:
    is_running: bool = False
    last_run_ts: float | None = None
    last_error: str | None = None


class BackgroundScheduler:
    """Lightweight polling thread.

    Streamlit reruns scripts; this object should be created once via st.cache_resource.
    """

    def __init__(
        self,
        *,
        db: TrackerDB,
        pages_provider: Callable[[], list[PageConfig]],
        interval_seconds: int,
    ):
        self._db = db
        self._pages_provider = pages_provider
        self._interval_seconds = max(30, int(interval_seconds))
        self._state = SchedulerState()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def state(self) -> SchedulerState:
        return self._state

    def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                self._state.is_running = True
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._run_loop, name="page-tracker", daemon=True)
            self._thread.start()
            self._state.is_running = True

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            self._state.is_running = False

    def run_once(self) -> None:
        pages = self._pages_provider()
        for p in pages:
            check_one_page(self._db, p)

    def _run_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._state.last_error = None
                self.run_once()
                self._state.last_run_ts = time.time()
            except Exception as e:  # noqa: BLE001
                self._state.last_error = str(e)

            # Sleep in small increments for responsiveness on stop
            remaining = self._interval_seconds
            while remaining > 0 and not self._stop.is_set():
                step = min(1, remaining)
                time.sleep(step)
                remaining -= step
