import pytest

from director.engine.durations import fit_durations


def test_already_valid_is_unchanged():
    assert fit_durations([5, 5, 5], 15, 4, 15) == [5, 5, 5]


def test_scales_up_longest_first():
    assert sum(fit_durations([4, 6], 15, 4, 15)) == 15


def test_scales_down_within_bounds():
    out = fit_durations([10, 10, 10], 15, 4, 15)
    assert sum(out) == 15 and all(4 <= d <= 15 for d in out)


def test_clamps_each_shot():
    out = fit_durations([1, 30], 19, 4, 15)
    assert sum(out) == 19 and all(4 <= d <= 15 for d in out)


def test_too_many_shots_is_rejected_with_hint():
    with pytest.raises(ValueError, match="at most 2 shots"):
        fit_durations([4, 4, 4], 9, 4, 15)


def test_too_few_shots_is_rejected_with_hint():
    with pytest.raises(ValueError, match="at least 2 shots"):
        fit_durations([20], 20, 4, 15)
