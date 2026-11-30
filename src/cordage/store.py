"""Persistence for manifests and annotations.

All writes go through ``cordage.utils.atomic_io``, so readers never
observe a half-written file.
"""

import json
from os import PathLike
from pathlib import Path
from typing import Any

from cordage.manifest import Manifest
from cordage.utils.atomic_io import atomic_write
from cordage.utils.dict_io import read_dict_from_file
from cordage.utils.log import logger
from cordage.utils.serialization import DROPPED, sanitize_for_json


def manifest_path(output_dir: Path) -> Path:
    return Path(output_dir) / "cordage.json"


def annotations_path(output_dir: Path) -> Path:
    return Path(output_dir) / "annotations.json"


def save_manifest(manifest: Manifest) -> None:
    def invalid_obj_default(obj: object) -> None:
        logger.warning("Cannot serialize %s", str(obj))

    if manifest.output_dir is None:
        msg = "Cannot save a manifest whose output_dir is not set."
        raise RuntimeError(msg)

    path = manifest_path(manifest.output_dir)
    path.parent.mkdir(parents=True, exist_ok=True)

    data = manifest.to_dict()
    result = sanitize_for_json(data.get("result"), "result")
    if result is DROPPED:
        # the result itself is not serializable at all: drop the key
        data.pop("result", None)
    else:
        data["result"] = result

    with atomic_write(path) as fp:
        json.dump(data, fp, indent=4, default=invalid_obj_default)


def load_manifest(path: str | PathLike) -> Manifest:
    path = Path(path)
    if path.suffix != ".json":
        path = path / "cordage.json"

    manifest = Manifest.from_dict(read_dict_from_file(path))

    if manifest.output_dir != path.parent:
        logger.info(
            "Output dir is not correct anymore. Changing it to the actual directory "
            f"({manifest.output_dir} -> {path.parent})"
        )
        manifest.output_dir = path.parent

    return manifest


def save_annotations(path: Path, annotations: dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_write(path) as fp:
        json.dump(sanitize_for_json(annotations, "annotations"), fp, indent=4)


def load_annotations(path: Path) -> dict[str, Any]:
    path = Path(path)
    if not path.exists():
        return {}

    try:
        with path.open("r", encoding="utf-8") as fp:
            data = json.load(fp)
    except json.JSONDecodeError:
        logger.warning("Could not parse annotations file %s; using empty annotations.", path)
        return {}

    if not isinstance(data, dict):
        logger.warning(
            "Annotations file %s does not contain a JSON object; using empty annotations.",
            path,
        )
        return {}

    return data
