class LegivertedError(Exception):
    """Base exception for expected Legiverted failures."""


class InputError(LegivertedError):
    """The supplied input is invalid or unsupported."""


class DependencyUnavailableError(LegivertedError):
    """An optional dependency required by the selected configuration is unavailable."""


class ProcessingError(LegivertedError):
    """The PDF could not be processed successfully."""


class QAError(LegivertedError):
    """The generated output failed a mandatory QA invariant."""
