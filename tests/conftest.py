from pathlib import Path

import pytest

from cordage import Settings
from cordage.utils.serialization import from_dict as config_from_dict


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return config_from_dict(
        Settings,
        {
            "output_dir_format": "experiment{collision_suffix}",
            "base_output_dir": tmp_path / "results",
            "catch_exception": False,
        },
    )


@pytest.fixture(scope="module")
def resources_path():
    return Path(__file__).parent / "resources"
