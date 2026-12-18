"""The RDF output format: JSON-LD written with rdflib.

The file holds a single flat graph. Named graphs are introduced by the
reader when manifests are loaded into a Dataset for querying.
"""

import platform
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import NAMESPACE_URL, uuid5

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import PROV, RDF, XSD

from cordage.__about__ import __version__
from cordage.exceptions import CordageError
from cordage.type_defs import Status
from cordage.utils.atomic_io import atomic_write

if TYPE_CHECKING:
    from cordage.manifest import Manifest
    from cordage.settings import Settings


CORDAGE_NAMESPACE = "https://plonerma.github.io/cordage/ns#"
CORDAGE = Namespace(CORDAGE_NAMESPACE)
DEFAULT_MANIFEST_NAME = "manifest.json"

STATUS_IRIS = {status: CORDAGE[f"status{status.name.capitalize()}"] for status in Status}

CONTEXT = {
    "sc": "http://schema.org/",
    "dct": "http://purl.org/dc/terms/",
    "prov": "http://www.w3.org/ns/prov#",
    "wd": "http://www.wikidata.org/entity/",
    "wdt": "http://www.wikidata.org/prop/direct/",
    "cordage": CORDAGE_NAMESPACE,
}

SC = Namespace(CONTEXT["sc"])


def filename(settings: "Settings | None" = None) -> str:
    if settings is None or settings.manifest_name is None:
        return DEFAULT_MANIFEST_NAME
    return settings.manifest_name


def manifest_path(output_dir: PathLike, settings: "Settings | None" = None) -> Path:
    return Path(output_dir) / filename(settings)


def _run_id(manifest: "Manifest") -> URIRef:
    if manifest.run_id is not None:
        return URIRef(manifest.run_id)
    seed = f"{manifest.function}|{manifest.start_time}|{manifest.output_dir}"
    return URIRef(f"urn:uuid:{uuid5(NAMESPACE_URL, seed)}")


def save_manifest(manifest: "Manifest") -> None:
    """Serialize the graph as JSON-LD and write it atomically."""
    if manifest.output_dir is None:
        msg = "Cannot save a manifest whose output_dir is not set."
        raise CordageError(msg)

    path = manifest_path(manifest.output_dir, manifest.settings)
    path.parent.mkdir(parents=True, exist_ok=True)

    graph = Graph()
    for prefix, iri in CONTEXT.items():
        graph.bind(prefix, Namespace(iri))

    run = _run_id(manifest)
    children = Namespace(f"{run}#")
    graph.add((run, RDF.type, CORDAGE.Run))
    graph.add((run, RDF.type, PROV.Activity))
    if manifest.start_time is not None:
        graph.add(
            (
                run,
                PROV.startedAtTime,
                Literal(manifest.start_time.isoformat(), datatype=XSD.dateTime),
            )
        )
    if manifest.end_time is not None:
        graph.add(
            (
                run,
                PROV.endedAtTime,
                Literal(manifest.end_time.isoformat(), datatype=XSD.dateTime),
            )
        )
    graph.add((run, CORDAGE.status, STATUS_IRIS[manifest.status]))

    marker = children.manifest
    graph.add((marker, RDF.type, CORDAGE.Manifest))
    graph.add((marker, CORDAGE.manifestVersion, Literal(1)))
    graph.add((run, CORDAGE.manifest, marker))

    agent = children.software
    graph.add((agent, RDF.type, PROV.SoftwareAgent))
    graph.add((agent, RDF.type, SC.SoftwareApplication))
    graph.add((agent, SC.name, Literal("cordage")))
    graph.add((agent, SC.softwareVersion, Literal(__version__)))
    graph.add((agent, CORDAGE.pythonVersion, Literal(platform.python_version())))
    graph.add((run, PROV.wasAssociatedWith, agent))

    text = graph.serialize(format="json-ld", context=CONTEXT, indent=2)
    with atomic_write(path) as fp:
        fp.write(text)
        if not text.endswith("\n"):
            fp.write("\n")


def load_manifest(
    path: str | PathLike,
    *,
    record_cls: Any,
    settings: "Settings | None" = None,
) -> "Manifest":
    del path, record_cls, settings
    msg = "Reading RDF manifests is not implemented yet."
    raise CordageError(msg)
