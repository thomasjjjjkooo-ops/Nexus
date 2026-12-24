import httpx2
import pytest

from nexus_server.adapters.backup_storage import (
    MAX_PROPFIND_BYTES,
    BackupStorageAdapter,
)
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
    dav_cred = "webdav-fixture-cred"
    adapter.upload(
        kind="webdav",
        base_url="https://dav.example/backups/",
        filename=archive.name,
        archive_path=archive,
        username="nexus",
        secret_value=dav_cred,
    )
    assert len(seen) == 1
    assert seen[0].headers["authorization"].startswith("Basic ")
    assert seen[0].content == b"NEXUS-BACKUP\x01encrypted-bytes"

    # HTTP PUT Bearer auth upload succeeds
    bearer_cred = "put-fixture-cred"
    adapter.upload(
        kind="http_put",
        base_url="https://dav.example/backups",
        filename=archive.name,
        archive_path=archive,
        secret_value=bearer_cred,
    )
    assert seen[1].headers["authorization"] == f"Bearer {bearer_cred}"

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


@pytest.mark.parametrize("http_status", [200, 404])
def test_download_never_overwrites_or_removes_existing_file(tmp_path, http_status):
    archive = tmp_path / "local-backup.nxsbak"
    archive.write_bytes(b"original")
    target = "https://dav.example/backups"
    adapter = BackupStorageAdapter(
        httpx2.Client(
            transport=httpx2.MockTransport(
                lambda _: httpx2.Response(http_status, content=b"remote")
            )
        ),
        frozenset({target}),
    )
    with pytest.raises(ApiProblem):
        adapter.download_remote(
            kind="webdav", base_url=target, filename=archive.name, destination=archive
        )
    assert archive.read_bytes() == b"original"


def test_webdav_limits_listing_before_buffering_and_closes_other_responses(tmp_path):
    target = "https://dav.example/backups"
    closed = []

    class Listing(httpx2.SyncByteStream):
        def __init__(self, request):
            self.request = request

        def __iter__(self):
            assert self.request.headers.get("depth") == "1"
            yield b"x" * (MAX_PROPFIND_BYTES + 1)
            pytest.fail("Unexpected read after an oversized WebDAV listing")

        def close(self):
            closed.append(self.request.method)

    adapter = BackupStorageAdapter(
        httpx2.Client(
            transport=httpx2.MockTransport(
                lambda request: httpx2.Response(200, stream=Listing(request))
            )
        ),
        frozenset({target}),
    )
    archive = tmp_path / "local-backup.nxsbak"
    archive.write_bytes(b"encrypted")
    assert adapter.test_connection(kind="webdav", base_url=target).ok
    adapter.upload(
        kind="webdav", base_url=target, filename=archive.name, archive_path=archive
    )
    adapter.delete_remote(kind="webdav", base_url=target, filename=archive.name)
    with pytest.raises(ApiProblem) as error:
        adapter.list_remote(kind="webdav", base_url=target)
    assert error.value.code == "backup_remote_invalid"
    assert closed == ["PROPFIND", "PUT", "DELETE", "PROPFIND"]


@pytest.mark.parametrize(
    "body", [b"<bad>\xff</bad>", b"<response><href>http://[</href></response>"]
)
def test_invalid_webdav_listing_is_a_controlled_upstream_error(body):
    target = "https://dav.example/backups"
    adapter = BackupStorageAdapter(
        httpx2.Client(
            transport=httpx2.MockTransport(lambda _: httpx2.Response(207, content=body))
        ),
        frozenset({target}),
    )
    with pytest.raises(ApiProblem) as error:
        adapter.list_remote(kind="webdav", base_url=target)
    assert error.value.status == 502
    assert error.value.code == "backup_remote_invalid"
