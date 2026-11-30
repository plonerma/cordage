"""The package exposes its version as `cordage.__version__`."""

import cordage
import cordage.__about__


def test_version_exposed_and_matches_about():
    assert cordage.__version__ == cordage.__about__.__version__
    assert isinstance(cordage.__version__, str)
    assert "__version__" in cordage.__all__
