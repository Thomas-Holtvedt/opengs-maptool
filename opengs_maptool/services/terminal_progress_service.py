import sys
from typing import TextIO

from PyQt6.QtCore import QObject
from tqdm import tqdm

from opengs_maptool.controllers.task_controller import TaskController, ThreadTask
from opengs_maptool.models.progress_status import ProgressStatus


class TerminalProgressService(QObject):
    """Show the progress of background tasks as bars in the terminal.

    Does nothing without an interactive terminal, such as in the released
    Windows build (which has no stderr at all) or when output is redirected.
    """

    def __init__(self, task_controller: TaskController, stream: TextIO | None = None):
        super().__init__()
        self._stream = stream if stream is not None else sys.stderr
        self._bars: list[_TaskBar] = []
        if self._stream is not None and self._stream.isatty():
            task_controller.new_task_started.connect(self._on_new_task)

    def _on_new_task(self, task: ThreadTask) -> None:
        # Drop finished bars here rather than from their own signal handlers.
        self._bars = [bar for bar in self._bars if not bar.finished]
        self._bars.append(_TaskBar(task, self._stream))


class _TaskBar(QObject):
    """One tqdm bar, created once its task reports progress."""

    def __init__(self, task: ThreadTask, stream: TextIO):
        super().__init__()
        self._title = task.title
        self._stream = stream
        self._bar: tqdm | None = None
        self.finished = False

        signals = task.signals
        signals.task_progress_started.connect(self._on_started)
        signals.task_progress_phase_started.connect(self._on_phase_started)
        signals.task_progress_updated.connect(self._on_updated)
        signals.task_successful.connect(self._on_successful)
        signals.task_cancelled.connect(self._on_cancelled)
        signals.task_error.connect(self._on_error)

    def _on_started(self, status: ProgressStatus) -> None:
        self._bar = tqdm(
            total=status.total_steps, desc=self._title, file=self._stream, dynamic_ncols=True,
            # Steps are only weights, so their count is left out.
            bar_format="{desc}: {percentage:3.0f}%|{bar}| {elapsed}<{remaining}{postfix}",
        )

    def _on_phase_started(self, description: str, status: ProgressStatus) -> None:
        if self._bar is not None:
            self._bar.set_postfix_str(description, refresh=False)

    def _on_updated(self, status: ProgressStatus, steps_increased: int) -> None:
        if self._bar is not None:
            self._bar.update(status.completed_steps - self._bar.n)

    def _on_successful(self, result: object) -> None:
        self._finish("completed")

    def _on_cancelled(self) -> None:
        self._finish("cancelled")

    def _on_error(self, error: BaseException) -> None:
        self._finish("failed")

    def _finish(self, outcome: str) -> None:
        self.finished = True
        if self._bar is not None:
            self._bar.set_postfix_str(outcome)
            self._bar.close()
