class CordageError(Exception):
    pass


class MissingValueError(CordageError):
    pass


class InvalidValueError(CordageError):
    pass


class DecodingError(CordageError):
    pass


class SeriesSpecError(CordageError):
    pass


class ManifestLoadError(CordageError):
    """An experiment manifest could not be loaded.

    Raised by ``cordage.load`` when the manifest at the given path is
    missing, unreadable, malformed, or inconsistent (e.g. an invalid
    series). The original error is available as ``__cause__``.
    """

