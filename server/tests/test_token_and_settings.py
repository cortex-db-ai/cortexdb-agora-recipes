import base64
import json

import pytest

from call_token import BadToken, mint, verify
from redact import redact
from settings import Settings

SECRET = "unit-test-0123456789abcdef0123456789"


def test_round_trip():
    claims = verify(SECRET, mint(SECRET, "call_1", "org:test/caller:a"))
    assert (claims.call_id, claims.scope) == ("call_1", "org:test/caller:a")


def test_changed_scope_is_refused():
    body, signature = mint(SECRET, "call_1", "org:test/caller:a").split(".")
    claims = json.loads(base64.urlsafe_b64decode(body + "=="))
    claims["scope"] = "org:test/caller:b"
    forged = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    with pytest.raises(BadToken):
        verify(SECRET, f"{forged}.{signature}")


@pytest.mark.parametrize("token", ["", "x", "a.b", "a.b.c", "é.é"])
def test_junk_is_refused(token):
    with pytest.raises(BadToken):
        verify(SECRET, token)


def test_expired_and_wrong_secret():
    with pytest.raises(BadToken):
        verify(SECRET, mint(SECRET, "c", None, ttl_s=-1))
    with pytest.raises(BadToken):
        verify("z" * 40, mint(SECRET, "c", None))


@pytest.mark.parametrize("value", ["", "short", "replace-me-replace-me-replace-me-replace"])
def test_weak_secret_stops_the_start(cortex, monkeypatch, value):
    monkeypatch.setenv("CALL_TOKEN_SECRET", value)
    with pytest.raises(ValueError):
        Settings.from_env()


def test_caller_scope(cortex, monkeypatch):
    settings = Settings.from_env()
    scope = settings.caller_scope("  Priya  Shah ")
    assert scope == settings.caller_scope("priya shah")
    assert scope != settings.caller_scope("priya")
    assert "priya" not in scope
    assert settings.caller_scope(" ") is None
    monkeypatch.setenv("RECIPE_MODE", "knowledge")
    assert Settings.from_env().caller_scope("priya") is None


def test_redaction():
    assert redact("my card is 4111 1111 1111 1111 ok") == "my card is [card number] ok"
    assert redact("ssn 123-45-6789") == "ssn [ssn]"
    assert redact("order 4111111111111112") == "order 4111111111111112"  # Not a card number.
    assert redact("call me at 415 555 0100") == "call me at 415 555 0100"
