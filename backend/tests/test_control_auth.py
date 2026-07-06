"""Control-plane auth gate.

Tests the shared-secret check that guards the hardware/power/voice routes.
The logic lives on Settings (no FastAPI dependency) so it's unit-testable
without standing up the app."""
from app.config import Settings


def _settings(secret: str) -> Settings:
    return Settings(control_api_secret=secret)  # type: ignore[call-arg]


def test_open_mode_allows_any_caller():
    s = _settings("")
    assert s.control_auth_enabled is False
    assert s.control_key_ok(None) is True
    assert s.control_key_ok("anything") is True


def test_secured_mode_requires_matching_key():
    s = _settings("s3cret-key")
    assert s.control_auth_enabled is True
    assert s.control_key_ok("s3cret-key") is True


def test_secured_mode_rejects_missing_or_wrong_key():
    s = _settings("s3cret-key")
    assert s.control_key_ok(None) is False
    assert s.control_key_ok("") is False
    assert s.control_key_ok("wrong") is False
