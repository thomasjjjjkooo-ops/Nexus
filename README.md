<p align="center">
  <img src="docs/assets/nexus-logo.png" alt="Nexus logo" width="128" height="128" />
</p>

<h1 align="center">Nexus</h1>

<p align="center">
  <strong>Modular Personal AI Infrastructure Control Plane</strong>
</p>

<p align="center">
  <strong>English</strong> · <a href="README.zh-CN.md">简体中文</a>
</p>

<p align="center">
  <a href="https://github.com/thomasjjjjkooo-ops/Nexus/actions/workflows/ci.yml"><img src="https://github.com/thomasjjjjkooo-ops/Nexus/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <a href="https://github.com/thomasjjjjkooo-ops/Nexus/releases/latest"><img src="https://img.shields.io/github/v/release/thomasjjjjkooo-ops/Nexus" alt="Release" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue.svg" alt="License: Apache-2.0" /></a>
  <img src="https://img.shields.io/badge/python-3.12%2B-3776ab.svg" alt="Python 3.12+" />
  <img src="https://img.shields.io/badge/go-agent-00add8.svg" alt="Go Agent" />
  <img src="https://img.shields.io/badge/react-19%20%2B%20vite-61dafb.svg" alt="React 19 + Vite" />
</p>

Nexus is an open-source, local-first control plane for personal AI infrastructure. Instead of acting as a static bookmark page, it coordinates local and remote nodes, Docker containers, pinned application deployments, a unified AI model gateway, ComfyUI workflows, GPU task scheduling, and safe ingress/egress networking from a single Web console and OpenAPI-first backend.

---

## Core Capabilities

