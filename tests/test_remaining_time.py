import pytest

from opengs_maptool.models.progress_status import ProgressStatus
from opengs_maptool.models.remaining_time import RemainingTimeEstimator, format_remaining_time


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


def _run(estimator, clock, points):
    for clock.now, completed in points:
        estimator.update(ProgressStatus(total_steps=1000, completed_steps=completed))


def test_constant_speed(clock):
    estimator = RemainingTimeEstimator(clock)
    _run(estimator, clock, [(t, t * 100) for t in range(5)])
    assert estimator.get_seconds() == pytest.approx(6)


def test_no_estimate_without_enough_data(clock):
    estimator = RemainingTimeEstimator(clock)
    assert estimator.get_seconds() is None
    _run(estimator, clock, [(0, 0), (0.5, 100)])
    assert estimator.get_seconds() is None


def test_only_the_last_seconds_count(clock):
    """A slow start must not distort the estimate once the task runs faster."""
    estimator = RemainingTimeEstimator(clock)
    _run(estimator, clock, [(0, 0), (100, 10)] + [(100 + t, 10 + t * 50) for t in range(1, 13)])
    assert estimator.get_seconds() == pytest.approx((1000 - 610) / 50)


def test_estimate_grows_while_the_task_stalls(clock):
    estimator = RemainingTimeEstimator(clock)
    _run(estimator, clock, [(0, 0), (2, 500)])
    before = estimator.get_seconds()
    clock.now = 4
    assert estimator.get_seconds() > before


@pytest.mark.parametrize("seconds, text", [
    (0.2, "~1s left"), (59.4, "~59s left"), (59.6, "~1m 00s left"),
    (80, "~1m 20s left"), (3720, "~1h 02m left"),
])
def test_format(seconds, text):
    assert format_remaining_time(seconds) == text
