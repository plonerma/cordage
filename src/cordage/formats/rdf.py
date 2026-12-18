"""The RDF output format: JSON-LD written with rdflib.

The file holds a single flat graph. Named graphs are introduced by the
reader when manifests are loaded into a Dataset for querying.
"""

from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING, Any

from rdflib import Graph, Namespace

from cordage.exceptions import CordageError
from cordage.utils.atomic_io import atomic_write

if TYPE_CHECKING:
    from cordage.manifest import Manifest
    from cordage.settings import Settings


CORDAGE_NAMESPACE = "https://plonerma.github.io/cordage/ns#"
DEFAULT_MANIFEST_NAME = "manifest.json"

CONTEXT = {
    "sc": "http://schema.org/",
    "dct": "http://purl.org/dc/terms/",
    "prov": "http://www.w3.org/ns/prov#",
    "wd": "http://www.wikidata.org/entity/",
    "wdt": "http://www.wikidata.org/prop/direct/",
    "cordage": CORDAGE_NAMESPACE,
}


def filename(settings: "Settings | None" = None) -> str:
    if settings is None or settings.manifest_name is None:
        return DEFAULT_MANIFEST_NAME
    return settings.manifest_name


def manifest_path(output_dir: PathLike, settings: "Settings | None" = None) -> Path:
    return Path(output_dir) / filename(settings)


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
