# Backlog

Ideas that are not bugs and are not scheduled. They are recorded so they are
not lost, but no work is planned yet.

## Streaming manifest writes

`save_manifest()` builds a sanitized copy of `result` before passing the data to
`json.dump`. Peak memory is therefore about twice the size of the result, and
the result is traversed twice (once to sanitize, once to encode). For very large
results both costs can be avoided without changing `cordage.json`:

- Wrap the persisted fields in `dict`/`list` subclasses whose `items()` and
  `__iter__` apply the existing conversion and drop rules lazily, then pass the
  root wrapper to `json.dump(indent=4)`. The standard library still does all the
  formatting. This needs a byte-comparison test against `json.dumps(indent=4)`
  because it relies on the pure-Python JSON encoder path used when `indent` is
  set.
- A larger alternative is an explicit token generator plus writer that walks the
  result once and writes straight into the `atomic_write` temp file. It saves
  the extra traversal but adds a custom JSON formatter and much more code.

Third-party encoders such as `orjson` or `msgspec` do not help directly: their
hooks must replace a value with a serializable one, so they cannot drop a bad
leaf the way the sanitizer does.

This is a scalability optimization only. The correctness issues it was once
associated with -- a result that cannot be deep-copied, and non-serializable
values being written as `null` -- are already fixed.

## Singular member loading

A singular `Manifest.member(index)` to load one trial directly without loading
all members of a series. Deferred until the read API needs it;
`Manifest.members()` remains the way to access trial records.

## Secrets never leave the process

Goal: no secret value is ever written to a file or manifest. Mark the secret
field as an `InitVar` using `field(metadata={"cordage": "secret"})` -- metadata
rather than an annotation, because typing resolution erases `InitVar` subclass
markers. A shared scrubber then removes marked values from every serialization
path before writing: no placeholder in any config file, and the manifest keeps
only `{name, origin, type}` for each secret, never the value. The same applies
to the RDF writer, where secret Hyperparameters keep name, origin and type but
no `sc:value`.
