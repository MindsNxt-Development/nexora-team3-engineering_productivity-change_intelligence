"""Tests for Fernet-backed local credential storage."""

from __future__ import annotations

from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from app.core.config import Settings
from app.core.exceptions import CredentialEncryptionError, CredentialStoreError
from app.services.credential_store import CredentialStore, StoredGitHubConnection


def test_encrypt_decrypt_round_trip(store: CredentialStore) -> None:
    original = StoredGitHubConnection(
        organisation="acme",
        personal_access_token="github_pat_test_secret_value",
        account_login="octocat",
        organisation_name="Acme Inc",
        membership_verified=True,
    )
    store.save(original)
    loaded = store.load()
    assert loaded is not None
    assert loaded.organisation == "acme"
    assert loaded.personal_access_token == "github_pat_test_secret_value"
    assert loaded.account_login == "octocat"
    assert loaded.membership_verified is True
    assert loaded.last_validated_at is not None
    # File must not contain plaintext PAT.
    raw = store.path.read_bytes()
    assert b"github_pat_test_secret_value" not in raw


def test_missing_encryption_key(credentials_file: Path) -> None:
    settings = Settings(
        credentials_encryption_key="",
        credentials_file_path=str(credentials_file),
    )
    with pytest.raises(CredentialEncryptionError):
        CredentialStore(settings)


def test_invalid_encryption_key(credentials_file: Path) -> None:
    settings = Settings(
        credentials_encryption_key="not-a-fernet-key",
        credentials_file_path=str(credentials_file),
    )
    with pytest.raises(CredentialEncryptionError):
        CredentialStore(settings)


def test_corrupted_credential_file(store: CredentialStore, settings: Settings) -> None:
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_bytes(b"not-valid-fernet-payload")
    with pytest.raises(CredentialStoreError):
        store.load()


def test_wrong_key_cannot_decrypt(credentials_file: Path) -> None:
    key_a = Fernet.generate_key().decode()
    key_b = Fernet.generate_key().decode()
    store_a = CredentialStore(
        Settings(
            credentials_encryption_key=key_a,
            credentials_file_path=str(credentials_file),
        )
    )
    store_a.save(
        StoredGitHubConnection(
            organisation="acme",
            personal_access_token="github_pat_secret",
        )
    )
    store_b = CredentialStore(
        Settings(
            credentials_encryption_key=key_b,
            credentials_file_path=str(credentials_file),
        )
    )
    with pytest.raises(CredentialStoreError):
        store_b.load()


def test_delete_removes_file(store: CredentialStore) -> None:
    store.save(
        StoredGitHubConnection(
            organisation="acme",
            personal_access_token="github_pat_secret",
        )
    )
    assert store.path.exists()
    store.delete()
    assert not store.path.exists()
    assert store.load() is None
