"""Parsing helpers for the ``--trial-index`` CLI option."""

from cordage.type_defs import TrialIndices, TrialIndicesEntry


def _parse_index(text: str) -> int:
    index = text.strip()
    if not index.isdecimal():
        msg = "invalid index"
        raise ValueError(msg)
    return int(index)


def _parse_optional_index(text: str) -> int | None:
    index = text.strip()
    return _parse_index(index) if index else None


def match_trial_range_entry(value: str) -> TrialIndicesEntry:
    try:
        match value.split("-"):
            case [text]:
                # single index
                return _parse_index(text)

            case [start_text, end_text]:
                # range with either end open
                start = _parse_optional_index(start_text)
                end = _parse_optional_index(end_text)
                if start is None and end is None:
                    msg = "empty range"
                    raise ValueError(msg)
                return (start, end)

            case _:
                # more than one dash
                msg = "too many separators"
                raise ValueError(msg)
    except ValueError:
        msg = (
            f"'{value}' is not a trial index or range "
            "(expected 'I', 'I-J', '-J' or 'I-', with positive integers)."
        )
        raise ValueError(msg) from None


def match_trial_range(value: str) -> TrialIndices:
    return [match_trial_range_entry(v) for v in value.split(",")]
