"""Tests for Fernet-backed local credential storage."""

from __future__ import annotations

import json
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


def test_v1_to_v2_migration_preserves_backup(
    store: CredentialStore, settings: Settings
) -> None:
    """Legacy single-object ciphertext migrates to connections[] with a v1 backup."""
    from cryptography.fernet import Fernet

    fernet = Fernet(settings.credentials_encryption_key.encode())
    v1_payload = {
        "organisation": "acme",
        "personal_access_token": "github_pat_legacy_secret",
        "account_login": "octocat",
        "organisation_name": "Acme Inc",
        "last_validated_at": "2026-01-01T00:00:00+00:00",
        "membership_verified": True,
    }
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_bytes(fernet.encrypt(json.dumps(v1_payload).encode("utf-8")))
    original_bytes = store.path.read_bytes()

    connections = store.load_all()
    assert len(connections) == 1
    assert connections[0].organisation == "acme"
    assert connections[0].personal_access_token == "github_pat_legacy_secret"
    assert connections[0].connection_id
    assert store.v1_backup_path.exists()
    assert store.v1_backup_path.read_bytes() == original_bytes

    # Reloading reads the migrated v2 envelope.
    reloaded = store.load_all()
    assert len(reloaded) == 1
    assert reloaded[0].connection_id == connections[0].connection_id
    assert b"github_pat_legacy_secret" not in store.path.read_bytes()


def test_add_connection_does_not_replace_existing(store: CredentialStore) -> None:
    first = store.add_connection(
        StoredGitHubConnection(
            organisation="acme",
            personal_access_token="github_pat_one",
        )
    )
    second = store.add_connection(
        StoredGitHubConnection(
            organisation="beta",
            personal_access_token="github_pat_two",
        )
    )
    assert first.connection_id != second.connection_id
    loaded = store.load_all()
    assert len(loaded) == 2
    tokens = {item.personal_access_token for item in loaded}
    assert tokens == {"github_pat_one", "github_pat_two"}


def test_delete_connection_keeps_others(store: CredentialStore) -> None:
    first = store.add_connection(
        StoredGitHubConnection(
            organisation="acme",
            personal_access_token="github_pat_one",
        )
    )
    second = store.add_connection(
        StoredGitHubConnection(
            organisation="beta",
            personal_access_token="github_pat_two",
        )
    )
    assert store.delete_connection(first.connection_id) is True
    remaining = store.load_all()
    assert len(remaining) == 1
    assert remaining[0].connection_id == second.connection_id


def test_save_assigns_stable_connection_id(store: CredentialStore) -> None:
    saved = store.save(
        StoredGitHubConnection(
            organisation="acme",
            personal_access_token="github_pat_secret",
        )
    )
    assert saved.connection_id
    loaded = store.load()
    assert loaded is not None
    assert loaded.connection_id == saved.connection_id