| Domain                           | Highlights                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| -------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Control Plane & Auth**         | FastAPI + SQLite (Alembic migrations), React 19 + TypeScript console (EN / 简体中文, light/dark themes, global `Ctrl+K`/`Cmd+K` command palette with bilingual/pinyin search & quick actions, custom CSS appearance editor with presets, visual tokens, live preview & `?safe-css=1` safe mode), Argon2id local accounts with Web user/session governance & RFC 6238 TOTP MFA (one-time recovery codes, encrypted secrets in key rotation, last-admin protection, forced session revocation), OIDC Authorization Code + PKCE, 4 RBAC roles (`administrator`, `operator`, `developer`, `viewer`), searchable/filterable audit log with formula-safe CSV/JSON export, API rate limiting                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| **Applications & Catalog**       | External service health probing (allowlisted, no redirects), Uptime Kuma-style visual runtime status monitor (background polling, heartbeat bars, 24h/30d uptime, latency trend chart, and incident history), active alert rules & notification center (Webhook HMAC/Bearer, Telegram, Discord, Feishu, DingTalk, Bark, SMTP with allowlists, cooldowns & maintenance-mode auto-silence), label-authorized Docker lifecycle, live container resource stats (CPU/memory/network/PIDs), SSE live-follow logs with keyword highlight & `.log` export, 16 pinned digest-locked catalog templates (OpenList, ComfyUI, SillyTavern, code-server, Open WebUI, LiteLLM, Ollama, Caddy, Mihomo, sing-box, vLLM, n8n, Qdrant, Speaches, Kokoro TTS, SearXNG), validated custom YAML template import, password-vault `secret:<id>` environment bindings (redacted in Compose preview and injected ephemerally at start), Compose preview, port/resource preflight, volume-snapshot updates with automatic rollback                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| **AI Model Gateway & Workflows** | LiteLLM integration with encrypted provider credentials & zero-downtime key rotation, unified `/llm/v1` OpenAI-compatible endpoint, per-app Bearer keys with daily/monthly token quotas & USD budget enforcement, automatic model fallback chains, streaming TTFT, token & estimated cost trend analytics (without logging prompts), LM Studio advanced control plane (Native v1 / Legacy v0 capability probing, parameterized model load/unload with context length, eval batch size, Flash Attention, KV-cache GPU offload & MoE experts, remote download progress tracking, stateful native chat with reasoning & MCP integrations, tokens/s & TTFT telemetry, and one-click gateway sync), native Ollama management console (`/api/tags`, `/api/ps` VRAM inspection, `keep_alive` load/unload, model pull/delete, and one-click gateway sync), ComfyUI API workflow submission with typed parameter form schemas, auto-detection, WebSocket live progress, and a searchable Works Gallery with lightbox preview and one-click parameter replay; unified multi-node local Model Assets inventory (`/models`) scanning allowlisted read-only directories on the control plane and remote Go agents with partial SHA-256 deduplication and storage distribution; unified MCP Server Registry & Gateway (`/mcp`) with `NEXUS_MCP_TARGETS` allowlisting, Streamable HTTP / SSE capability & tool-catalog probing, encrypted upstream auth headers, and per-application scoped `nxm_` Bearer tokens proxied via `/mcp/v1/{server_id}` |
| **Network Management**           | Caddy domain/path-priority reverse proxy, HTTP / local CA / public ACME TLS inspection, CIDR access control, WebSocket forwarding, and one-click **Universal App Login Portal** (`/__nexus_auth/*` + `/app-auth` forward-auth gateway with strict-CSP Nexus username/password + TOTP MFA login screen, per-app RBAC role allowlists, isolated revocable sessions, and copyable Caddy/Nginx/Traefik snippets for apps without native auth like ComfyUI, Qdrant, and SearXNG); Mihomo & sing-box proxy nodes, groups, and per-app HTTP(S) egress; redacted config diff, native engine validation, post-apply reachability check, and automatic rollback                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| **Distributed Nodes**            | Lightweight cross-platform Go Agent (`linux/amd64`, `linux/arm64`, `darwin/arm64`, `windows/amd64`) connecting outbound over HTTPS to a dedicated agent gateway with one-time enrollment tokens, encrypted Ed25519 identity, anti-replay signed heartbeats, agent version/capability drift alerts, resource metrics, node maintenance/drain scheduling mode (graceful drain with optional job cancel and model unload), and scoped remote Docker lifecycle (`start`/`stop`/`restart`/`pause`/`unpause`) & logs                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| **GPU Orchestration**            | Heterogeneous GPU telemetry covering NVIDIA CUDA (with MIG safety), Apple Silicon unified memory (never conflated with dedicated VRAM), AMD ROCm (`rocm-smi`), and Intel Arc (`xpu-smi`), 7-day persisted host/node/GPU historical time-series trend charts (`1h`/`24h`/`7d`), persistent priority queue (`low`/`normal`/`high`), exclusive device leases, `llama.cpp`, `LM Studio`, and `Ollama` official model load/unload & idle/memory-pressure eviction, and ComfyUI workflow scheduling                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| **Production Operations**        | Read-only HTTPS static console (Caddy), file-injected secrets, transactional master-key rewrap (`rotate_secrets`), online AES-256-GCM encrypted SQLite backups (`backup`) with Web console management (`/backups`: one-click snapshot, integrity verification, download, automated retention schedules, and allowlisted WebDAV/OpenList/HTTP-PUT remote sync), and clean restore onto new volumes with automatic credential revocation                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |

---

**SillyTavern sync** lets independent installations share characters, chats, worlds, and presets over a private Syncthing hub. Administrators pair devices and monitor the hub from Nexus. [Deployment and pairing](docs/deployment/sillytavern-sync.md)

**OpenList / AList control plane** adds multi-variant templates (`lite`/`ffmpeg`/`aria2`/`aio`), Password Manager `OPENLIST_ADMIN_PASSWORD` injection & reset, allowlisted host directory bind mounts (`NEXUS_STORAGE_BIND_ROOTS`), Mihomo proxy egress, WebDAV-compatible Caddy auth-bypass/streaming routes, streaming WebDAV backups with remote browse/pull/prune, and a dedicated `/openlist` console for mount health alerts (`storage_unhealthy` / `storage_recovered`), background tasks, WebDAV quick-connect guides, and read-only browsing. [OpenList integration guide](docs/deployment/openlist.md)

