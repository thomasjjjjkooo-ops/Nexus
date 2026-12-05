import httpx2
import pytest

from nexus_server.adapters.backup_storage import BackupStorageAdapter
from nexus_server.problem import ApiProblem


def test_backup_storage_allowlist_auth_and_redirect_rejection(tmp_path):
    archive = tmp_path / "nexus-backup-20261206-000000-abcd1234.nxsbak"
    archive.write_bytes(b"NEXUS-BACKUP\x01encrypted-bytes")
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        if "redirect" in str(request.url):
            return httpx2.Response(302, headers={"Location": "https://evil.example"})
        if "fail" in str(request.url):
            return httpx2.Response(500)
        return httpx2.Response(201)

    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    adapter = BackupStorageAdapter(
        client,
        frozenset(
            {
                "https://dav.example/backups",
                "https://dav.example/redirect",
                "https://dav.example/fail",
            }
        ),
    )

    # Disallowed target rejected
    with pytest.raises(ApiProblem) as denied:
        adapter.upload(
            kind="webdav",
            base_url="https://other.example/backups",
            filename=archive.name,
            archive_path=archive,
        )
    assert denied.value.status == 403
    assert denied.value.code == "backup_target_not_allowed"

    # WebDAV Basic Auth upload succeeds
    dav_secret = "webdav-fixture-pass"
    adapter.upload(
        kind="webdav",
        base_url="https://dav.example/backups/",
        filename=archive.name,
        archive_path=archive,
        username="nexus",
        secret_value=dav_secret,
    )
    assert len(seen) == 1
    assert seen[0].headers["authorization"].startswith("Basic ")
    assert seen[0].content == b"NEXUS-BACKUP\x01encrypted-bytes"

    # HTTP PUT Bearer auth upload succeeds
    bearer_secret = "put-fixture-token"
    adapter.upload(
        kind="http_put",
        base_url="https://dav.example/backups",
        filename=archive.name,
        archive_path=archive,
        secret_value=bearer_secret,
    )
    assert seen[1].headers["authorization"] == f"Bearer {bearer_secret}"

    # Redirect blocked
    with pytest.raises(ApiProblem) as redir:
        adapter.upload(
            kind="http_put",
            base_url="https://dav.example/redirect",
            filename=archive.name,
            archive_path=archive,
        )
    assert redir.value.code == "backup_remote_redirect"

    # Non-2xx rejected
    with pytest.raises(ApiProblem) as err:
        adapter.upload(
            kind="http_put",
            base_url="https://dav.example/fail",
            filename=archive.name,
            archive_path=archive,
        )
    assert err.value.code == "backup_remote_rejected"

    # Traversal filename rejected
    with pytest.raises(ApiProblem) as bad_name:
        adapter.upload(
            kind="http_put",
            base_url="https://dav.example/backups",
            filename="../escape.nxsbak",
            archive_path=archive,
        )
    assert bad_name.value.code == "backup_invalid_name"
