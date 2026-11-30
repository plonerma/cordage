"""Track the stack of currently running experiments.

Cordage supports nested experiments: an experiment started from within
a running experiment is registered as a child of it. The stack is kept
in a context variable, so nesting behaves correctly across threads and
async tasks, and no module-level global needs importing by user code.
"""

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from cordage.experiment import Experiment

_stack: ContextVar[tuple["Experiment", ...]] = ContextVar("run_stack", default=())


def current_experiment() -> "Experiment | None":
    """Return the innermost currently running experiment, or None."""
    stack = _stack.get()
    return stack[-1] if stack else None


def current_output_dir() -> Path | None:
    """Return the output directory of the innermost running
    experiment, or None."""
    experiment = current_experiment()
    return experiment.output_dir if experiment is not None else None


@contextmanager
def track_experiment(experiment: "Experiment") -> Generator["Experiment", None, None]:
    """Push `experiment` on the stack for the duration of the block.

    Sets ``experiment.manifest.parent_dir`` to the output
    directory of the enclosing experiment (if any), then enters and
    exits the experiment. If the experiment is already on top of the
    stack, it is yielded as-is.
    """
    if current_experiment() is experiment:
        yield experiment
        return

    outer = current_experiment()
    experiment.manifest.parent_dir = outer.output_dir if outer is not None else None
    token = _stack.set((*_stack.get(), experiment))
    try:
        with experiment:
            yield experiment
    finally:
        _stack.reset(token)