## Architecture

```mermaid
flowchart LR
    Browser[Web Browser] -->|HTTPS| Edge[Caddy Static Console & Proxy]
    Browser -->|OIDC + PKCE| IdP[Identity Provider]
    Edge -->|/api/v1 & /llm/v1| API[Nexus FastAPI Control Plane]
    API --> DB[(SQLite + Alembic)]
    API --> Docker[Docker / Catalog / Network Engines]
    API --> AI[LiteLLM / llama.cpp / ComfyUI]
    Agent[Go Node Agents<br/>Linux · macOS · Windows] -->|Outbound HTTPS<br/>Ed25519 Signed Heartbeats| Gateway[Nexus Agent Gateway]
    Gateway --> DB
```

---

## Production Deployment

Nexus `v1.1.0` adds an application password manager to the HTTPS console. It uses the deployment's encryption key and includes saved passwords in encrypted backups.

See the complete guide: [Production Deployment, Upgrade & Recovery](docs/deployment/production.md).

---

## Quick Start with Docker Compose

Requires a running Docker Engine and Docker Compose v2 or newer (supporting `up --wait`). Build, start, and initialize the local administrator from the repository root:

```sh
docker compose config --quiet
docker compose up --build --wait --wait-timeout 90
docker compose exec api python -m nexus_server.admin admin
```

The bootstrap command prompts interactively for a password of at least 12 characters. The API container runs Alembic migrations before accepting traffic and persists SQLite data in the `nexus-data` named volume.

- **Web Console**: `http://127.0.0.1:5173`
- **Interactive API Docs** (dev mode): `http://127.0.0.1:8000/docs`

Use `docker compose logs api web` to inspect logs and `docker compose down` to stop containers while keeping data. If default host ports are occupied, copy `.env.example` to `.env` and adjust the ports.

