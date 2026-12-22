"""Build the normalized payload shared by every output format."""

import json
from dataclasses import dataclass
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cordage.utils.atomic_io import atomic_write
from cordage.utils.field_path import ConfigFieldPath
from cordage.utils.plain_value_conversion import DROPPED, sanitize_plain_value

if TYPE_CHECKING:
    from cordage.manifest import Manifest


@dataclass(frozen=True)
class PreparedManifest:
    data: dict[str, Any]
    result_file: tuple[Path, str] | None
    config_values: dict[str, Any]
    config_dropped: tuple[tuple[str, str], ...]
    result_dropped: tuple[tuple[str, str], ...]
    result_text: str | None


def _prepare_result(
    manifest: "Manifest", data: dict[str, Any]
) -> tuple[tuple[Path, str] | None, str | None, tuple[tuple[str, str], ...]]:
    collected: list[tuple[str, str]] = []
    cleaned = sanitize_plain_value(data.get("result"), "result", dropped=collected)
    if cleaned is DROPPED:
        data.pop("result", None)
        data["result_type"] = type(manifest.result).__qualname__
        return None, None, ()

    text = json.dumps(cleaned, indent=4, sort_keys=True)
    if (
        manifest.output_dir is not None
        and len(text.encode()) > manifest.settings.result_max_inline_bytes
    ):
        path = result_file_path(manifest.output_dir, manifest.settings)
        data["result"] = None
        data["result_ref"] = path.name
        return (path, text), text, ()

    data["result"] = cleaned
    dropped = tuple((p.removeprefix("result."), t) for p, t in collected)
    return None, text, dropped


def _config_leaves(value: Any, prefix: tuple[str | int, ...] = ()) -> Any:
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str):
                yield from _config_leaves(item, (*prefix, key))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            yield from _config_leaves(item, (*prefix, index))
    else:
        yield prefix, value


def _prepare_config(manifest: "Manifest") -> tuple[dict[str, Any], tuple[tuple[str, str], ...]]:
    if manifest.is_series:
        # Keep series config whole so it round-trips on read.
        values = dict(manifest.configuration)
    else:
        leaves = _config_leaves(manifest.config())
        values = {ConfigFieldPath(path).format(): value for path, value in leaves}
    collected: list[tuple[str, str]] = []
    for name, value in list(values.items()):
        cleaned = sanitize_plain_value(value, name, dropped=collected)
        if cleaned is DROPPED:
            values.pop(name)
        else:
            values[name] = cleaned
    return values, tuple(collected)


def prepare_manifest(manifest: "Manifest") -> PreparedManifest:
    """Sanitize a record and decide inline vs result-file writing."""
    data = manifest.to_dict()
    for key, value in list(data.items()):
        if key == "result":
            continue
        cleaned = sanitize_plain_value(value, key)
        if cleaned is DROPPED:
            data.pop(key)
        else:
            data[key] = cleaned

    result_file, result_text, result_dropped = _prepare_result(manifest, data)
    config_values, config_dropped = _prepare_config(manifest)
    return PreparedManifest(
        data, result_file, config_values, config_dropped, result_dropped, result_text
    )


def result_file_path(output_dir: PathLike, settings: Any) -> Path:
    return Path(output_dir) / f"{settings.prefix}result.json"


def write_result_file(path: Path, text: str) -> None:
    """Atomically write the standalone result payload."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_write(path) as fp:
        fp.write(text)
        if not text.endswith("\n"):
            fp.write("\n")


def read_result_file(path: PathLike) -> Any:
    """Read a standalone result payload."""
    return json.loads(Path(path).read_text(encoding="utf-8"))
