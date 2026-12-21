"""Characterization tests for experiment and trial construction."""

import pytest
from config_classes import SimpleConfig as Config

import cordage
from cordage.manifest import Manifest
from cordage.type_defs import Status
from cordage.utils.provenance import Origin


def _record(settings, configuration=None, **fields):
    return Manifest(
        function="func",
        settings=settings,
        configuration={} if configuration is None else configuration,
        **fields,
    )


def _series_record(settings, *, series_spec=None, **fields):
    return _record(
        settings,
        configuration={
            "base_config": {"a": 0},
            "series_spec": series_spec,
            "trial_indices": None,
        },
        record_type="series",
        **fields,
    )


def test_manifest_or_fields_are_mutually_exclusive(settings):
    record = _record(settings)

    with pytest.raises(TypeError):
        cordage.Experiment(record, function="other")
    with pytest.raises(TypeError):
        cordage.Trial(record, config={"a": 1})
    with pytest.raises(TypeError):
        cordage.Series(record, base_config={"a": 1})


def test_trial_from_series_resets_trial_fields(settings, tmp_path):
    record = _series_record(
        settings,
        series_spec={"a": [1, 2]},
        output_dir=tmp_path / "series",
        status=Status.PENDING,
        additional_info={"source": "series"},
        annotations={"comment": "series", "tags": ["s"]},
    )
    series = cordage.Series(record, config_cls=Config)

    trial = series.make_trial(configuration={"a": 1}, additional_info={"trial_index": 1})

    assert trial.manifest.output_dir is None
    assert trial.manifest.parent_dir is None
    assert trial.manifest.configuration == {"a": 1}
    assert trial.manifest.additional_info == {"trial_index": 1}
    assert trial.manifest.annotations == {}
    assert trial.manifest.status is Status.UNKNOWN
    assert trial.manifest.function == "func"
    assert trial.manifest.settings is settings
    assert trial.warn_overlaps is False


def test_trial_provenance_is_a_copy(settings):
    record = _series_record(settings, series_spec={"a": [1, 2]})
    record.provenance.record_source(("a",), 0, Origin(kind="cli"))
    series = cordage.Series(record, config_cls=Config)

    trial = series.make_trial(configuration={"a": 1})

    assert trial.manifest.provenance is not series.manifest.provenance


def test_singular_trial_inherits_series_annotations(settings):
    record = _series_record(
        settings,
        series_spec=None,
        annotations={"comment": "series", "tags": ["s"]},
    )
    series = cordage.Series(record, config_cls=Config)

    assert len(series.trials) == 1
    assert series.trials[0].manifest.annotations == series.annotations


def test_additional_info_must_be_a_dict(settings):
    record = _series_record(settings, series_spec={"a": [1, 2]})
    series = cordage.Series(record, config_cls=Config)

    with pytest.raises(TypeError, match="additional_info must be a dict"):
        series.make_trial(additional_info="bad")


def test_from_manifest_wraps_existing_record(settings):
    record = _record(settings, configuration={"a": 1})

    assert cordage.Experiment.from_manifest(record).manifest is record
    assert cordage.Trial.from_manifest(record).manifest is record

    series_record = _series_record(settings, series_spec=None)
    assert cordage.Series.from_manifest(series_record).manifest is series_record


def test_from_fields_builds_new_records(settings):
    experiment = cordage.Experiment.from_fields(
        function="func", settings=settings, configuration={"a": 1}
    )
    assert experiment.manifest.configuration == {"a": 1}

    series = cordage.Series.from_fields(
        function="func",
        settings=settings,
        base_config={"a": 0},
        series_spec=None,
        trial_indices=None,
    )
    assert len(series.trials) == 1


def test_replace_for_trial_resets_fields(settings, tmp_path):
    record = _series_record(
        settings,
        series_spec={"a": [1, 2]},
        output_dir=tmp_path / "series",
        annotations={"comment": "series"},
        status=Status.PENDING,
    )
    record.run_id = "urn:uuid:series"

    child = record.replace_for_trial(configuration={"a": 1}, additional_info={"trial_index": 1})

    assert child is not record
    assert child.output_dir is None
    assert child.parent_dir is None
    assert child.configuration == {"a": 1}
    assert child.additional_info == {"trial_index": 1}
    assert child.annotations == {}
    assert child.status is Status.UNKNOWN
    assert child.provenance is not record.provenance
    assert child.run_id is None
    assert child.function == record.function
