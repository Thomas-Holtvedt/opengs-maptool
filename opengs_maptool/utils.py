from typing import Any

def is_between(value: int | float, min_value: int | float, max_value: int | float) -> bool:
    """
    Check if a value is between two other values (inclusive).
    """
    return min_value <= value <= max_value

def is_int(value: Any) -> bool:
    """
    Check if a value is an integer.
    """
    return isinstance(value, int) and not isinstance(value, bool)
