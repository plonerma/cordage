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


def test_malformed_toml_raises_cordage_error(settings, tmp_path):
    with pytest.raises(exceptions.DecodingError) as exc_info:
        run_with_config(tmp_path, settings, "bad.toml", "a = [unclosed\n")
    assert "bad.toml" in str(exc_info.value)


def test_malformed_yaml_raises_cordage_error(settings, tmp_path):
    with pytest.raises(exceptions.DecodingError) as exc_info:
        run_with_config(tmp_path, settings, "bad.yaml", "a: [unclosed\n  b: [\n")
    assert "bad.yaml" in str(exc_info.value)


def test_malformed_json_raises_cordage_error(settings, tmp_path):
    with pytest.raises(exceptions.DecodingError) as exc_info:
        run_with_config(tmp_path, settings, "bad.json", "{ not json ]")
    assert "bad.json" in str(exc_info.value)


def test_empty_yaml_config_raises_cordage_error(settings, tmp_path):
    # An empty YAML document parses to None, which must not leak
    # downstream as an AttributeError/TypeError from the dict handling.
    with pytest.raises(exceptions.DecodingError) as exc_info:
        run_with_config(tmp_path, settings, "empty.yaml", "")
    assert "empty.yaml" in str(exc_info.value)


def test_missing_config_file_raises_cordage_error(settings, tmp_path):
    def func(config: SimpleConfig):
        pass

    with pytest.raises(cordage.exceptions.CordageError) as exc_info:
        cordage.run(func, args=[str(tmp_path / "does_not_exist.toml")], settings=settings)
    assert "does_not_exist.toml" in str(exc_info.value)
    assert not isinstance(exc_info.value, exceptions.DecodingError)


def test_config_path_without_known_extension_raises_decoding_error(settings, tmp_path):
    # A directory has no recognizable extension, so it takes the
    # unknown-format path (DecodingError) rather than the I/O path.
    def func(config: SimpleConfig):
        pass

    with pytest.raises(exceptions.DecodingError) as exc_info:
        cordage.run(func, args=[str(tmp_path)], settings=settings)
    assert str(tmp_path) in str(exc_info.value)


def test_config_path_with_json_extension_is_directory_raises_cordage_error(settings, tmp_path):
    # A directory *with* a known extension reaches the open() call,
    # which fails as an I/O error -> plain CordageError.
    path = tmp_path / "config.json"
    path.mkdir()

    def func(config: SimpleConfig):
        pass

    with pytest.raises(cordage.exceptions.CordageError) as exc_info:
        cordage.run(func, args=[str(path)], settings=settings)
    assert str(path) in str(exc_info.value)
    assert not isinstance(exc_info.value, exceptions.DecodingError)
