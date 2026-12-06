from httpx2 import Client, HTTPError

from nexus_server.problem import ApiProblem


class Syncthing:
    def __init__(self, client: Client | None):
        self.client = client

    @property
    def configured(self) -> bool:
        return self.client is not None

    def request(self, method: str, path: str, *, params=None, body=None):
        if self.client is None:
            raise ApiProblem(
                503, "tavern_sync_disabled", "Configure a Syncthing hub first."
            )
        try:
            response = self.client.request(
                method, f"/rest/{path}", params=params, json=body
            )
            response.raise_for_status()
            return response.json() if method == "GET" else None
        except (HTTPError, ValueError):
            raise ApiProblem(
                503,
                "tavern_sync_unavailable",
                "The Syncthing hub could not complete the request.",
            ) from None
