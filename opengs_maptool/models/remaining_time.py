import time
from collections import deque
from typing import Callable

import opengs_maptool.config as config
from opengs_maptool.models.progress_status import ProgressStatus


class RemainingTimeEstimator:
    """Estimate how long a task still takes from its speed in the last seconds."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._samples: deque[tuple[float, int]] = deque()  # (time, completed steps)
        self._total_steps = 0

    def update(self, status: ProgressStatus) -> None:
        now = self._clock()
        self._total_steps = status.total_steps
        # Tasks report up to thousands of updates per second.
        if self._samples and now - self._samples[-1][0] < config.REMAINING_TIME_SAMPLE_INTERVAL:
            return
        self._samples.append((now, status.completed_steps))

        # Keep one sample older than the window, so slow tasks can be measured.
        while len(self._samples) > 2 and now - self._samples[1][0] >= config.REMAINING_TIME_WINDOW:
            self._samples.popleft()

    def get_seconds(self) -> float | None:
        """Remaining seconds, or None while there is too little data."""
        if len(self._samples) < 2:
            return None

        # Measured up to now, not up to the last update: a task that stalls
        # then gets a longer estimate instead of a frozen one.
        start_time, start_steps = self._samples[0]
        elapsed = self._clock() - start_time
        steps = self._samples[-1][1] - start_steps
        if elapsed < config.REMAINING_TIME_MIN_ELAPSED or steps <= 0:
            return None
        return (self._total_steps - self._samples[-1][1]) * elapsed / steps


def format_remaining_time(seconds: float) -> str:
    seconds = max(1, round(seconds))
    if seconds < 60:
        return f"~{seconds}s left"
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return f"~{minutes}m {seconds:02}s left"
    hours, minutes = divmod(minutes, 60)
    return f"~{hours}h {minutes:02}m left"
