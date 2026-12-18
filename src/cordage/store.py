from collections.abc import Sequence
from os import PathLike
from pathlib import Path
from typing import Any, Literal, overload

from rdflib import Dataset, Graph, Namespace, URIRef

from cordage import formats
from cordage.dataset import (
    DEFAULT_PREFIXES,
    DatasetBundle,
    build_dataset,
    check_errors,
    load_run_graph,
)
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


class ManifestCollection(Sequence[Manifest]):
    """The queryable sequence of records returned by `scan()`.

    Iteration, indexing and `len()` behave like a list of `Manifest`
    records. The rdflib dataset is built lazily on first query access;
    legacy records stay in the sequence but are absent from the dataset.
    """

    def __init__(
        self,
        manifests: list[Manifest],
        *,
        root: Path | None = None,
        errors: str = "warn",
    ) -> None:
        self._manifests = manifests
        self._root = root
        self._errors = errors
        self._bundle: DatasetBundle | None = None

    def __len__(self) -> int:
        return len(self._manifests)

    @overload
    def __getitem__(self, index: int) -> Manifest: ...

    @overload
    def __getitem__(self, index: slice) -> Sequence[Manifest]: ...

    def __getitem__(self, index: int | slice) -> Manifest | Sequence[Manifest]:
        return self._manifests[index]

    def _ensure_bundle(self) -> DatasetBundle:
        if self._bundle is None:
            if self._root is None:
                dataset = Dataset(default_union=True)
                for prefix, iri in DEFAULT_PREFIXES.items():
                    dataset.bind(prefix, Namespace(iri))
                self._bundle = DatasetBundle(dataset=dataset, skipped_legacy=0, sources={})
            else:
                self._bundle = build_dataset(self._root, errors=self._errors)
        return self._bundle

    @property
    def dataset(self) -> Dataset:
        """The union-queryable rdflib dataset, built on first access."""
        return self._ensure_bundle().dataset

    @property
    def skipped_legacy(self) -> int:
        """Number of legacy manifests left out of the query dataset."""
        return self._ensure_bundle().skipped_legacy

    def query(self, sparql: str) -> Any:
        """Run a SPARQL query over the union of all runs."""
        return self.dataset.query(sparql)

    def graph(self, run_id: str | URIRef) -> Graph:
        """Return the named graph for one run."""
        return self.dataset.graph(URIRef(str(run_id)))

    def reload(self, run_id: str | URIRef) -> Graph:
        """Re-read one run's manifest into its named graph."""
        bundle = self._ensure_bundle()
        identifier = URIRef(str(run_id))
        path = bundle.sources.get(identifier)
        if path is None:
            msg = f"Run {run_id} is not in this collection."
            raise CordageError(msg)
        _, graph = load_run_graph(path)
        target = bundle.dataset.graph(identifier)
        target.remove((None, None, None))
        for triple in graph:
            target.add(triple)
        return target


def scan(
    results_path: str | PathLike,
    *,
    skip_hidden: bool = True,
    errors: Literal["raise", "warn", "skip"] = "warn",
) -> ManifestCollection:
    """Load all manifests below `results_path`.

    Series claim their subtree, so their members are not returned
    separately. Broken manifests are handled according to `errors`:
    `"raise"` aborts on the first failure, `"warn"` logs a warning and
    skips the manifest (the default), `"skip"` silently skips it.

    Returns a `ManifestCollection`: a sequence of records that can also
    be queried with SPARQL.
    """
    check_errors(errors)

    results_path = Path(results_path)

    parents: set[Path] = set()
    for name in formats.manifest_names():
        direct = results_path / name
        if direct.is_file():
            parents.add(results_path)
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

    return ManifestCollection(
        sorted(manifests, key=lambda manifest: manifest.output_dir or Path()),
        root=results_path,
        errors=errors,
    )
