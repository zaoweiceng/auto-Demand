import secrets

import keyring
from keyring.errors import KeyringError

SERVICE_NAME = "autodemand"
_session_secrets: dict[str, str] = {}


def keyring_available() -> bool:
    try:
        backend = keyring.get_keyring()
        return backend.priority > 0
    except (KeyringError, RuntimeError):
        return False


def store_api_key(provider_id: str, api_key: str) -> str:
    reference = f"provider:{provider_id}:{secrets.token_hex(4)}"
    try:
        keyring.set_password(SERVICE_NAME, reference, api_key)
    except (KeyringError, RuntimeError):
        _session_secrets[reference] = api_key
    return reference


def get_api_key(reference: str | None) -> str | None:
    if not reference:
        return None
    if reference in _session_secrets:
        return _session_secrets[reference]
    try:
        return keyring.get_password(SERVICE_NAME, reference)
    except (KeyringError, RuntimeError):
        return None


def delete_api_key(reference: str | None) -> None:
    if not reference:
        return
    _session_secrets.pop(reference, None)
    try:
        keyring.delete_password(SERVICE_NAME, reference)
    except (KeyringError, RuntimeError):
        pass
