"""Building a query Dataset from a tree of RDF manifests."""

import logging
import shutil

import pytest
from config_classes import SimpleConfig
from rdflib import URIRef
from rdflib.graph import DATASET_DEFAULT_GRAPH_ID
from rdflib.namespace import RDF

import cordage
from cordage.dataset import build_dataset
from cordage.exceptions import ManifestLoadError
from cordage.formats.rdf import CORDAGE, CORDAGE_NAMESPACE
from cordage.settings import Settings


def _run_rdf(tmp_path, settings=None):
    def func(config: SimpleConfig):
        pass

    return cordage.run(
        func,
        args=[],
        settings=Settings(out="rdf", base_output_dir=tmp_path) if settings is None else settings,
    )


def _run_legacy(tmp_path):
    def func(config: SimpleConfig):
        pass

    return cordage.run(func, args=[], settings=Settings(out="json", base_output_dir=tmp_path))


def test_build_dataset_reports_legacy_skips(tmp_path, caplog, monkeypatch):
    _run_legacy(tmp_path)
    rdf_run = _run_rdf(tmp_path)
    # Runs disable propagation globally; restore it for this assertion.
    monkeypatch.setattr(logging.getLogger("cordage"), "propagate", True)

    with caplog.at_level("WARNING", logger="cordage"):
        bundle = build_dataset(tmp_path)

    assert bundle.skipped_legacy == 1
    named = {
        g.identifier for g in bundle.dataset.graphs() if g.identifier != DATASET_DEFAULT_GRAPH_ID
    }
    assert named == {URIRef(rdf_run.manifest.run_id)}
    assert "Skipped 1 legacy manifest" in caplog.text


def test_build_dataset_has_one_named_graph_per_run(tmp_path):
    first = _run_rdf(tmp_path)
    second = _run_rdf(tmp_path)

    bundle = build_dataset(tmp_path)

    named = {
        g.identifier for g in bundle.dataset.graphs() if g.identifier != DATASET_DEFAULT_GRAPH_ID
    }
    assert named == {URIRef(first.manifest.run_id), URIRef(second.manifest.run_id)}
    query = f"PREFIX cordage: <{CORDAGE_NAMESPACE}> SELECT ?run WHERE {{ ?run a cordage:Run }}"
    assert {str(row[0]) for row in bundle.dataset.query(query)} == {
        str(identifier) for identifier in named
    }


def test_build_dataset_reads_result_file(tmp_path):
    settings = Settings(out="rdf", base_output_dir=tmp_path, result_max_inline_bytes=10)

    def func(config: SimpleConfig):  # noqa: ARG001
        return {"data": "x" * 100}

    experiment = cordage.run(func, args=[], settings=settings)
    assert experiment.manifest.run_id is not None
    assert (experiment.output_dir / "cordage-result.json").is_file()

    bundle = build_dataset(tmp_path)
    graph = bundle.dataset.graph(URIRef(experiment.manifest.run_id))
    result = next(graph.subjects(RDF.type, CORDAGE.Result))
    value = next(graph.objects(result, RDF.value), None)
    assert value is not None
    assert "x" * 100 in str(value)


def test_build_dataset_rejects_duplicate_run_ids(tmp_path):
    experiment = _run_rdf(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    shutil.copy(experiment.output_dir / "manifest.json", other / "manifest.json")

    with pytest.raises(ManifestLoadError, match="Duplicate run UUID"):
        build_dataset(tmp_path)
