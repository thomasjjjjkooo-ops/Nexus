# OpenList / AList Integration Guide

Nexus provides an end-to-end control plane experience for **OpenList / AList** across deployment, networking, encrypted backups, and native storage monitoring:

1. **Multi-variant Catalog Template (`catalog/templates/openlist.yaml`)**:
   - Digest-pinned `4.2.0` (`lite`), `4.2.0-ffmpeg`, `4.2.0-aria2`, `4.2.0-aio`, and `4.1.10`.
   - Password Manager `secret:<id>` binding for `OPENLIST_ADMIN_PASSWORD` (redacted in Compose preview and injected ephemerally at container start), plus `TZ`, `UMASK`, and `RUN_ARIA2`.
   - Controlled post-deploy admin password reset (`POST /api/v1/catalog/deployments/{id}/openlist-password`) backed by Password Manager entries.
   - Allowlisted host directory bind mounts via `NEXUS_STORAGE_BIND_ROOTS` (e.g. `/srv/media,/srv/models`) mapped cleanly under `/data/<name>` with default read-only protection.

2. **Proxy Egress & WebDAV-compatible Reverse Proxy**:
   - `openlist` is registered as an egress application on Mihomo (`nexus-mihomo:17893`), with a dedicated overlay at `compose.network-openlist.yaml`.
   - Caddy ingress rules support `auth_bypass_paths` (e.g. `/dav/*`, `/d/*`, `/p/*`) and `stream_proxy` (`flush_interval -1`), keeping browser UI behind Nexus Universal App Login & MFA while allowing WebDAV clients and media players to connect directly (still guarded by CIDR allowlists when configured).

3. **Enhanced WebDAV / OpenList Encrypted Backups (`/backups`)**:
   - Streaming uploads (`Content-Length`, 64 KiB chunks) with automatic WebDAV `MKCOL` collection creation on HTTP 404/409.
   - Password Manager credential binding (`remote_secret_ref`), connection testing (`POST /api/v1/backups/remote/test`), remote `.nxsbak` listing, pull-and-verify into local storage, and optional synchronized remote retention pruning (`remote_prune`).

4. **Native OpenList Control Plane & Storage Alerts (`/openlist`)**:
   - Allowlist instances via `NEXUS_OPENLIST_TARGETS` (comma-separated HTTP(S) base URLs) and configure background polling via `NEXUS_OPENLIST_POLL_INTERVAL_SECONDS` (default `60`, `0` disables).
   - Monitors `/api/admin/storage/list` and dispatches `storage_unhealthy` / `storage_recovered` alerts through Nexus's alert channels whenever cloud drive mounts fail or tokens expire.
   - Manage mounts (enable/disable/reload), inspect & retry/cancel/clear background tasks (`offline_download`, `copy`, `upload`, `decompress`), copy WebDAV client instructions (macOS Finder, Infuse, RaiDrive, rclone), browse files read-only, and export secret-redacted configuration JSON snapshots.

## Mounting host directories

Use existing, absolute directories on the local Docker host. Nexus resolves each path and checks it against `NEXUS_STORAGE_BIND_ROOTS` when preparing and starting a deployment, including restores and rollbacks. A missing path, a regular file, or a path that resolves outside the configured roots fails validation. Keep the parent directories under operator control.

With `compose.docker.yaml`, mount each approved directory into the API at the same absolute path that the Docker daemon uses. For example, set `NEXUS_STORAGE_BIND_ROOTS=/srv/media` and add this Compose override on Linux.

```yaml
services:
  api:
    volumes:
      - type: bind
        source: /srv/media
        target: /srv/media
        read_only: true
        bind:
          create_host_path: false
```

The API needs read access to verify paths. The OpenList container has its own read-only setting for each mount. Only enable writes when OpenList needs them. The Docker daemon can inspect environment variables, including passwords injected at startup. Limit access to the daemon and its socket.

## WebDAV backup permissions

Use a dedicated OpenList account scoped to the backup directory. Enable WebDAV read and write, plus file creation and upload. Enable deletion only if Nexus should prune remote archives. Test an upload and restore with a disposable archive. A successful connection test checks reachability and directory access. It cannot prove that writes are allowed. In the OpenList 4.2.0 test, an account without WebDAV write access returned HTTP 403 on upload. [OpenList 4.2.0 permissions](https://github.com/OpenListTeam/OpenList/blob/v4.2.0/internal/model/user.go)

When changing an instance URL or authentication mode, select the credentials for the new destination. For remote backup schedules, a change of storage type, URL or username clears the previous credentials and sync history for that destination. Previously uploaded archives remain at the original location.
