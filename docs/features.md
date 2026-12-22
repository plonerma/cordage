# Features


Cordage can be used to manage experimental configurations and can aid in managing experimental outputs.


## Experimental Configuration

Cordage helps in providing a configuration to a main function. This set of features is the default and (at the moment) cannot be disabled.

### CLI and Config Reader

When calling `cordage.run` with a function, a command line interface is built.
This enables you to set the configurations specified in a config `dataclass` to be set via the command line or pass a configuration file, which is automatically read into a respective config object.

### Series of Experiments / Multiruns

By specifying the `__series__` key in a passed config file, the experiment can be repeated multiple times with varying configuration.
`__series__` can either contain a list of changes to apply to the base configuration or a (nested dictionary) with multiple lists (in this case each combination of values is executed once).

An empty dict (`"__series__": {}`) varies no fields and executes one trial with the base configuration. An empty list (`[]`), or a dict with an empty value list (for example `{"a": []}`), executes zero trials. A zero-trial series is valid: the run succeeds with a series record and no trial executions.


### Examples

The following will execute 3 repetitions:

``` json
{
    "__series__": [
        {"a": 1},
        {"a": 2},
        {"a": 3}
    ]
}
```

This second example will execute the experiment 4 times:

``` json
{
    "__series__": {
        "a": [1, 2],
        "b": [1, 2]
    }
}

```



## Output directory (optional)

Cordage creates an output directory for each experiment based on `output_dir_format`
(default `"{start_time:%Y-%m}/{start_time:%Y-%m-%d_%H-%M-%S}{collision_suffix}"`,
e.g. `results/2026-11/2026-11-30_15-52-54`) and stores the run's
manifest (`cordage.json`), its logs, and any annotations there.

`output_dir_format` is a Python format string, evaluated when the experiment
starts. Exactly three placeholders are supported (validated when the settings
are created):

- `{start_time:FMT}` — start time; `FMT` is a `strftime` format, e.g.
  `{start_time:%Y-%m-%d}`
- `{function}` — name of the wrapped function
- `{collision_suffix}` — `_2`, `_3`, … if the directory already exists (empty otherwise)

Any other placeholder raises `InvalidValueError` when the settings are created or when the output directory is generated; other manifest fields are not available to the format string.

For a series, each trial gets a subdirectory named after its 1-based index
(`1`, `2`, …). Set `zero_pad_trial_output_dir = true` to pad the indices to
the width of the largest one (`01`…`09`, `10`, …) so lexicographic order
matches numeric order.

A comment passed with `--cordage-comment` or `__cordage-comment__` belongs to
the series. Trials start with empty annotations and record only the tags and
comment added during that trial; a single-trial run shares its annotations
with the series.

If logging is enabled (see below), the log files are automatically saved here.


## Log Setup (optional)

Cordage logs to the console and, by default, to `<output_dir>/cordage.log`.
This is controlled through the settings (`logging_use`, `logging_to_stream`,
`logging_to_file`, `logging_filename`). Logs emitted by your own loggers are
captured into the experiment log when `capture_user_logs` is enabled (the default).


