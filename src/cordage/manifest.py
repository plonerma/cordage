import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from dataclasses import replace as dataclass_replace
from datetime import datetime
from os import PathLike
from pathlib import Path
from typing import Any

from cordage.settings import Settings
from cordage.type_defs import Status
from cordage.utils.log import logger
from cordage.utils.serialization import (
    from_dict,
    to_dict,
)


@dataclass
class Manifest:
    function: str

    settings: Settings

    configuration: dict[str, Any]

    output_dir: Path | None = None
    status: Status = Status.UNKNOWN

    start_time: datetime | None = None
    end_time: datetime | None = None

    result: Any = None

    parent_dir: Path | None = None

    additional_info: dict = field(default_factory=dict)

    @property
    def duration(self):
        assert self.end_time is not None and self.start_time is not None

        return self.end_time - self.start_time

    def replace(self, **changes):
        return dataclass_replace(self, **changes)

    @property
    def is_series(self):
        return isinstance(self.configuration, dict) and "series_spec" in self.configuration

    def to_dict(self):
        return to_dict(self)

    @classmethod
    def from_dict(cls, data: Mapping):
        return from_dict(cls, data)


class ManifestStore:
    def __init__(
        self,
        manifest: Manifest | None = None,
        /,
        settings: Settings | None = None,
        **kw,
    ):
        self.manifest: Manifest

        if manifest is not None:
            if settings is not None or len(kw) > 0:
                msg = "Using the `manifest` argument is incompatible with using other arguments."
                raise TypeError(msg)
            else:
                self.manifest = manifest
        else:
            if settings is None:
                settings = Settings()

            self.manifest = Manifest(settings=settings, **kw)

    @property
    def settings(self) -> Settings:
        return self.manifest.settings

    @property
    def output_dir(self) -> Path:
        if self.manifest.output_dir is None:
            msg = f"{self.__class__.__name__} has not been started yet."
            raise RuntimeError(msg)
        else:
            return self.manifest.output_dir

    @property
    def parent_dir(self) -> Path | None:
        return self.manifest.parent_dir

    def set_output_dir(self, path: Path):
        self.manifest.output_dir = path

    @property
    def manifest_path(self):
        return self.output_dir / "cordage.json"

    def save_manifest(self):
        md_dict = self.manifest.to_dict()

        with open(self.manifest_path, "w", encoding="utf-8") as fp:

            def invalid_obj_default(obj):
                logger.warning("Cannot serialize %s", str(obj))

            json.dump(md_dict, fp, indent=4, default=invalid_obj_default)

    @classmethod
    def load_manifest(cls, path: PathLike) -> Manifest:
        path = Path(path)
        if not path.suffix == ".json":
            path = path / "cordage.json"

        with path.open("r", encoding="utf-8") as fp:
            manifest_dict = json.load(fp)
            manifest = Manifest.from_dict(manifest_dict)

        if manifest.output_dir != path.parent:
            logger.info(
                f"Output dir is not correct anymore. Changing it to the actual directory"
                f"({manifest.output_dir} -> {path.parent})"
            )
            manifest.output_dir = path.parent

        return manifest


class Annotatable(ManifestStore):
    TAG_PATTERN = re.compile(r"\B#(\w*[a-zA-Z]+\w*)")

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)

        self.annotations = {}

    @property
    def tags(self):
        tags = set(self.explicit_tags)

        # implicit tags
        tags.update(re.findall(self.TAG_PATTERN, self.comment))

        return list(tags)

    @property
    def explicit_tags(self):
        if "tags" not in self.annotations:
            self.annotations["tags"] = []
        return self.annotations["tags"]

    def add_tag(self, *tags: Iterable):
        for t in tags:
            if t not in self.explicit_tags:
                self.explicit_tags.append(t)

    def has_tag(self, *tags: str):
        return len(tags) == 0 or any(t in tags for t in self.tags)

    @property
    def comment(self):
        return self.annotations.get("comment", "") or ""

    @comment.setter
    def comment(self, value):
        self.annotations["comment"] = value

    @property
    def annotations_path(self):
        return self.output_dir / "annotations.json"

    def save_annotations(self):
        with open(self.annotations_path, "w", encoding="utf-8") as fp:
            json.dump(self.annotations, fp, indent=4)

    def load_annotations(self):
        if self.annotations_path.exists():
            with self.annotations_path.open("r", encoding="utf-8") as fp:
                self.annotations = json.load(fp)
