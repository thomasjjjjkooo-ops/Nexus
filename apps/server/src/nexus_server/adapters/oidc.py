import base64
import hashlib
import hmac
import json
import re
import ssl
from time import time
from urllib.parse import quote_plus, urlencode, urlsplit

from httpx2 import Client, Limits
from joserfc import jwt
from joserfc.jwk import KeySet

from nexus_server.config import OidcSettings, https_url

LIFETIME = 300


def proof(verifier: str) -> str:
    return (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .decode()
        .rstrip("=")
    )


def trusted_origin(url: str) -> tuple[str | None, int]:
    target = urlsplit(https_url(url))
    return target.hostname, target.port or 443


class OidcProvider:
    def __init__(self, settings: OidcSettings):
        self.settings = settings
        context = ssl.create_default_context(cafile=settings.ca_file)
        self.client = Client(
            verify=context,
            trust_env=False,
            follow_redirects=False,
            timeout=5,
            limits=Limits(max_connections=8, max_keepalive_connections=4),
        )

    def json_object(self, method: str, url: str, **kwargs) -> dict:
        body = bytearray()
        with self.client.stream(method, url, **kwargs) as response:
            response.raise_for_status()
            for chunk in response.iter_bytes(chunk_size=16384):
                if len(body) + len(chunk) > 262144:
                    raise ValueError("OIDC response is too large.")
                body.extend(chunk)
        result = json.loads(body)
        if not isinstance(result, dict):
            raise ValueError("An OIDC response must be an object.")
        return result

    def discovery(self) -> dict:
        issuer = self.settings.issuer
        metadata = self.json_object(
            "GET", issuer.rstrip("/") + "/.well-known/openid-configuration"
        )
        if metadata.get("issuer") != issuer:
            raise ValueError("Unexpected OIDC issuer.")
        origin = trusted_origin(issuer)
        for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            value = metadata.get(key)
            if not isinstance(value, str) or trusted_origin(value) != origin:
                raise ValueError(
                    "OIDC discovery endpoints must use the configured HTTPS origin."
                )
        methods = metadata.get(
            "token_endpoint_auth_methods_supported", ["client_secret_basic"]
        )
        if not isinstance(methods, list) or "client_secret_basic" not in methods:
            raise ValueError("The provider does not support client_secret_basic.")
        return metadata

    def authorization_url(self, *, state: str, nonce: str, verifier: str) -> str:
        endpoint = self.discovery()["authorization_endpoint"]
        return (
            endpoint
            + "?"
            + urlencode(
                {
                    "client_id": self.settings.client_id,
                    "redirect_uri": self.settings.redirect_uri,
                    "response_type": "code",
                    "response_mode": "query",
                    "scope": "openid",
                    "state": state,
                    "nonce": nonce,
                    "code_challenge": proof(verifier),
                    "code_challenge_method": "S256",
                }
            )
        )

    def exchange(self, code: str, *, nonce: str, verifier: str) -> str:
        metadata = self.discovery()
        settings = self.settings
        tokens = self.json_object(
            "POST",
            metadata["token_endpoint"],
            auth=(quote_plus(settings.client_id), quote_plus(settings.client_secret)),
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": settings.redirect_uri,
                "code_verifier": verifier,
            },
        )
        token = tokens.get("id_token")
        if not isinstance(token, str) or len(token) > 16384 or token.count(".") != 2:
            raise ValueError("Missing or invalid OIDC ID token.")
        entries = self.json_object("GET", metadata["jwks_uri"]).get("keys")
        if (
            not isinstance(entries, list)
            or not entries
            or not all(isinstance(entry, dict) for entry in entries)
        ):
            raise ValueError(
                "The identity provider returned an invalid signing key set."
            )
        keys = KeySet.import_key_set({"keys": entries})
        claims = jwt.decode(token, keys, algorithms=["RS256"]).claims
        return verify_claims(settings, claims, nonce)


def verify_claims(settings: OidcSettings, claims: dict, nonce: str) -> str:
    now = int(time())
    issued = claims.get("iat")
    expires = claims.get("exp")
    not_before = claims.get("nbf", now)
    audience = claims.get("aud")
    if isinstance(audience, str):
        audience = [audience]
    subject = claims.get("sub")
    received_nonce = claims.get("nonce")
    if (
        claims.get("iss") != settings.issuer
        or audience != [settings.client_id]
        or claims.get("azp", settings.client_id) != settings.client_id
        or type(issued) is not int
        or not now - LIFETIME <= issued <= now + 30
        or type(expires) is not int
        or expires <= now
        or expires <= issued
        or type(not_before) is not int
        or not_before > now + 30
        or not isinstance(received_nonce, str)
        or not re.fullmatch(r"[A-Za-z0-9_-]{43}", received_nonce)
        or not hmac.compare_digest(received_nonce, nonce)
        or not isinstance(subject, str)
        or not re.fullmatch(r"[!-~]{1,255}", subject)
    ):
        raise ValueError("OIDC ID token claims were rejected.")
    return subject
