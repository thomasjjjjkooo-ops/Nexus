from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from httpx2 import AsyncClient, Client, HTTPError

from nexus_server.problem import ApiProblem


class Vault:
    def __init__(self, key: str | None, previous: str | None = None) -> None:
        if previous and not key:
            raise ValueError("The previous AI key requires a current AI key.")
        self.cipher = (
            MultiFernet([Fernet(value.encode()) for value in (key, previous) if value])
            if key
            else None
        )

    def require(self) -> MultiFernet:
        if self.cipher is None:
            raise ApiProblem(
                503, "ai_vault_disabled", "Configure a persistent Nexus encryption key."
            )
        return self.cipher

    def seal(self, value: str | None) -> str | None:
        return self.require().encrypt(value.encode()).decode() if value else None

    def rotate(self, value: str) -> str:
        try:
            return self.require().rotate(value.encode()).decode()
        except InvalidToken:
            raise ApiProblem(
                503,
                "ai_vault_invalid",
                "A stored provider credential could not be decrypted.",
            ) from None

    def open(self, value: str | None) -> str | None:
        if not value:
            return None
        try:
            return self.require().decrypt(value.encode()).decode()
        except InvalidToken as error:
            raise ApiProblem(
                503,
                "ai_vault_invalid",
                "The stored provider credential could not be decrypted.",
            ) from error


class LiteLLM:
    def __init__(
        self, url: str | None, key: str | None, http: Client, stream: AsyncClient
    ):
        self.url = url
        self.key = key
        self.http = http
        self.stream = stream

    @property
    def enabled(self) -> bool:
        return bool(self.url and self.key)

    def connection(self, path: str) -> tuple[str, dict[str, str]]:
        if not self.enabled:
            raise ApiProblem(
                503,
                "litellm_disabled",
                "Configure the private LiteLLM endpoint and admin key.",
            )
        return f"{self.url}{path}", {"Authorization": f"Bearer {self.key}"}

    def call(self, path: str, payload: dict, *, method: str = "POST") -> dict:
        url, headers = self.connection(path)
        try:
            response = self.http.request(method, url, json=payload, headers=headers)
        except HTTPError as error:
            raise ApiProblem(
                502, "litellm_unreachable", "LiteLLM could not be reached."
            ) from error
        if not response.is_success:
            raise ApiProblem(
                502,
                "litellm_rejected",
                f"LiteLLM rejected the request (HTTP {response.status_code}).",
            )
        try:
            value = response.json()
        except ValueError as error:
            raise ApiProblem(
                502, "litellm_response", "LiteLLM returned an unexpected response."
            ) from error
        if not isinstance(value, dict):
            raise ApiProblem(
                502, "litellm_response", "LiteLLM returned an unexpected response."
            )
        return value

    def register(self, alias: str, identity: str, parameters: dict) -> str:
        result = self.call(
            "/model/new",
            {
                "model_name": alias,
                "model_info": {"id": identity, "mode": "chat"},
                "litellm_params": parameters,
            },
        )
        remote_id = (
            (result.get("model_info") or {}).get("id")
            or result.get("model_id")
            or identity
        )
        return str(remote_id)

    def remove(self, identity: str) -> None:
        self.call("/model/delete", {"id": identity})

    async def completion(self, payload: dict):
        url, headers = self.connection("/v1/chat/completions")
        try:
            request = self.stream.build_request(
                "POST", url, headers=headers, json=payload
            )
            return await self.stream.send(request, stream=payload.get("stream") is True)
        except HTTPError as error:
            raise ApiProblem(
                502, "litellm_unreachable", "LiteLLM could not be reached."
            ) from error
