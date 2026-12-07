"""Provider failures are explicit and carry their source system."""

from app.change_intelligence.schemas.context import SourceSystem


class ProviderError(Exception):
    def __init__(self, provider: SourceSystem, message: str) -> None:
        super().__init__(message)
        self.provider = provider
        self.message = message


class ProviderUnavailableError(ProviderError):
    """Raised when a source cannot provide data for this request."""
