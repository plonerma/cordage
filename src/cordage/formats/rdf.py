"""The RDF output format: JSON-LD written with rdflib.

The file holds a single flat graph. Named graphs are introduced by the
reader when manifests are loaded into a Dataset for querying.
"""

import json
import platform
from datetime import datetime
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import NAMESPACE_URL, uuid5

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import PROV, RDF, XSD

from cordage.__about__ import __version__
from cordage.exceptions import CordageError
from cordage.formats import payload
from cordage.type_defs import Status
from cordage.utils.atomic_io import atomic_write

if TYPE_CHECKING:
    from cordage.formats.payload import PreparedManifest
    from cordage.manifest import Manifest
    from cordage.settings import Settings
    from cordage.utils.provenance import Origin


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
    # Croissant term; schema.org has no page for it.
    "sha256": "http://schema.org/sha256",
}

SC = Namespace(CONTEXT["sc"])

STATIC_ORIGINS = {
    "default": CORDAGE.ConfigDefaultOrigin,
    "cli": CORDAGE.ConfigCliOrigin,
    "api": CORDAGE.ConfigApiOrigin,
    "series": CORDAGE.ConfigSeriesOrigin,
    "generated": CORDAGE.ConfigGeneratedOrigin,
}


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


def _value_literal(value: Any) -> Literal:
    if isinstance(value, bool):
        return Literal(value, datatype=XSD.boolean)
    if isinstance(value, int):
        return Literal(value, datatype=XSD.integer)
    if isinstance(value, float):
        return Literal(value, datatype=XSD.double)
    if isinstance(value, datetime):
        return Literal(value.isoformat(), datatype=XSD.dateTime)
    if isinstance(value, str):
        return Literal(value)
    if value is None:
        return Literal("null", datatype=RDF.JSON)
    return Literal(json.dumps(value, sort_keys=True, default=str), datatype=RDF.JSON)


def _origin_node(
    origin: "Origin",
    children: Namespace,
    graph: Graph,
    cache: dict[str, URIRef],
) -> URIRef:
    if origin.kind != "file":
        return STATIC_ORIGINS[origin.kind]

    source = str(origin.details.get("source", ""))
    if source in cache:
        return cache[source]

    node = children[f"config-file-{len(cache) + 1}"]
    graph.add((node, RDF.type, CORDAGE.ConfigFileOrigin))
    graph.add((node, CORDAGE.configFilePath, Literal(source)))
    sha256 = origin.details.get("sha256")
    if sha256:
        graph.add((node, SC.sha256, Literal(sha256)))
    cache[source] = node
    return node


def _add_config_fields(
    manifest: "Manifest",
    prepared: "PreparedManifest",
    graph: Graph,
    run: URIRef,
    children: Namespace,
) -> None:
    config = children.configuration
    graph.add((config, RDF.type, PROV.Entity))
    graph.add((config, RDF.type, CORDAGE.Configuration))
    graph.add((run, PROV.used, config))
    graph.add((config, CORDAGE.allConfigValuesRecorded, Literal(manifest.resolved_complete)))

    values = prepared.config_values
    unrecorded = {path.format() for path in manifest.skipped_fields()}
    unrecorded |= {name for name, _ in prepared.config_dropped}
    origin_cache: dict[str, URIRef] = {}

    for index, (path, node) in enumerate(manifest.provenance.walk(), start=1):
        if not path:
            continue
        name = path.format()
        record = children[f"config-field-{index}"]
        graph.add((record, RDF.type, CORDAGE.ConfigField))
        graph.add((record, RDF.type, SC.PropertyValue))
        graph.add((record, SC.name, Literal(name)))
        graph.add((config, SC.additionalProperty, record))

        origin = node.last_origin
        if origin is not None:
            graph.add(
                (
                    record,
                    CORDAGE.configValueOrigin,
                    _origin_node(origin, children, graph, origin_cache),
                )
            )

        if name not in values:
            continue
        graph.add((record, SC.value, _value_literal(values[name])))

    for index, name in enumerate(sorted(unrecorded), start=1):
        record = children[f"unrecorded-field-{index}"]
        graph.add((record, RDF.type, CORDAGE.unrecordedConfigField))
        graph.add((record, SC.name, Literal(name)))
        graph.add((record, CORDAGE.valueType, Literal("unknown")))
        graph.add((config, CORDAGE.unrecordedConfigField, record))


def _add_result(
    prepared: "PreparedManifest", graph: Graph, run: URIRef, children: Namespace
) -> None:
    result = children.result
    graph.add((result, RDF.type, CORDAGE.Result))
    graph.add((result, RDF.type, PROV.Entity))
    graph.add((result, PROV.wasGeneratedBy, run))

    data = prepared.data
    result_type = data.get("result_type")
    if result_type is not None:
        graph.add((result, CORDAGE.valueType, Literal(result_type)))
        return

    result_ref = data.get("result_ref")
    if result_ref is not None:
        graph.add((result, CORDAGE.resultPath, Literal(result_ref)))
    elif prepared.result_text is not None:
        graph.add((result, RDF.value, Literal(prepared.result_text, datatype=RDF.JSON)))

    for index, (name, type_name) in enumerate(prepared.result_dropped, start=1):
        node = children[f"unrecorded-result-{index}"]
        graph.add((node, RDF.type, CORDAGE.unrecordedResultField))
        graph.add((node, SC.name, Literal(name)))
        graph.add((node, CORDAGE.valueType, Literal(type_name)))
        graph.add((result, CORDAGE.unrecordedResultField, node))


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

    prepared = payload.prepare_manifest(manifest)
    if prepared.spill is not None:
        payload.write_spill(*prepared.spill)
    _add_config_fields(manifest, prepared, graph, run, children)
    _add_result(prepared, graph, run, children)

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
