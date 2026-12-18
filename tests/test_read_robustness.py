"""Read-side regressions fixed by the query-API work.

Each test is a strict xfail until the structural step that fixes the
underlying issue lands; an unexpected pass then fails the suite so the
marker can be removed.
"""

from dataclasses import dataclass

import pytest

import cordage
from cordage.manifest import Manifest


@dataclass
class SimpleConfig:
    a: int = 42


def _no_op(config: SimpleConfig):
    pass


@pytest.mark.xfail(strict=True, reason="scan() misses a manifest in the scanned root (#236).")
def test_scan_includes_manifest_in_scanned_root(settings):
    experiment = cordage.run(_no_op, args=[], settings=settings)

    manifests = cordage.scan(experiment.output_dir)

    assert len(manifests) == 1
    assert manifests[0].output_dir == experiment.output_dir


@pytest.mark.xfail(strict=True, reason="series members() sorts lexicographically (#240).")
def test_series_members_are_in_trial_index_order(settings, tmp_path):
    root = tmp_path / "series"
    root.mkdir()
    for index in (1, 2, 10):
        child = root / str(index)
        child.mkdir()
        Manifest(
            function="f",
            settings=settings,
            configuration={},
            output_dir=child,
            additional_info={"trial_index": index},
        ).save()

    parent = Manifest(
        function="f",
        settings=settings,
        configuration={"series_spec": {"a": [1, 2, 10]}},
        output_dir=root,
    )

    assert [m.additional_info["trial_index"] for m in parent.members()] == [1, 2, 10]


@pytest.mark.xfail(strict=True, reason="a .json directory is treated as a manifest file (#243).")
def test_load_accepts_output_directory_ending_in_json(settings, tmp_path):
    output_dir = tmp_path / "run.json"
    cordage.run(_no_op, args=["--output_dir", str(output_dir)], settings=settings)

    loaded = cordage.load(output_dir)

    assert loaded.output_dir == output_dir
