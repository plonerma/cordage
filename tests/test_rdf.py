"""Tests for the RDF (JSON-LD) output format."""

import json
from dataclasses import dataclass, field

from config_classes import SimpleConfig
from rdflib import Dataset, Graph, Literal, Namespace, URIRef
from rdflib.graph import DATASET_DEFAULT_GRAPH_ID
from rdflib.namespace import PROV, RDF

import cordage
from cordage.__about__ import __version__
from cordage.formats.rdf import CORDAGE, STATUS_IRIS
from cordage.settings import Settings

SC = Namespace("http://schema.org/")
XSD_NS = Namespace("http://www.w3.org/2001/XMLSchema#")


def _run_rdf(tmp_path, config_cls=SimpleConfig, args=None):
    def func(config: config_cls):
        pass

    return cordage.run(
        func,
        args=[] if args is None else args,
        settings=Settings(out="rdf", base_output_dir=tmp_path),
    )


def test_rdf_writer_writes_jsonld(tmp_path):
    exp = _run_rdf(tmp_path)
    data = json.loads((exp.output_dir / "manifest.json").read_text())

    assert data["@context"]["cordage"] == str(CORDAGE)
    # A flat graph is a @graph array with no named-graph identifier.
    assert "@graph" in data
    assert "@id" not in data


def test_rdf_writer_records_run_entity(tmp_path):
    exp = _run_rdf(tmp_path)
    graph = Graph().parse(exp.output_dir / "manifest.json", format="json-ld")
    assert exp.manifest.run_id is not None
    run = URIRef(exp.manifest.run_id)

    assert (run, RDF.type, CORDAGE.Run) in graph
    assert (run, CORDAGE.status, STATUS_IRIS[exp.manifest.status]) in graph
    assert len(list(graph.objects(run, PROV.startedAtTime))) == 1
    assert len(list(graph.objects(run, PROV.endedAtTime))) == 1


def test_rdf_writer_records_marker_and_agent(tmp_path):
    exp = _run_rdf(tmp_path)
    graph = Graph().parse(exp.output_dir / "manifest.json", format="json-ld")
    assert exp.manifest.run_id is not None
    run = URIRef(exp.manifest.run_id)
    children = Namespace(f"{run}#")
    marker = children.manifest
    agent = children.software

    assert (marker, RDF.type, CORDAGE.Manifest) in graph
    assert list(graph.objects(marker, CORDAGE.manifestVersion)) == [Literal(1)]
    assert (run, CORDAGE.manifest, marker) in graph
    assert (agent, RDF.type, PROV.SoftwareAgent) in graph
    assert (agent, RDF.type, SC.SoftwareApplication) in graph
    assert __version__ in {str(value) for value in graph.objects(agent, SC.softwareVersion)}


def test_rdf_document_round_trips_through_rdflib(tmp_path):
    """Parsed JSON-LD yields one flat graph with full IRIs."""
    exp = _run_rdf(tmp_path)
    path = exp.output_dir / "manifest.json"
    data = json.loads(path.read_text())
    assert set(data["@context"]) == {"sc", "dct", "prov", "wd", "wdt", "cordage", "sha256"}

    dataset = Dataset()
    dataset.parse(path, format="json-ld")
    named = [g for g in dataset.graphs() if g.identifier != DATASET_DEFAULT_GRAPH_ID]
    assert named == []

    graph = dataset.graph(DATASET_DEFAULT_GRAPH_ID)
    assert len(graph) > 0
    assert exp.manifest.run_id is not None
    run = URIRef(exp.manifest.run_id)

    assert (run, RDF.type, CORDAGE.Run) in graph
    assert (run, RDF.type, PROV.Activity) in graph
    assert (run, CORDAGE.status, STATUS_IRIS[exp.manifest.status]) in graph
    assert (run, CORDAGE.manifest, URIRef(f"{run}#manifest")) in graph
    assert (URIRef(f"{run}#software"), RDF.type, SC.SoftwareApplication) in graph


def test_rdf_writer_records_config_fields(tmp_path):
    exp = _run_rdf(tmp_path, args=["--a", "7"])
    graph = Graph().parse(exp.output_dir / "manifest.json", format="json-ld")
    assert exp.manifest.run_id is not None
    config = URIRef(f"{exp.manifest.run_id}#configuration")

    fields = list(graph.objects(config, SC.additionalProperty))
    names = {str(next(graph.objects(field, SC.name))) for field in fields}
    assert names == {"a", "b"}
    field_a = next(field for field in fields if str(next(graph.objects(field, SC.name))) == "a")

    assert next(graph.objects(field_a, SC.value)) == Literal(7, datatype=XSD_NS.integer)
    assert next(graph.objects(field_a, CORDAGE.configValueOrigin)) == CORDAGE.ConfigCliOrigin
    assert next(graph.objects(config, CORDAGE.allConfigValuesRecorded)) == Literal(True)


def test_rdf_terms_expand_to_full_iris(tmp_path):
    """Parsing the context resolves prefixed terms to full IRIs."""
    exp = _run_rdf(tmp_path, args=["--a", "3"])
    graph = Graph().parse(exp.output_dir / "manifest.json", format="json-ld")
    assert exp.manifest.run_id is not None
    config = URIRef(f"{exp.manifest.run_id}#configuration")
    field = next(
        field
        for field in graph.objects(config, URIRef("http://schema.org/additionalProperty"))
        if str(next(graph.objects(field, URIRef("http://schema.org/name")))) == "a"
    )

    assert (
        field,
        URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#type"),
        URIRef("https://plonerma.github.io/cordage/ns#ConfigField"),
    ) in graph
    assert (
        field,
        URIRef("https://plonerma.github.io/cordage/ns#configValueOrigin"),
        URIRef("https://plonerma.github.io/cordage/ns#ConfigCliOrigin"),
    ) in graph
    assert (
        config,
        URIRef("https://plonerma.github.io/cordage/ns#allConfigValuesRecorded"),
        Literal(True),
    ) in graph


def test_rdf_writer_records_file_origin(tmp_path):
    config_file = tmp_path / "config.json"
    config_file.write_text(json.dumps({"a": 5}))
    exp = _run_rdf(tmp_path, args=[str(config_file)])
    graph = Graph().parse(exp.output_dir / "manifest.json", format="json-ld")
    assert exp.manifest.run_id is not None
    run = URIRef(exp.manifest.run_id)
    config = URIRef(f"{run}#configuration")

    origins = [
        origin
        for field in graph.objects(config, SC.additionalProperty)
        for origin in graph.objects(field, CORDAGE.configValueOrigin)
        if (origin, RDF.type, CORDAGE.ConfigFileOrigin) in graph
    ]
    assert len(origins) == 1
    assert str(next(graph.objects(origins[0], CORDAGE.configFilePath))) == str(config_file)


def test_rdf_writer_records_unrecorded_fields(tmp_path):
    @dataclass
    class UncapturedConfig:
        a: list[int] = field(default_factory=lambda: [1, 2])

    exp = _run_rdf(tmp_path, config_cls=UncapturedConfig)
    graph = Graph().parse(exp.output_dir / "manifest.json", format="json-ld")
    assert exp.manifest.run_id is not None
    config = URIRef(f"{exp.manifest.run_id}#configuration")

    nodes = list(graph.objects(config, CORDAGE.unrecordedConfigField))
    assert [str(next(graph.objects(node, SC.name))) for node in nodes] == ["a"]
    assert next(graph.objects(config, CORDAGE.allConfigValuesRecorded)) == Literal(False)
