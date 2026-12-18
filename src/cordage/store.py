from os import PathLike
from pathlib import Path
from typing import Literal

from cordage import formats
from cordage.exceptions import CordageError, ManifestLoadError
from cordage.manifest import Manifest, load_manifest
from cordage.settings import Settings
from cordage.utils.log import logger


def load(
    path: str | PathLike,
    *,
    load_series_trials: bool = True,
) -> Manifest:
    """Load the manifest at `path`.

    `path` may be an experiment directory or a manifest file inside it.
    For a series, members are loaded when `load_series_trials` is set;
    access them with `Manifest.members()`.

    Raises `cordage.exceptions.ManifestLoadError` if the manifest is
    missing, unreadable, malformed, or inconsistent; the original error
    is available as `__cause__`.
    """
    try:
        manifest = load_manifest(path, settings=Settings())
        manifest.load_annotations()
        if load_series_trials and manifest.is_series:
            manifest.members()
    except (CordageError, ValueError, RuntimeError, OSError) as exc:
        msg = f"Couldn't load '{path}': {exc}"
        raise ManifestLoadError(msg) from exc

    return manifest


def scan(
    results_path: str | PathLike,
    *,
    skip_hidden: bool = True,
    errors: Literal["raise", "warn", "skip"] = "warn",
) -> list[Manifest]:
    """Load all manifests below `results_path`.

    Series claim their subtree, so their members are not returned
    separately. Broken manifests are handled according to `errors`:
    `"raise"` aborts on the first failure, `"warn"` logs a warning and
    skips the manifest (the default), `"skip"` silently skips it.
    """
    if errors not in ("raise", "warn", "skip"):
        msg = f"`errors` must be one of 'raise', 'warn', 'skip', got {errors!r}."
        raise ValueError(msg)

    results_path = Path(results_path)

    parents: set[Path] = set()
    for name in formats.manifest_names():
        for p in results_path.rglob(f"*/{name}"):
            if skip_hidden and any(
                part.startswith(".") for part in (p.relative_to(results_path)).parts
            ):
                continue
            parents.add(p.parent)

    # shallowest first, so a series claims its subtree
    # before its trials
    candidates = sorted(parents, key=lambda p: (len(p.parts), str(p)))

    claimed_series: list[Path] = []
    run_ids: set[str] = set()
    manifests: list[Manifest] = []

    for path in candidates:
        if any(path == series_dir or series_dir in path.parents for series_dir in claimed_series):
            # an ancestor series already claimed this subtree
            continue

        try:
            manifest = load(path)
            if manifest.run_id is not None:
                if manifest.run_id in run_ids:
                    msg = f"Duplicate run UUID {manifest.run_id} in {path}."
                    raise ManifestLoadError(msg)
                run_ids.add(manifest.run_id)
        except ManifestLoadError as exc:
            if errors == "raise":
                raise
            if errors == "warn":
                logger.warning("%s", str(exc))
            continue

        if manifest.is_series:
            claimed_series.append(path)

        manifests.append(manifest)

    return sorted(manifests, key=lambda manifest: manifest.output_dir or Path())
