"""CI-only storage abstractions. No Engineering Productivity tables are used."""

from app.change_intelligence.storage.mapping_review_store import (
    InMemoryMappingReviewStore,
    MappingReviewStoreProtocol,
    create_in_memory_mapping_review_store,
)

__all__ = [
    "InMemoryMappingReviewStore",
    "MappingReviewStoreProtocol",
    "create_in_memory_mapping_review_store",
]
