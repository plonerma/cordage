"""Internal engine for the queryable `ManifestCollection`.

Builds an rdflib Dataset from RDF manifests in a directory tree: one
named graph per run keeps identifiers isolated while queries see the
union of all runs. This module is not part of the public API; `scan()`
exposes the dataset via the collection instead. It belongs to the read
layer and never imports the run lifecycle.
"""

import json
from dataclasses import dataclass
from os import PathLike
from pathlib import Path

from rdflib import Dataset, Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF

from cordage.exceptions import CordageError, ManifestLoadError
from cordage.formats import json as json_format
from cordage.formats import payload
from cordage.formats import rdf as rdf_format
from cordage.formats.rdf import CORDAGE
from cordage.utils.log import logger

DEFAULT_PREFIXES = rdf_format.CONTEXT


@dataclass(frozen=True)
class DatasetBundle:
    """The query dataset and the number of legacy manifests left out."""

    dataset: Dataset
    skipped_legacy: int


def _candidate_paths(root: Path) -> list[Path]:
    """Find manifest files below `root`, shallowest first."""
    names = (rdf_format.filename(), json_format.filename())
    found: set[Path] = set()
    for name in names:
        direct = root / name
        if direct.is_file():
            found.add(direct)
        found.update(path for path in root.rglob(f"*/{name}") if path.is_file())
    return sorted(found, key=lambda path: (len(path.relative_to(root).parts), str(path)))


def _add_result_files(graph: Graph, path: Path) -> None:
    """Add a result stored in a separate file as an RDF JSON literal."""
    for result in graph.subjects(RDF.type, CORDAGE.Result):
        reference = next(graph.objects(result, CORDAGE.resultPath), None)
        if reference is None or any(graph.objects(result, RDF.value)):
            continue
        try:
            value = payload.read_result_file(path.parent / str(reference))
        except OSError as exc:
            msg = f"Could not read result file {reference} from {path}: {exc}"
            raise ManifestLoadError(msg) from exc
        graph.add(
            (result, RDF.value, Literal(json.dumps(value, sort_keys=True), datatype=RDF.JSON))
        )


def build_dataset(root: str | PathLike) -> DatasetBundle:
    """Parse every RDF manifest below `root` into a named graph per run.

    Legacy manifests are skipped and counted; a broken manifest or a
    repeated run UUID raises `ManifestLoadError`.
    """
    directory = Path(root)
    if directory.is_file():
        paths = [directory]
        directory = directory.parent
    else:
        paths = _candidate_paths(directory)

    dataset = Dataset(default_union=True)
    for prefix, iri in DEFAULT_PREFIXES.items():
        dataset.bind(prefix, Namespace(iri))

    skipped_legacy = 0
    seen: dict[URIRef, Path] = {}
    for path in paths:
        if path.name != rdf_format.filename():
            skipped_legacy += 1
            continue
        try:
            graph = rdf_format.parse_graph(path)
            runs = set(graph.subjects(RDF.type, CORDAGE.Run))
            if len(runs) != 1:
                msg = f"Expected one run entity in {path}, found {len(runs)}."
                raise CordageError(msg)
            run = runs.pop()
            if not isinstance(run, URIRef):
                msg = f"Invalid run identifier in {path}: {run!r}."
                raise CordageError(msg)
            if run in seen:
                msg = f"Duplicate run UUID {run} in {path} and {seen[run]}."
                raise ManifestLoadError(msg)
            _add_result_files(graph, path)
            target = dataset.graph(run)
            for triple in graph:
                target.add(triple)
            seen[run] = path
        except ManifestLoadError:
            raise
        except (CordageError, OSError, ValueError) as exc:
            msg = f"Could not load manifest {path}: {exc}"
            raise ManifestLoadError(msg) from exc

    if skipped_legacy:
        logger.warning(
            "Skipped %d legacy manifest(s); queries cover RDF manifests only.", skipped_legacy
        )
    return DatasetBundle(dataset=dataset, skipped_legacy=skipped_legacy)
