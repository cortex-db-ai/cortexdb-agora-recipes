"""A signed token for one call.

Agora forwards the custom LLM `api_key` as `Authorization: Bearer`. This recipe makes that key a
token holding the call id and the caller's scope, so the LLM endpoint learns who is speaking from
something only this server could have signed, never from the request body.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from typing import Optional

TTL_S = 3900  # A little longer than the one hour an agent session may last.


class BadToken(Exception):
    pass


@dataclass(frozen=True)
class CallClaims:
    call_id: str
    scope: Optional[str]


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _sign(secret: str, body: str) -> str:
    return _b64(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest())


def mint(secret: str, call_id: str, scope: Optional[str], *, ttl_s: int = TTL_S) -> str:
    claims = {"call": call_id, "scope": scope, "exp": int(time.time()) + ttl_s}
    body = _b64(json.dumps(claims, separators=(",", ":")).encode())
    return f"{body}.{_sign(secret, body)}"


def verify(secret: str, token: str) -> CallClaims:
    body, dot, signature = token.partition(".")
    if not dot or not hmac.compare_digest(signature.encode(), _sign(secret, body).encode()):
        raise BadToken("bad signature")
    try:
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        call_id, scope, expires = claims["call"], claims["scope"], int(claims["exp"])
    except (ValueError, KeyError, TypeError):
        raise BadToken("malformed") from None
    if expires < time.time():
        raise BadToken("expired")
    return CallClaims(call_id=call_id, scope=scope)
