"""CI-specific API errors kept independent from EP error types."""

from app.change_intelligence.providers.errors import ProviderError
from app.change_intelligence.schemas.context import SourceSystem


class ChangeIntelligenceProviderUnavailable(Exception):
    def __init__(self, provider: SourceSystem, message: str) -> None:
        super().__init__(message)
        self.provider = provider
        self.message = message


class ChangeIntelligenceNotFoundError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ChangeIntelligenceValidationError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ChangeIntelligenceConflictError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def as_provider_unavailable(error: ProviderError) -> ChangeIntelligenceProviderUnavailable:
    return ChangeIntelligenceProviderUnavailable(error.provider, error.message)
