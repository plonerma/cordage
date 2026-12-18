# Implementation Notes

Architecture and design invariants of the codebase. For development workflow
and tooling, see the [contributing guide](https://github.com/plonerma/cordage/blob/main/CONTRIBUTING.md).

## Layering

Dependencies point downwards only:

```
__init__ / cli / runner  →  experiment / store / logging_setup  →  manifest / annotations / formats / settings / series_spec  →  type_defs / exceptions / utils
```

- `cordage.utils` is a leaf package: it imports nothing from cordage except
  `cordage.exceptions` and `cordage.type_defs`.
- `settings.py`, `manifest.py`, `annotations.py`, `series_spec.py`
  import none of `runner`, `cli`, or `experiment`.
- `series_spec.py` performs no I/O.
- `experiment.py` owns the run lifecycle (`start`/`end`, output-directory
  creation) and the executable record flavors (`Trial`, `Series`).
- `store.py` owns the read API (`load`/`scan` and `ManifestCollection`);
  `logging_setup.py` owns run-scoped handler attachment. Neither imports
  `experiment`.
- `dataset.py` is the internal engine behind the collection's lazy rdflib
  Dataset: one named graph per run, per-file base IRIs and no upward imports.
- `formats/` holds the writer/reader registry; `manifest.py` delegates
  persistence to it, and formats never import `experiment`.
- `formats/payload.py` prepares the sanitized record and result-file decisions;
  format modules only encode the prepared payload.
- `runner.py` owns argument parsing and the call loop (`RunContext`,
  `run_experiment`). It imports `experiment` (never the other way round).
- `cordage.json` / `annotations.json` are written by `manifest.py` /
  `annotations.py` (atomic temp-file + rename).
- No module-level mutable state, except the `run_stack` context variable.
- `cordage/__init__.py` defines the public API (`__all__`); everything else
  is internal.

## Where serialization lives

| Concern | Module |
|---|---|
| Generic Python value ⇄ plain JSON-compatible data | `utils/plain_value_conversion.py` (`to_dict`, `from_dict`, `sanitize_plain_value`) |
| Record → prepared payload (defaults, result/result file) | `formats/payload.py` |
| JSON encoding | `formats/json.py` |
| JSON-LD encoding + RDF entities | `formats/rdf.py` |
| Registry + dispatch | `formats/__init__.py` |

## Logging

- Log through `logging.getLogger("cordage")` only (`utils/log.py`); the
  `cordage` logger does not propagate.
- Handler setup and teardown live in `logging_setup.py`.
- The root logger is left untouched. User loggers are captured via
  run-scoped root-logger handlers for the duration of a run and restored
  afterwards (`Settings.capture_user_logs`, default on).

## Errors

- `DecodingError` — a file could not be turned into an object (malformed
  TOML/YAML/JSON, empty or non-mapping document, unrecognized extension).
- `MissingValueError` / `InvalidValueError` — the document was parsed, but a
  value is missing or invalid.
- `ConfigConflictError` — one config source sets a path twice or gives it
  incompatible shapes.
- `CordageError` — everything else (I/O failures, invalid run state).
- `ManifestLoadError` — a manifest could not be loaded (missing, unreadable,
  malformed, or inconsistent); raised by `cordage.load`/`cordage.scan`. The
  original error is available as `__cause__`.
- `assert` is for internal invariants only; anything reachable through the
  public API raises a `CordageError` subclass.

## On-disk contracts

- `cordage.json` (manifest): machine-written, via atomic temp-file + rename
  (no fsync, deliberately). Carries `manifest_version`; a missing or
  unsupported version is a hard error on load.
- `annotations.json`: user-editable. Loading is tolerant (missing or
  malformed → empty annotations, with a warning). Saving sanitizes
  non-JSON-serializable values — offending leaves are dropped with a
  warning naming the key.
- `result` in the manifest is sanitized the same way on write.

## Compatibility

Pre-0.1 there is no backwards compatibility: no shims, aliases, or migration
readers. Breaking changes are made outright and documented in the release
notes. In particular, `manifest_version` mismatch is a hard error, and there
is no reader for manifests written before versioning existed.

## Versioning

`src/cordage/__about__.py` is the single source of truth for the version
(hatch reads it at build time); `cordage.__version__` re-exports it.