Administrators can save, search, reveal, and copy application sign-in passwords in **Password manager**. Configure a persistent `NEXUS_AI_ENCRYPTION_KEY` for local development or use the deployed key file. The existing key also encrypts provider credentials with separate key material. Store updates in Nexus after changing a password in its application. [Key files, rotation, and recovery](docs/deployment/production.md#密钥文件和轮换)

> On macOS, if the Docker Desktop CLI is not on `PATH`, run `export PATH="/Applications/Docker.app/Contents/Resources/bin:$PATH"` first.

### Optional Compose Profiles

Nexus keeps privileges opt-in via composable overlays:

- **Local Docker Management (`compose.docker.yaml`)**: Mounts the local Docker Unix socket for API access. Only containers labeled `io.nexus.managed=true` are discoverable and controllable, authorized by full 64-char container ID.
  ```sh
  docker compose -f compose.yaml -f compose.docker.yaml up --build --wait --wait-timeout 90
  ```
  On Linux, set `NEXUS_DOCKER_SOCKET_PATH` and `NEXUS_DOCKER_GID` in `.env` if needed. See [Security Foundation](docs/security/foundation.md).
- **External Services**: Register any HTTP(S) service URL in **Applications → Register application**. To enable health checks, add the exact probe URL(s) to `NEXUS_HEALTH_TARGETS` (comma-separated) before starting the API container.
- **Application Catalog**: With `compose.docker.yaml` enabled, open **Catalog**, pick a pinned version, review image size, ports, volumes, conflicts, and rendered Compose YAML via **Check and preview**, then confirm **Deploy**. Updates snapshot volumes and roll back automatically on failure; removals explicitly ask whether to retain or erase owned volumes. See [Catalog Template Spec](catalog/README.md).
- **AI Model Gateway & Clients (`compose.ai.yaml` + `compose.ai-clients.yaml`)**: Launches LiteLLM, ComfyUI, SillyTavern, Open WebUI, and code-server. Manage providers, models, per-app keys, and token usage in **Model gateway**, and run ComfyUI API workflows with live WebSocket progress in **Workflows**. See [AI Services Deployment](docs/deployment/ai-services.md).
- **Network Management (`compose.network.yaml`)**: Manages Caddy ingress domains, TLS certificates, CIDR rules, and per-app Mihomo / sing-box egress policies with diff preview, native validation, and automatic rollback. See [Network Management Guide](docs/deployment/network-management.md).
- **Distributed Nodes (`compose.nodes.yaml`)**: Starts the dedicated HTTPS agent gateway. Issue one-time invitations in **Nodes**, monitor Linux/macOS/Windows agents, and manage explicitly authorized remote Docker containers. Prebuilt binaries are available on [GitHub Releases](https://github.com/thomasjjjjkooo-ops/Nexus/releases). See [Distributed Nodes Guide](docs/deployment/distributed-nodes.md).
- **GPU Orchestration (`compose.compute.yaml`)**: Inspect node GPUs, configure `llama.cpp` and ComfyUI executors, and submit prioritized workloads in **GPU & tasks** with automatic idle/memory-pressure model unloading. See [GPU Compute Guide](docs/deployment/gpu-compute.md).

---

## Native Development

Toolchain versions are recorded in `.python-version`, `.node-version`, and `apps/agent/go.mod` (Python 3.12+, `uv 0.11.6`, Node.js 24, Go 1.26.12+).

Start the FastAPI control plane from the repository root:

```sh
uv sync --locked --directory apps/server
uv run --locked --directory apps/server alembic upgrade head
uv run --locked --directory apps/server python -m nexus_server.admin admin
uv run --locked --directory apps/server uvicorn nexus_server.main:app --reload --host 127.0.0.1 --no-proxy-headers
```

Start the React console in another terminal:

```sh
npm ci
npm run dev
```

Native SQLite defaults to `apps/server/nexus.db` (override with `NEXUS_DATABASE_URL`). Use `NEXUS_API_TARGET` for a custom API proxy address, `NEXUS_HEALTH_TARGETS` for external probes, `NEXUS_ALLOWED_HOSTS` for reverse-proxied hostnames, and `NEXUS_DOCKER_SOCKET` for local Docker access.

> **Windows Native Notes**: In PowerShell, set environment variables via `$env:NEXUS_DATABASE_URL = "sqlite:///..."` (use forward slashes in SQLite paths). Local Docker control on Windows is supported through Docker Desktop with Compose overlays or the Windows Node Agent (`npipe:////./pipe/docker_engine`). `.gitattributes` enforces LF line endings so Prettier checks stay consistent on Windows.

---

## Testing & Verification

```sh
# Backend lint, formatting, and unit/integration tests
uv run --locked --directory apps/server ruff check . ../../tests
uv run --locked --directory apps/server ruff format --check . ../../tests
uv run --locked --directory apps/server pytest

# Frontend lint, formatting, typecheck, build, and Playwright E2E
npm run lint
npm run format:check
npm run build
npx playwright install chromium
npm run test:e2e

# Go Node Agent checks
cd apps/agent && gofmt -l . && go vet ./... && go test ./...
```

After changing any FastAPI response/request schema, regenerate the shared OpenAPI spec and TypeScript types:

```sh
npm run contracts:generate
```

Docker Compose end-to-end acceptance scripts (`tests/integration/smoke_*.py`) create and clean up isolated disposable Compose projects for Docker management, Catalog deployments, AI services, Network routing, Distributed nodes, GPU compute, and Production HTTPS/OIDC/backup verification.

---

## Documentation

- [Architecture Decision Record (ADR 0001)](docs/architecture/0001-control-plane.md)
- [Security Model & Boundaries](docs/security/foundation.md)
- [Third-Party Integration Survey](docs/architecture/integration-survey.md)
- [Production Deployment & Recovery](docs/deployment/production.md)
- [Changelog](CHANGELOG.md)

## License

Licensed under the [Apache-2.0 License](LICENSE).
