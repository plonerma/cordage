"""Read and write dictionaries from/to TOML, YAML, and JSON files."""

import json
from collections.abc import Callable, Mapping
from os import PathLike
from pathlib import Path
from typing import Any

import toml
from ruamel.yaml import YAML


def get_loader(extension: str) -> Callable:
    """Load module for reading a file with the given extension."""

    msg = f"Unrecognized file format: '.{extension}' (supported are .toml, .yaml, and .json)."
    if extension == "toml":
        return toml.load
    elif extension in ("yaml", "yml", "yl"):
        return YAML(typ="safe").load
    elif extension == "json":
        return json.load
    else:
        raise RuntimeError(msg)


def read_dict_from_file(path: PathLike) -> dict[str, Any]:
    """Read dictionary from toml, yaml, or json file.

    The file-type is inferred from the file extension.
    """
    extension = Path(path).suffix[1:]

    loader = get_loader(extension)

    with open(path, encoding="utf-8") as conf_file:
        return loader(conf_file)


def get_writer(extension: str) -> Callable:
    """Load module for reading a file with the given extension."""

    msg = f"Unrecognized file format: '.{extension}' (supported are .toml, .yaml, and .json)."
    if extension == "toml":
        return toml.dump
    elif extension in ("yaml", "yml", "yl"):
        return YAML(typ="safe").dump
    elif extension == "json":
        return json.dump
    else:
        raise RuntimeError(msg)


def write_dict_to_file(path: PathLike, data: Mapping[str, Any]) -> None:
    """Write dictionary to toml, yaml, or json file.

    The file-type is inferred from the file extension.
    """
    extension = Path(path).suffix[1:]

    writer = get_writer(extension)

    with open(path, "w", encoding="utf-8") as conf_file:
        writer(data, conf_file)
