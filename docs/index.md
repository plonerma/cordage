# Getting Started


## Installation

In your desired environment run:

``` shell
pip install cordage
```


## Usage Example

The following code illustrates how to set up a cordage CLI.

``` python title="example.py"
from dataclasses import dataclass
import cordage


@dataclass
class Config:
    lr: float = 5e-5
    name: str = "MNIST"


def train(config: Config):
    """Help text which will be shown."""
    print(config)


if __name__ == "__main__":
    cordage.run(train)
```

Using `--help` option now shows the available configuration options.

``` shell-session
$ python example.py --help

usage: example.py [-h] [config_file ...] <configuration options to overwrite>

Help text which will be shown.

positional arguments:
  config_file           Top-level config files to load (optional); later files
                        override earlier ones.

options:
  -h, --help            show this help message and exit
  --trial-index [N|N-M,...]
                        Execute only the specified trials (e.g. '1, 3-5, -2,
                        8-').
  --cordage-comment COMMENT
                        Add a comment to the annotation of this series.
  --output_dir PATH     Path to use as the output directory.

configuration:
  --lr LR
  --name NAME

```


## Rerunning an experiment

`cordage.load(path)` reads a run's record into a `Manifest`. Alongside the
configuration, `cordage.json` stores the defaults the run actually used and the
origin of each field (config file, CLI, series, generated, or default) as maps
keyed by dotted field paths; neither map is merged into `configuration`.

`manifest.config()` returns the values used by the run, and
`manifest.typed_config(Config)` rebuilds the typed config object. Use
`manifest.derive_config()` to obtain a config dict for a rerun: it includes the
recorded defaults, so a changed class default does not change the rerun.
`include_defaults=False` returns only the values supplied by the user. Defaults
that cannot be replayed faithfully (for example, an opaque `default_factory`)
are marked `default-unknown` and produce a warning when defaults are included.
`manifest.resolved_complete` is false in that case, and
`manifest.skipped_fields()` lists the affected field paths. The output directory
is not part of the derived config — a rerun gets its own.
