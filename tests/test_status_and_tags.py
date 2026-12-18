import json
import logging

import pytest
from config_classes import AlphaConfig, SimpleConfig
from config_classes import NestedConfig as Config

import cordage
from cordage import Series
from cordage.runner import RunContext

log = logging.getLogger(__name__)


def test_series_status_and_tag_filtering(settings, resources_path):
    settings.output_dir_format = "nested/structure/experiment{collision_suffix}"

    series_path = settings.base_output_dir / "nested" / "structure" / "experiment"

    def load_filtered(status=(), tag=()):
        return [
            exp
            for exp in cordage.load(series_path).members()
            if exp.has_status(*status) and exp.has_tag(*tag)
        ]

    def func(config: Config, cordage_trial: cordage.Trial):
        if config.alpha.a == 1:
            cordage_trial.manifest.add_tag("the_first")

        if config.alpha.a == 2:
            cordage_trial.manifest.add_tag("second")

            assert len(load_filtered()) == 2
            assert len(load_filtered(status=["complete"])) == 1
            assert len(load_filtered(status=["complete", "running"])) == 2

            cordage_trial.manifest.comment = "This is #not_the_first(?) run."

        if config.alpha.a == 3:
            cordage_trial.manifest.add_tag("not_the_first")

            raise RuntimeError()

    config_file = resources_path / "series_list.yml"

    with pytest.raises(RuntimeError):
        cordage.run(func, args=[str(config_file)], settings=settings)

    all_experiments = cordage.load(series_path).members()

    # experiments are sorted
    first, second, third = (manifest.output_dir for manifest in all_experiments)
    assert first is not None and second is not None and third is not None
    assert first < second < third

    assert len(load_filtered()) == 3
    assert len(load_filtered(status=["complete"])) == 2
    assert len(load_filtered(tag=["not_the_first"])) == 2
    assert len(load_filtered(tag=["not_the_first", "the_first"], status=["complete"])) == 2
    assert len(load_filtered(tag=["not_the_first"], status=["complete"])) == 1

    # Since we only load top level experiments, only the series should
    # show up
    assert len(cordage.scan(settings.base_output_dir)) == 1


def test_tag_helpers_do_not_mutate_annotations_on_read():
    manifest = cordage.Manifest(
        function="f",
        settings=cordage.Settings(),
        configuration={},
        annotations={"comment": "hi #world"},
    )

    assert manifest.explicit_tags == []
    assert set(manifest.tags) == {"world"}
    assert manifest.has_tag("world")
    assert manifest.has_tag()
    assert not manifest.has_tag("other")
    assert "tags" not in manifest.annotations

    manifest.add_tag("first", "first", "second")
    assert manifest.annotations["tags"] == ["first", "second"]
    assert manifest.has_tag("first", "missing")
    assert not manifest.has_tag("missing")


def test_annotation_comment(settings):
    test_comment = "Some string"

    def func(config: Config, cordage_trial):  # noqa: ARG001
        log.info(str(cordage_trial.annotations))

    cordage.run(
        func,
        args=["--alpha.a", "1", "--cordage-comment", test_comment],
        settings=settings,
    )

    exp = cordage.load(settings.base_output_dir / "experiment")
    assert exp.comment == test_comment
    assert exp.annotations["comment"] == test_comment


def test_annotation_comment_addition(settings, resources_path):
    test_comment = "Some string"
    expected_comment = f"Config file comment\n\n{test_comment}"

    def func(config: Config, cordage_trial):  # noqa: ARG001
        log.info(str(cordage_trial.annotations))

    conf_path = resources_path / "annotation.yaml"

    cordage.run(func, args=["--cordage-comment", test_comment, str(conf_path)], settings=settings)

    exp = cordage.load(settings.base_output_dir / "experiment")
    assert exp.comment == expected_comment
    assert exp.annotations["comment"] == expected_comment


def test_config_annotation_comment(settings, resources_path):
    expected_comment = "Config file comment"

    def func(config: Config, cordage_trial):  # noqa: ARG001
        log.info(str(cordage_trial.annotations))

    conf_path = resources_path / "annotation.yaml"

    cordage.run(func, args=[str(conf_path)], settings=settings)

    exp = cordage.load(settings.base_output_dir / "experiment")
    assert exp.comment == expected_comment
    assert exp.annotations["comment"] == expected_comment


def test_function_name_saving(settings, resources_path):
    def func(config: Config):
        pass

    conf_path = resources_path / "annotation.yaml"

    cordage.run(func, args=[str(conf_path)], settings=settings)


def test_aborted_trial(settings):
    def func(config: AlphaConfig):
        if config.a == 1:
            raise KeyboardInterrupt()

    context = RunContext(func, settings=settings)

    trial = context.parse_args(["--a", "2"])
    context.execute(trial)
    assert trial.status == "complete"

    with pytest.raises(KeyboardInterrupt):
        trial = context.parse_args(["--a", "1"])
        context.execute(trial)
    assert trial.status == "aborted"


def test_trial_annotations_are_independent(settings, tmp_path):
    config_file = tmp_path / "series.json"
    config_file.write_text(
        json.dumps(
            {
                "__series__": [{"a": 1}, {"a": 2}],
                "__cordage-comment__": "series comment",
            }
        )
    )

    def func(config: SimpleConfig, cordage_trial):
        pass

    series = cordage.run(func, args=[str(config_file)], settings=settings)
    assert isinstance(series, Series)
    assert series.manifest.comment == "series comment"
    assert json.loads((series.output_dir / "annotations.json").read_text()) == {
        "comment": "series comment"
    }

    first, second = series.trials
    assert first.annotations == {}
    assert second.annotations == {}
    assert json.loads((second.output_dir / "annotations.json").read_text()) == {}

    assert first.annotations is not second.annotations
    assert first.annotations is not series.annotations

    first.manifest.add_tag("only-first")
    assert first.manifest.tags == ["only-first"]
    assert second.manifest.tags == []
    assert "only-first" not in series.manifest.tags
