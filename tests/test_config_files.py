"""Config-file loading must fail with CordageError, never with a raw
third-party exception (TomlDecodeError, yaml parser
errors, JSONDecodeError, OSError, ...) and never with an unrelated
AttributeError/TypeError.

Content problems (parse errors, non-mapping documents) raise
DecodingError; I/O problems (missing file, directory as path) raise a
plain CordageError.
"""

import pytest
from config_classes import SimpleConfig

import cordage
from cordage import exceptions


def run_with_config(tmp_path, settings, name, content):
    path = tmp_path / name
    path.write_text(content)

    def func(config: SimpleConfig):
        pass

    cordage.run(func, args=[str(path)], settings=settings)


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("bad.toml", "a = [unclosed\n"),
        ("bad.yaml", "a: [unclosed\n  b: [\n"),
        ("bad.json", "{ not json ]"),
        # An empty YAML document parses to None, which must not leak
        # downstream as an AttributeError/TypeError from the dict
        # handling.
        ("empty.yaml", ""),
    ],
    ids=["toml", "yaml", "json", "empty-yaml"],
)
def test_malformed_config_raises_decoding_error(settings, tmp_path, name, content):
    with pytest.raises(exceptions.DecodingError) as exc_info:
        run_with_config(tmp_path, settings, name, content)
    assert name in str(exc_info.value)


@pytest.mark.parametrize(
    "name",
    ["does_not_exist.toml", "config.json"],
    ids=["missing-file", "directory-with-known-extension"],
)
def test_config_io_error_raises_cordage_error(settings, tmp_path, name):
    def func(config: SimpleConfig):
        pass

    path = tmp_path / name
    if name == "config.json":
        # A directory *with* a known extension reaches open(), which
        # fails as an I/O error -> plain CordageError.
        path.mkdir()

    with pytest.raises(cordage.exceptions.CordageError) as exc_info:
        cordage.run(func, args=[str(path)], settings=settings)
    assert str(path) in str(exc_info.value)
    assert not isinstance(exc_info.value, exceptions.DecodingError)


def test_config_path_without_known_extension_raises_decoding_error(settings, tmp_path):
    # A directory has no recognizable extension, so it takes the
    # unknown-format path (DecodingError) rather than the I/O path.
    def func(config: SimpleConfig):
        pass

    with pytest.raises(exceptions.DecodingError) as exc_info:
        cordage.run(func, args=[str(tmp_path)], settings=settings)
    assert str(tmp_path) in str(exc_info.value)
