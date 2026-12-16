"""Unit tests for the Cognito client-credentials token request (no network)."""

from __future__ import annotations

import base64
import json
from typing import Any

import httpx
import pytest
from cognito_token import (
    AccessToken,
    read_client_secret,
    request_token,
    token_endpoint,
    unverified_claims,
)

DOMAIN = "https://example-tokens.auth.us-east-1.amazoncognito.com"
SCOPE = "northstar-kb/retrieve"


def client_returning(status: int, body: dict[str, Any], seen: list[httpx.Request]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json=body)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_token_endpoint() -> None:
    assert token_endpoint(DOMAIN + "/") == DOMAIN + "/oauth2/token"


def test_requests_client_credentials_with_basic_auth() -> None:
    seen: list[httpx.Request] = []
    body = {"access_token": "jwt-value", "token_type": "Bearer", "expires_in": 300, "scope": SCOPE}
    with client_returning(200, body, seen) as http:
        token = request_token(http, DOMAIN, "client-id", "client-secret", SCOPE)

    assert token.value == "jwt-value"
    assert (token.expires_in, token.scope) == (300, SCOPE)
    request = seen[0]
    assert str(request.url) == DOMAIN + "/oauth2/token"
    assert request.headers["Authorization"].startswith("Basic ")
    form = dict(pair.split("=", 1) for pair in request.content.decode().split("&"))
    assert form == {"grant_type": "client_credentials", "scope": "northstar-kb%2Fretrieve"}


def test_failure_reports_status_but_not_the_body() -> None:
    seen: list[httpx.Request] = []
    with (
        client_returning(400, {"error": "invalid_client", "detail": "client-secret"}, seen) as http,
        pytest.raises(RuntimeError) as raised,
    ):
        request_token(http, DOMAIN, "client-id", "client-secret", SCOPE)
    assert "HTTP 400" in str(raised.value)
    assert "client-secret" not in str(raised.value)


def fake_jwt(claims: dict[str, Any]) -> str:
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"eyJhbGciOiJSUzI1NiJ9.{payload}.signature"


def test_reads_scope_from_the_token_when_the_response_omits_it() -> None:
    seen: list[httpx.Request] = []
    body = {"access_token": fake_jwt({"scope": SCOPE}), "token_type": "Bearer", "expires_in": 300}
    with client_returning(200, body, seen) as http:
        token = request_token(http, DOMAIN, "client-id", "client-secret", SCOPE)
    assert token.scope == SCOPE


def test_unverified_claims_tolerates_garbage() -> None:
    assert unverified_claims("not-a-jwt") == {}
    assert unverified_claims("a.!!!.c") == {}
    assert unverified_claims(fake_jwt({"client_id": "c"})) == {"client_id": "c"}


def test_rejects_non_bearer_tokens() -> None:
    seen: list[httpx.Request] = []
    body = {"access_token": "x", "token_type": "mac", "expires_in": 300}
    with client_returning(200, body, seen) as http, pytest.raises(RuntimeError):
        request_token(http, DOMAIN, "client-id", "client-secret", SCOPE)


def test_token_value_is_hidden_from_repr() -> None:
    token = AccessToken(value="jwt-value", expires_in=300, scope=SCOPE, issued_at=0.0)
    assert "jwt-value" not in repr(token)
    assert token.expires_at == 300.0


class FakeCognito:
    def __init__(self, client: dict[str, Any]) -> None:
        self.client = client
        self.calls: list[dict[str, str]] = []

    def describe_user_pool_client(self, **kwargs: str) -> dict[str, Any]:
        self.calls.append(kwargs)
        return {"UserPoolClient": self.client}


def test_reads_client_secret_from_cognito() -> None:
    cognito = FakeCognito({"ClientSecret": "s3cr3t"})
    assert read_client_secret(cognito, "pool", "client") == "s3cr3t"
    assert cognito.calls == [{"UserPoolId": "pool", "ClientId": "client"}]


def test_missing_client_secret_fails() -> None:
    with pytest.raises(RuntimeError):
        read_client_secret(FakeCognito({}), "pool", "client")
