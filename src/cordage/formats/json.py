"""The legacy JSON manifest format.

Writer and reader are byte-identical to the pre-registry implementation.
"""

import json
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cordage.annotations import load_annotations
from cordage.exceptions import CordageError
from cordage.formats import payload
from cordage.utils.atomic_io import atomic_write
from cordage.utils.dict_io import read_dict_from_file
from cordage.utils.log import logger

if TYPE_CHECKING:
    from cordage.manifest import Manifest
    from cordage.settings import Settings


DEFAULT_MANIFEST_NAME = "cordage.json"


def filename(settings: "Settings | None" = None) -> str:
    if settings is None or settings.manifest_name is None:
        return DEFAULT_MANIFEST_NAME
    return settings.manifest_name


def manifest_path(output_dir: PathLike, settings: "Settings | None" = None) -> Path:
    return Path(output_dir) / filename(settings)


def save_manifest(manifest: "Manifest") -> None:
    if manifest.output_dir is None:
        msg = "Cannot save a manifest whose output_dir is not set."
        raise CordageError(msg)

    path = manifest_path(manifest.output_dir, manifest.settings)
    path.parent.mkdir(parents=True, exist_ok=True)

    prepared = payload.prepare_manifest(manifest)
    if prepared.result_file is not None:
        payload.write_result_file(*prepared.result_file)

    with atomic_write(path) as fp:
        json.dump(prepared.data, fp, indent=4)


def load_manifest(
    path: str | PathLike,
    *,
    record_cls: Any,
    settings: "Settings | None" = None,
) -> "Manifest":
    path = Path(path)
    if path.suffix != ".json":
        path = path / filename(settings)

    raw = dict(read_dict_from_file(path))
    result_ref = raw.pop("result_ref", None)
    raw.pop("result_type", None)
    manifest = record_cls.from_dict(raw)
    if result_ref is not None:
        try:
            manifest.result = payload.read_result_file(path.parent / str(result_ref))
        except OSError:
            logger.warning("Could not read result file %s", result_ref)

    if manifest.output_dir != path.parent:
        logger.info(
            "Output dir is not correct anymore. Changing it to the actual directory "
            f"({manifest.output_dir} -> {path.parent})"
        )
        manifest.output_dir = path.parent

    manifest.annotations = load_annotations(path.parent / "annotations.json")
    return manifest
