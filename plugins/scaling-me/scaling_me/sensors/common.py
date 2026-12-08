class ReplayError(ValueError):
    """Malformed or unsupported recording."""


class Blocked(ReplayError):
    """A required input is unavailable."""
