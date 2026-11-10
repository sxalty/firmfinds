"""Small helpers for the limits in usage.py: reading a limit from the environment, and
saying a wait in words."""

import os

HOUR = 3600


def int_setting(name: str, default: int) -> int:
    """A whole number of 1 or more from the environment, or the default if unset."""
    text = os.environ.get(name, "").strip()
    if not text:
        return default
    if not text.isdigit() or int(text) < 1:
        raise ValueError(f"{name} must be a whole number of 1 or more, not {text!r}.")
    return int(text)


def in_words(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    if minutes < 60:
        return "1 minute" if minutes == 1 else f"{minutes} minutes"
    hours = round(minutes / 60)
    if hours < 48:
        return "about 1 hour" if hours == 1 else f"about {hours} hours"
    return f"about {round(hours / 24)} days"
