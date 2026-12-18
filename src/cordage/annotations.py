"""User-editable annotations for a run record.

Annotations (a free-form ``comment`` string and a list of ``tags``) are
stored in ``annotations.json`` next to ``cordage.json``. The file is
meant to be edited by hand while a run is in progress, so loading is
tolerant: a missing or malformed file yields empty annotations (with a
warning) instead of an error.
"""

import json
import re
from os import PathLike
from pathlib import Path
from typing import Any

from cordage.exceptions import CordageError
from cordage.utils.atomic_io import atomic_write
from cordage.utils.log import logger
from cordage.utils.plain_value_conversion import sanitize_plain_value

TAG_PATTERN = re.compile(r"\B#(\w*[a-zA-Z]+\w*)")

ANNOTATIONS_FILENAME = "annotations.json"


def annotations_path(output_dir: PathLike) -> Path:
    return Path(output_dir) / ANNOTATIONS_FILENAME


def save_annotations(path: PathLike, annotations: dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_write(path) as fp:
        json.dump(sanitize_plain_value(annotations, "annotations"), fp, indent=4)


def load_annotations(path: PathLike) -> dict[str, Any]:
    path = Path(path)
    if not path.exists():
        return {}

    try:
        with path.open("r", encoding="utf-8") as fp:
            data = json.load(fp)
    except (json.JSONDecodeError, UnicodeDecodeError):
        logger.warning("Could not parse annotations file %s; using empty annotations.", path)
        return {}

    if not isinstance(data, dict):
        logger.warning(
            "Annotations file %s does not contain a JSON object; using empty annotations.",
            path,
        )
        return {}

    return data


class AnnotationsMixin:
    """Annotation behavior for a recorded run.

    Expects the mixed-in class to provide ``output_dir`` and the
    ``annotations`` dict field (or property).
    """

    output_dir: Path | None

    @property
    def annotations_path(self) -> Path:
        if self.output_dir is None:
            msg = "The manifest has not been assigned an output directory yet."
            raise CordageError(msg)
        return annotations_path(self.output_dir)

    @property
    def tags(self) -> list:
        tags = set(self.explicit_tags)
        tags.update(re.findall(TAG_PATTERN, self.comment))
        return list(tags)

    @property
    def explicit_tags(self) -> list:
        return self.annotations.get("tags", [])

    def add_tag(self, *tags: str) -> None:
        explicit = self.annotations.setdefault("tags", [])
        for tag in tags:
            if tag not in explicit:
                explicit.append(tag)

    def has_tag(self, *tags: str) -> bool:
        if not tags:
            return True
        available = set(self.tags)
        return any(tag in available for tag in tags)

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
