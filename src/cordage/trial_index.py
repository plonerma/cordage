"""Parsing helpers for the ``--trial-index`` CLI option."""

import re

from cordage.type_defs import TrialIndices, TrialIndicesEntry

_TRIAL_INDEX_PATTERN = re.compile(
    r"^(?!-\s*$)"  # Not just a dash
    r"(?P<start>\d+)?"  # Optional range start
    r"\s*(?P<is_range>-)?"  # optional range indicator
    r"\s*(?P<end>\d+)??$"  # Optional range end (if only one number, start is used)
)


def match_trial_range_entry(value: str) -> TrialIndicesEntry:
    match = _TRIAL_INDEX_PATTERN.match(value.strip())
    if not match:
        msg = (
            f"'{value}' does not match the single index or range pattern "
            "(either 'I' or 'I-J', with positive ints I&J)."
        )
        raise ValueError(msg)

    # If '-' is included, a range is specified
    elif match.group("is_range"):
        start = match.group("start")
        if start is not None:
            start = int(start)

        end = match.group("end")
        if end is not None:
            end = int(end)

        return (start, end)

    else:
        return int(match.group("start"))


def match_trial_range(value: str) -> TrialIndices:
    return [match_trial_range_entry(v) for v in value.split(",")]
