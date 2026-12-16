"""Short-lived Gateway access token from Cognito (client credentials grant)."""

from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

OAUTH2_ENDPOINT_PATH = "/oauth2/token"
REQUEST_TIMEOUT_SECONDS = 15


@dataclass(frozen=True)
class AccessToken:
    value: str = field(repr=False)  # keep the token out of tracebacks and logs
    expires_in: int
    scope: str
    issued_at: float

    @property
    def expires_at(self) -> float:
        return self.issued_at + self.expires_in


def unverified_claims(jwt: str) -> dict[str, Any]:
    """Decode a JWT payload without verifying it, for display only (the Gateway verifies).

    Cognito omits `scope` from the client-credentials token response, so read it here.
    """
    try:
        payload = jwt.split(".")[1]
        decoded = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
        claims = json.loads(decoded)
    except (IndexError, ValueError):
        return {}
    return claims if isinstance(claims, dict) else {}


def token_endpoint(domain_url: str) -> str:
    return domain_url.rstrip("/") + OAUTH2_ENDPOINT_PATH


def read_client_secret(cognito_idp: Any, user_pool_id: str, client_id: str) -> str:
    """Read the app client secret from Cognito. Needs cognito-idp:DescribeUserPoolClient."""
    response = cognito_idp.describe_user_pool_client(UserPoolId=user_pool_id, ClientId=client_id)
    secret = response["UserPoolClient"].get("ClientSecret")
    if not secret:
        raise RuntimeError("The Cognito app client has no secret; check the stack.")
    return str(secret)


def request_token(
    http: httpx.Client, domain_url: str, client_id: str, client_secret: str, scope: str
) -> AccessToken:
    """Client credentials grant. Raises with the HTTP status, never the response body."""
    response = http.post(
        token_endpoint(domain_url),
        data={"grant_type": "client_credentials", "scope": scope},
        auth=(client_id, client_secret),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    if response.status_code != 200:
        raise RuntimeError(f"Cognito token request failed with HTTP {response.status_code}")
    body = response.json()
    if body.get("token_type", "").lower() != "bearer" or not body.get("access_token"):
        raise RuntimeError("Cognito returned an unexpected token response")
    value = str(body["access_token"])
    scope = body.get("scope") or unverified_claims(value).get("scope", "")
    return AccessToken(
        value=value,
        expires_in=int(body.get("expires_in", 0)),
        scope=str(scope),
        issued_at=time.time(),
    )


def fetch_access_token(session: Any, outputs: dict[str, str], client_id: str) -> AccessToken:
    """Token for one provider's app client; each provider has its own client and secret."""
    cognito_idp = session.client("cognito-idp")
    secret = read_client_secret(cognito_idp, outputs["UserPoolId"], client_id)
    with httpx.Client() as http:
        return request_token(
            http, outputs["CognitoDomainUrl"], client_id, secret, outputs["OAuthScope"]
        )
