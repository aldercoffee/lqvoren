"""Which graphics cards a model uses.

One model holds three settings:

    gpu        a card number, a list of numbers (or text like "1,0"), or "all"
    gpu-mode   "peer", "split" or "pool"; needed with several cards, refused with one
    gpu-share  one positive number per card; only with several cards, not with pool

`parse` and `used` only read `gpu`. `resolve` reads all three and turns them into
the settings to write plus at most one error message.

Drafted by the local Qwen4-35B-A3B, reviewed and tested by Claude.
"""

from __future__ import annotations

import math

KEYS = ("gpu", "gpu-mode", "gpu-share")

_ALL = "all"
_BAD_GPU = "Choose graphics cards by their numbers, each only once"
_BAD_SHARE = "Give one positive number for each of the {} graphics cards"
_ONE_CARD = ("This model runs on one graphics card. To use several, choose pool (a copy of the "
             "model on each card), or select one card")


# --- small helpers -------------------------------------------------------------

def _unset(value) -> bool:
    """True for None, a blank string and an empty list."""
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, list):
        return not value
    return False


def _is_all(value) -> bool:
    """True for "all" in any letter case, spaces around it allowed."""
    return isinstance(value, str) and value.strip().lower() == _ALL


def _known_cards(available):
    """Every card of the computer as a sorted list, or None when unknown."""
    if isinstance(available, list) and available:
        return sorted(available)
    return None


def _card_number(value) -> int:
    """One card number as a non-negative int, main card order kept."""
    if isinstance(value, bool):
        raise ValueError("a boolean is not a card number")
    if isinstance(value, int):
        number = value
    elif isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise ValueError("a card number is a whole number")
        number = int(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text.isdigit() or not text.isascii():
            raise ValueError("a card number is written with digits")
        number = int(text)
    else:
        raise ValueError("a card number is an int or a digit string")
    if number < 0:
        raise ValueError("a card number is not negative")
    return number


def _cards(values) -> list[int]:
    """Card numbers from several values, each card only once."""
    cards: list[int] = []
    for value in values:
        number = _card_number(value)
        if number in cards:
            raise ValueError("each graphics card only once")
        cards.append(number)
    return cards


def _share_number(value):
    """One positive share number; whole values as int, others as float."""
    if isinstance(value, bool):
        raise ValueError("a boolean is not a number")
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value.strip())
        except ValueError:
            raise ValueError("a share number is a number") from None
    else:
        raise ValueError("a share number is a number")
    if not math.isfinite(number) or number <= 0:
        raise ValueError("a share number is finite and positive")
    return int(number) if float(number).is_integer() else float(number)


def _shares(value, count: int) -> list:
    """gpu-share as exactly count positive numbers."""
    if isinstance(value, str):
        items = value.split(",")
    elif isinstance(value, list):
        items = value
    else:
        items = [value]
    if len(items) != count:
        raise ValueError("one number per card")
    return [_share_number(item) for item in items]


# --- public functions ----------------------------------------------------------

def parse(value, available: list[int] | None = None) -> list[int] | None:
    """Card numbers named by value, main card first, or None for nothing chosen."""
    if _unset(value):
        return None
    if _is_all(value):
        return _known_cards(available)
    if isinstance(value, list):
        return _cards(value)
    if isinstance(value, str):
        return _cards(value.split(","))
    if isinstance(value, (int, float)):
        return [_card_number(value)]
    raise ValueError("gpu names graphics cards")


def used(entry: dict, available: list[int] | None = None) -> list[int]:
    """The cards a run uses; falls back to the first card of the computer."""
    try:
        cards = parse(entry.get("gpu"), available)
    except ValueError:
        cards = None
    if cards is None:
        known = _known_cards(available)
        return [min(known)] if known else [0]
    return cards


def resolve(entry: dict, *, available: list[int] | None = None, modes: list[str] | None = None,
            max_gpus: int | None = None) -> tuple[dict, list[tuple[str, str]]]:
    """Settings to write for one model plus at most one (key, message) error."""
    gpu = entry.get("gpu")

    # 1. nothing chosen: mode and share are dropped
    if _unset(gpu):
        return {}, []

    # 2. "all" and the number of cards is unknown: copy the rest as it is
    if _is_all(gpu) and _known_cards(available) is None:
        settings = {"gpu": _ALL}
        for key in ("gpu-mode", "gpu-share"):
            if not _unset(entry.get(key)):
                settings[key] = entry.get(key)
        return settings, []

    # 3. the choice cannot be read
    try:
        cards = parse(gpu, available)
    except ValueError:
        return {}, [("gpu", _BAD_GPU)]
    if cards is None:
        return {}, []

    # 4. a chosen card is not in this computer
    known = _known_cards(available)
    if known:
        for number in cards:
            if number not in set(known):
                return {}, [("gpu", f"Graphics card {number} is not in this computer")]

    # 5. one card only: mode and share are dropped
    if len(cards) == 1:
        return {"gpu": cards[0]}, []

    count = len(cards)

    # 6a. several cards need a mode
    mode = entry.get("gpu-mode")
    if _unset(mode):
        return {}, [("gpu-mode", f"Choose how the {count} graphics cards work together")]
    mode = str(mode).strip()

    # 6b. the engine version does not know this mode
    if modes is not None and mode not in modes:
        return {}, [("gpu-mode", f"This engine version has no {mode} mode")]

    # 6c. more cards than the engine allows
    if max_gpus is not None and mode in ("peer", "split") and count > max_gpus:
        if max_gpus == 1:
            return {}, [("gpu-mode", _ONE_CARD)]
        return {}, [("gpu", f"This model uses at most {max_gpus} graphics cards in {mode} mode")]

    # 6d. shares: skipped when unset, dropped with pool
    settings = {"gpu": cards, "gpu-mode": mode}
    share = entry.get("gpu-share")
    if not _unset(share) and mode != "pool":
        try:
            settings["gpu-share"] = _shares(share, count)
        except ValueError:
            return {}, [("gpu-share", _BAD_SHARE.format(count))]

    # 6e. the whole setting
    return settings, []


# --- self-test -----------------------------------------------------------------
