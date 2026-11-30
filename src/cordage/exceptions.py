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
