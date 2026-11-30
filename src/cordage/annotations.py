"""User-editable annotations for an experiment.

Annotations (a free-form ``comment`` string and a list of ``tags``) are
stored in ``annotations.json`` next to ``cordage.json``. It is meant to
be edited by hand while a run is in progress, so loading is tolerant:
a missing or malformed file yields empty annotations (with a warning)
instead of an error.
"""

import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from cordage.store import annotations_path, load_annotations, save_annotations

TAG_PATTERN = re.compile(r"\B#(\w*[a-zA-Z]+\w*)")


class AnnotationsMixin:
    """Adds annotation handling to an experiment.

    The mixed-in class must provide ``output_dir`` (as a property).
    """

    @property
    def output_dir(self) -> Path:
        raise NotImplementedError

    def __init__(self) -> None:
        self.annotations: dict[str, Any] = {}

    @property
    def annotations_path(self) -> Path:
        return annotations_path(self.output_dir)

    @property
    def tags(self) -> list:
        tags = set(self.explicit_tags)

        # implicit tags
        tags.update(re.findall(TAG_PATTERN, self.comment))

        return list(tags)

    @property
    def explicit_tags(self) -> list:
        if "tags" not in self.annotations:
            self.annotations["tags"] = []
        return self.annotations["tags"]

    def add_tag(self, *tags: Iterable) -> None:
        for t in tags:
            if t not in self.explicit_tags:
                self.explicit_tags.append(t)

    def has_tag(self, *tags: str) -> bool:
        return len(tags) == 0 or any(t in tags for t in self.tags)

    @property
    def comment(self) -> str:
        return self.annotations.get("comment", "") or ""

    @comment.setter
    def comment(self, value: str) -> None:
        self.annotations["comment"] = value

    def save_annotations(self) -> None:
        save_annotations(self.annotations_path, self.annotations)

    def load_annotations(self) -> None:
        self.annotations = load_annotations(self.annotations_path)
