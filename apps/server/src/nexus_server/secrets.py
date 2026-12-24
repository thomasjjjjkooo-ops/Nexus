from base64 import urlsafe_b64decode, urlsafe_b64encode
from hmac import digest
from typing import Literal

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from nexus_server.problem import ApiProblem


class Vault:
    def __init__(
        self,
        key: str | None,
        previous: str | None = None,
        *,
        scope: Literal["ai", "password"] = "ai",
    ) -> None:
        if previous and not key:
            raise ValueError("The previous encryption key requires a current key.")
        self.scope = scope
        self.cipher = (
            MultiFernet([self.fernet(value) for value in (key, previous) if value])
            if key
            else None
        )

    def fernet(self, key: str) -> Fernet:
        raw = urlsafe_b64decode(key)
        if len(raw) != 32:
            raise ValueError("The encryption key must contain 32 bytes.")
        if self.scope == "password":
            raw = digest(raw, b"Nexus application passwords v1", "sha256")
        return Fernet(urlsafe_b64encode(raw))

    @property
    def enabled(self) -> bool:
        return self.cipher is not None

    def require(self) -> MultiFernet:
        if self.cipher is None:
            raise ApiProblem(
                503,
                f"{self.scope}_vault_disabled",
                "Configure a persistent Nexus encryption key.",
            )
        return self.cipher

    def invalid(self) -> ApiProblem:
        return ApiProblem(
            503,
            f"{self.scope}_vault_invalid",
            "A stored credential could not be decrypted.",
        )

    def seal(self, value: str | None) -> str | None:
        return self.require().encrypt(value.encode()).decode() if value else None

    def rotate(self, value: str | None) -> str:
        if not value:
            raise self.invalid()
        try:
            return self.require().rotate(value.encode()).decode()
        except InvalidToken:
            raise self.invalid() from None

    def open(self, value: str | None) -> str | None:
        if not value:
            return None
        try:
            return self.require().decrypt(value.encode()).decode()
        except InvalidToken:
            raise self.invalid() from None
