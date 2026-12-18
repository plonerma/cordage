"""The queryable sequence returned by `cordage.scan()`."""

import logging
from dataclasses import dataclass

import pytest
from rdflib import URIRef
from rdflib.graph import DATASET_DEFAULT_GRAPH_ID
from rdflib.namespace import RDF

import cordage
from cordage.dataset import build_dataset
from cordage.exceptions import ManifestLoadError
from cordage.formats.rdf import CORDAGE
from cordage.settings import Settings


@dataclass
class SimpleConfig:
    a: int = 42


def _run(tmp_path, out):
    def func(config: SimpleConfig):
        pass

    return cordage.run(func, args=[], settings=Settings(out=out, base_output_dir=tmp_path))


def test_scan_returns_sequence_of_manifests(tmp_path):
    first = _run(tmp_path, "rdf")
    second = _run(tmp_path, "rdf")

    collection = cordage.scan(tmp_path)

    assert isinstance(collection, cordage.ManifestCollection)
    assert len(collection) == 2
    first_item, second_item = collection
    assert {first_item.output_dir, second_item.output_dir} == {
        first.output_dir,
        second.output_dir,
    }
    assert collection[0].output_dir == first.output_dir


def test_collection_query_uses_prebound_prefixes(tmp_path):
    first = _run(tmp_path, "rdf")
    second = _run(tmp_path, "rdf")
    collection = cordage.scan(tmp_path)

    query = "SELECT ?run WHERE { ?run a cordage:Run }"
    assert {str(row[0]) for row in collection.query(query)} == {
        first.manifest.run_id,
        second.manifest.run_id,
    }
    query_with_rdf = "SELECT ?run WHERE { ?run rdf:type cordage:Run }"
    assert len(list(collection.query(query_with_rdf))) == 2


def test_collection_graph_and_reload(tmp_path):
    experiment = _run(tmp_path, "rdf")
    run = URIRef(experiment.manifest.run_id)
    collection = cordage.scan(tmp_path)

    graph = collection.graph(str(run))
    assert (run, RDF.type, CORDAGE.Run) in graph
    graph.remove((run, RDF.type, CORDAGE.Run))
    assert (run, RDF.type, CORDAGE.Run) not in graph

    reloaded = collection.reload(str(run))
    assert (run, RDF.type, CORDAGE.Run) in reloaded
    assert (run, RDF.type, CORDAGE.Run) in graph


def test_collection_keeps_legacy_records_and_counts_skips(tmp_path):
    legacy = _run(tmp_path, "json")
    rdf_run = _run(tmp_path, "rdf")

    collection = cordage.scan(tmp_path)

    assert len(collection) == 2
    assert {record.output_dir for record in collection} == {
        legacy.output_dir,
        rdf_run.output_dir,
    }
    assert collection.skipped_legacy == 1


def _write_broken_manifest(directory):
    directory.mkdir(parents=True)
    (directory / "manifest.json").write_text("{ not json")


def test_collection_errors_warn_skips_broken_manifest(tmp_path, caplog, monkeypatch):
    valid = _run(tmp_path, "rdf")
    _write_broken_manifest(tmp_path / "broken")
    monkeypatch.setattr(logging.getLogger("cordage"), "propagate", True)

    collection = cordage.scan(tmp_path, errors="warn")
    assert len(collection) == 1

    with caplog.at_level("WARNING", logger="cordage"):
        dataset = collection.dataset

    named = [g for g in dataset.graphs() if g.identifier != DATASET_DEFAULT_GRAPH_ID]
    assert [g.identifier for g in named] == [URIRef(valid.manifest.run_id)]
    assert "broken" in caplog.text.lower()


def test_collection_errors_skip_is_silent(tmp_path, caplog, monkeypatch):
    _run(tmp_path, "rdf")
    _write_broken_manifest(tmp_path / "broken")
    monkeypatch.setattr(logging.getLogger("cordage"), "propagate", True)

    collection = cordage.scan(tmp_path, errors="skip")
    with caplog.at_level("WARNING", logger="cordage"):
        dataset = collection.dataset

    named = [g for g in dataset.graphs() if g.identifier != DATASET_DEFAULT_GRAPH_ID]
    assert len(named) == 1
    assert "broken" not in caplog.text


def test_build_dataset_errors_raise_on_broken_manifest(tmp_path):
    _run(tmp_path, "rdf")
    _write_broken_manifest(tmp_path / "broken")

    with pytest.raises(ManifestLoadError):
        build_dataset(tmp_path, errors="raise")
