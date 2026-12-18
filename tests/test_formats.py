"""Tests for the output-format registry and settings wiring."""

import json

import pytest
from config_classes import SimpleConfig
from rdflib import Graph, URIRef
from rdflib.namespace import RDF

import cordage
from cordage import formats
from cordage.exceptions import CordageError, InvalidValueError
from cordage.formats.rdf import CORDAGE_NAMESPACE, STATUS_IRIS
from cordage.manifest import manifest_path
from cordage.settings import Settings


def test_registry_formats(settings):
    assert settings.out == "json"
    assert settings.manifest_name is None
    assert formats.available_formats() == ("json", "rdf")
    assert formats.manifest_names() == ("cordage.json", "manifest.json")


def test_manifest_path_uses_settings(tmp_path):
    custom = Settings(
        base_output_dir=tmp_path,
        manifest_name="run.json",
        prefix="run-",
    )

    rdf = Settings(out="rdf", base_output_dir=tmp_path)

    assert manifest_path(tmp_path) == tmp_path / "cordage.json"
    assert manifest_path(tmp_path, custom) == tmp_path / "run.json"
    assert manifest_path(tmp_path, rdf) == tmp_path / "manifest.json"


def test_unknown_format_is_rejected():
    with pytest.raises(InvalidValueError, match="Unknown output format"):
        Settings(out="bogus")


def test_reserved_names_are_rejected_at_run_start(settings, tmp_path):
    (tmp_path / "cordage.json").write_text("{}")

    def func(config: SimpleConfig):
        pass

    with pytest.raises(CordageError, match="reserved name"):
        cordage.run(func, args=["--output_dir", str(tmp_path)], settings=settings)


def test_prefix_is_reserved_too(settings, tmp_path):
    (tmp_path / "cordage-config.json").write_text("{}")
    with pytest.raises(CordageError, match="reserved name"):
        formats.check_reserved_names(tmp_path, settings)


def test_run_writes_the_default_manifest_name(settings):
    def func(config: SimpleConfig):
        pass

    exp = cordage.run(func, args=[], settings=settings)
    assert (exp.output_dir / "cordage.json").exists()
    assert exp.manifest.run_id is not None
    assert exp.manifest.run_id.startswith("urn:uuid:")
    assert "run_id" not in json.loads((exp.output_dir / "cordage.json").read_text())


def test_rdf_writer_writes_jsonld(tmp_path):
    def func(config: SimpleConfig):
        pass

    exp = cordage.run(
        func,
        args=[],
        settings=Settings(out="rdf", base_output_dir=tmp_path),
    )
    data = json.loads((exp.output_dir / "manifest.json").read_text())

    assert data["@context"]["cordage"] == "https://plonerma.github.io/cordage/ns#"
    # A flat graph with one node is emitted as a top-level node.
    assert "@id" in data and "@graph" not in data


def test_rdf_writer_records_run_entity(tmp_path):
    def func(config: SimpleConfig):
        pass

    exp = cordage.run(
        func,
        args=[],
        settings=Settings(out="rdf", base_output_dir=tmp_path),
    )
    graph = Graph().parse(exp.output_dir / "manifest.json", format="json-ld")
    assert exp.manifest.run_id is not None
    run = URIRef(exp.manifest.run_id)

    assert (run, RDF.type, URIRef(f"{CORDAGE_NAMESPACE}Run")) in graph
    assert (run, URIRef(f"{CORDAGE_NAMESPACE}status"), STATUS_IRIS[exp.manifest.status]) in graph
    assert len(list(graph.objects(run, URIRef("http://www.w3.org/ns/prov#startedAtTime")))) == 1
    assert len(list(graph.objects(run, URIRef("http://www.w3.org/ns/prov#endedAtTime")))) == 1
