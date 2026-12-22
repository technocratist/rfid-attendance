"""Application exceptions; no sensitive values in their public messages."""


class ConfigurationError(ValueError):
    """Invalid application or device configuration."""


class SchemaVersionError(RuntimeError):
    """Unsupported DB version."""


class PostCommitStateError(RuntimeError):
    """DB commit succeeded, but in-memory state update failed."""
    def __init__(self, result):
        super().__init__("Post-commit state update failed")
        self.result = result
