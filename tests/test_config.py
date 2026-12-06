import pytest

from director.core.config import Settings


@pytest.mark.parametrize(
    "kwargs",
    [
        {"llm_timeout_s": 0},
        {"llm_timeout_s": float("inf")},
        {"llm_max_attempts": 0},
        {"llm_max_retries": -1},
        {"max_shots": 0},
        {"max_duration_seconds": 3},
        {"default_duration_seconds": 30, "max_duration_seconds": 20},
    ],
)
def test_invalid_limits_are_rejected(kwargs):
    with pytest.raises(ValueError):
        Settings(_env_file=None, **kwargs)
