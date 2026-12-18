"""Tests for the RDF (JSON-LD) output format."""

import json

from config_classes import SimpleConfig
from rdflib import Dataset, Graph, Literal, Namespace, URIRef
from rdflib.graph import DATASET_DEFAULT_GRAPH_ID
from rdflib.namespace import PROV, RDF

import cordage
from cordage.__about__ import __version__
from cordage.formats.rdf import CORDAGE, STATUS_IRIS
from cordage.settings import Settings

SC = Namespace("http://schema.org/")


def _run_rdf(tmp_path):
    def func(config: SimpleConfig):
        pass

    return cordage.run(func, args=[], settings=Settings(out="rdf", base_output_dir=tmp_path))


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
    assert set(data["@context"]) == {"sc", "dct", "prov", "wd", "wdt", "cordage"}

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
