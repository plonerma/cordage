"""Measure the read API against a tree of synthetic RDF manifests.

The manifests are copies of one real Cordage manifest with fresh run
UUIDs, so the graph shape is realistic without paying for thousands of
actual runs. Results are printed as JSON; no files are written outside
the requested output directory.
"""

import argparse
import json
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import cordage
from cordage.settings import Settings

QUERIES = {
    "count_runs": "SELECT (COUNT(?run) AS ?n) WHERE { ?run a cordage:Run }",
    "config_fields": (
        "PREFIX sc: <http://schema.org/> "
        'SELECT ?field WHERE { ?field a cordage:ConfigField ; sc:name "a" }'
    ),
    "status_complete": "SELECT ?run WHERE { ?run cordage:status cordage:statusComplete }",
}


@dataclass
class SimpleConfig:
    a: int = 42
    b: str = "scale"


def _template() -> tuple[str, str]:
    def func(config: SimpleConfig) -> dict[str, float]:  # noqa: ARG001
        return {"loss": 0.1}

    with tempfile.TemporaryDirectory() as temporary:
        experiment = cordage.run(
            func,
            args=[],
            settings=Settings(out="rdf", base_output_dir=Path(temporary), logging_use=False),
        )
        run_id = experiment.manifest.run_id
        if run_id is None:
            msg = "The template run has no identifier."
            raise RuntimeError(msg)
        text = (experiment.output_dir / "manifest.json").read_text(encoding="utf-8")
    return text, run_id


def generate(root: Path, count: int) -> None:
    """Write `count` manifest directories below `root`."""
    template, run_id = _template()
    root.mkdir(parents=True, exist_ok=True)
    for index in range(count):
        directory = root / f"run-{index:05d}"
        directory.mkdir()
        (directory / "manifest.json").write_text(
            template.replace(run_id, f"urn:uuid:{uuid4()}"), encoding="utf-8"
        )


def measure(root: Path) -> dict[str, object]:
    """Measure loading, dataset build and the canned queries."""
    started = time.perf_counter()
    collection = cordage.scan(root)
    scan_seconds = time.perf_counter() - started

    started = time.perf_counter()
    _ = collection.dataset
    dataset_seconds = time.perf_counter() - started

    queries: dict[str, dict[str, object]] = {}
    for name, sparql in QUERIES.items():
        started = time.perf_counter()
        rows = list(collection.query(sparql))
        queries[name] = {
            "seconds": round(time.perf_counter() - started, 4),
            "rows": len(rows),
        }
        if name == "count_runs" and rows:
            queries[name]["count"] = int(rows[0][0])

    return {
        "manifests": len(collection),
        "scan_seconds": round(scan_seconds, 4),
        "dataset_seconds": round(dataset_seconds, 4),
        "queries": queries,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=2000)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.count < 1:
        parser.error("--count must be positive")

    generate(args.output, args.count)
    print(json.dumps(measure(args.output), indent=2, sort_keys=True))  # noqa: T201
    return 0


if __name__ == "__main__":
    sys.exit(main())
