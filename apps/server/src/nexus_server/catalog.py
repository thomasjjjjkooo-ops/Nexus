import re
from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)
from sqlalchemy import select
from sqlalchemy.orm import Session
from yaml import YAMLError, safe_dump, safe_load

from nexus_server.db import CustomCatalogTemplate
from nexus_server.problem import ApiProblem

SECRET_REF_PATTERN = re.compile(
    r"^secret:([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})$"
)
MAX_CUSTOM_TEMPLATE_BYTES = 65_536
FORBIDDEN_PATH_TOKENS = (
    "docker.sock",
    "podman.sock",
    "..",
    "/var/run/docker",
    "/run/docker",
    "/proc",
    "/sys",
    "/dev",
    "/etc/shadow",
    "/etc/passwd",
)

Slug = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{0,47}$")]
PortNumber = Annotated[int, Field(ge=1, le=65535)]
ImageRef = Annotated[
    str,
    StringConstraints(
        pattern=r"^[a-z0-9][a-z0-9._/-]*:[a-zA-Z0-9_.-]+@sha256:[a-f0-9]{64}$"
    ),
]
EnvironmentName = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{0,63}$")]
VolumeOwner = Annotated[str, StringConstraints(pattern=r"^\d{1,9}:\d{1,9}$")]


class CatalogModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CatalogVersion(CatalogModel):
    version: str
    image: ImageRef
    download_bytes: dict[Literal["amd64", "arm64"], Annotated[int, Field(gt=0)]]
    command: list[str] | None = None


class CatalogPort(CatalogModel):
    key: Slug
    container: PortNumber
    default: PortNumber


class CatalogVolume(CatalogModel):
    key: Slug
    path: Annotated[str, StringConstraints(pattern=r"^/[A-Za-z0-9_/.-]+$")]
    owner: VolumeOwner | None = None


class HostBindMount(CatalogModel):
    source: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)
    ]
    target_name: Slug
    read_only: bool = True


class CatalogEnvironment(CatalogModel):
    key: EnvironmentName
    default: str = ""
    options: list[str] = Field(default_factory=list)
    secret: bool = False

    @model_validator(mode="after")
    def validate_default(self) -> "CatalogEnvironment":
        if self.secret:
            if self.options or self.default:
                raise ValueError(
                    "Secret environment entries must not embed default values or options."
                )
            return self
        if not self.options:
            raise ValueError("Non-secret environment entries require options.")
        if self.default not in self.options:
            raise ValueError("The default must be one of the environment choices.")
        return self


class CatalogHealth(CatalogModel):
    type: Literal["http", "command", "process"]
    path: str | None = None
    command: list[str] = Field(default_factory=list)
    start_seconds: int = Field(default=10, ge=0, le=120)

    @model_validator(mode="after")
    def validate_probe(self) -> "CatalogHealth":
        if self.type != "process" and not self.command:
            raise ValueError("The health check requires a command.")
        if self.type == "http" and (not self.path or not self.path.startswith("/")):
            raise ValueError("An HTTP health check requires a path.")
        return self


class ResourceRequirements(CatalogModel):
    cpu_cores: int = Field(ge=1)
    memory_mib: int = Field(ge=64)
    gpu: bool = False


class RuntimeDefinition(CatalogModel):
    type: Literal["docker"] = "docker"
    entrypoint: list[str] = Field(default_factory=list)
    command: list[str] = Field(default_factory=list)
    configs: dict[str, str] = Field(default_factory=dict)


class CatalogTemplate(CatalogModel):
    id: Slug
    name: str
    category: Literal["storage", "ai", "development", "network"]
    source: str
    image_source: str | None = None
    versions: list[CatalogVersion] = Field(min_length=1)
    runtime: RuntimeDefinition = Field(default_factory=RuntimeDefinition)
    ports: list[CatalogPort] = Field(min_length=1)
    volumes: list[CatalogVolume]
    allow_host_binds: bool = False
    host_bind_target_prefix: Annotated[
        str, StringConstraints(pattern=r"^/[A-Za-z0-9_/-]+$")
    ] = "/data"
    environment: list[CatalogEnvironment] = Field(default_factory=list)
    healthcheck: CatalogHealth
    requirements: ResourceRequirements
    capabilities: tuple[
        Literal["start"], Literal["stop"], Literal["restart"], Literal["logs"]
    ] = ("start", "stop", "restart", "logs")
    web_ui: bool = True
    documented_setup: str | None = None
    custom: bool = False

    @model_validator(mode="after")
    def validate_unique_keys(self) -> "CatalogTemplate":
        groups = (
            [item.version for item in self.versions],
            [item.key for item in self.ports],
            [item.key for item in self.volumes],
            [item.path for item in self.volumes],
            [item.key for item in self.environment],
        )
        if any(len(keys) != len(set(keys)) for keys in groups):
            raise ValueError(
                "Version, port, volume and environment keys must be unique."
            )
        return self


class DeployInput(CatalogModel):
    template_id: Slug
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
    ]
    version: str = Field(min_length=1, max_length=64)
    ports: dict[Slug, PortNumber]
    environment: dict[EnvironmentName, str] = Field(default_factory=dict)
    host_binds: list[HostBindMount] = Field(default_factory=list, max_length=12)


class DeploymentPlan(CatalogModel):
    version: str
    project: str
    image: ImageRef
    ports: dict[str, int]
    environment: dict[str, str]
    secret_bindings: dict[str, str] = Field(default_factory=dict)
    volumes: dict[str, str]
    volume_owners: dict[str, VolumeOwner] = Field(default_factory=dict)
    host_binds: list[HostBindMount] = Field(default_factory=list)
    compose_yaml: str
    web_ui: bool
    wait_seconds: int


def load_catalog(directory: Path) -> dict[str, CatalogTemplate]:
    templates = {}
    for path in sorted(directory.glob("*.yaml")):
        template = CatalogTemplate.model_validate(
            safe_load(path.read_text(encoding="utf-8"))
        )
        if template.id in templates:
            raise ValueError(f"Catalog template {template.id} is duplicated.")
        templates[template.id] = template
    return templates


def catalog_template(catalog: dict[str, CatalogTemplate], key: str) -> CatalogTemplate:
    if key not in catalog:
        raise ApiProblem(
            404,
            "template_missing",
            "The requested application template does not exist.",
        )
    return catalog[key]


def catalog_version(template: CatalogTemplate, version: str) -> CatalogVersion:
    for candidate in template.versions:
        if candidate.version == version:
            return candidate
    raise ApiProblem(
        422,
        "version_unavailable",
        "The selected version is outside this template's pinned versions.",
    )


def _is_forbidden_path(path: str) -> bool:
    lowered = path.lower()
    if not path.startswith("/"):
        return True
    return any(token in lowered for token in FORBIDDEN_PATH_TOKENS)


def parse_custom_template(yaml_text: str, builtin_ids: set[str]) -> CatalogTemplate:
    if len(yaml_text.encode("utf-8")) > MAX_CUSTOM_TEMPLATE_BYTES:
        raise ApiProblem(
            422,
            "template_too_large",
            "Custom catalog templates must be 64 KiB or smaller.",
        )
    try:
        raw = safe_load(yaml_text)
    except YAMLError as error:
        raise ApiProblem(
            422,
            "invalid_template_yaml",
            f"Template YAML could not be parsed: {error}",
        ) from error
    if not isinstance(raw, dict):
        raise ApiProblem(
            422,
            "invalid_template_yaml",
            "Template YAML must define a mapping at the document root.",
        )
    if "custom" in raw:
        raise ApiProblem(
            422,
            "invalid_template_yaml",
            "The 'custom' field is managed by Nexus and cannot be set in YAML.",
        )
    if "allow_host_binds" in raw or "host_bind_target_prefix" in raw:
        raise ApiProblem(
            422,
            "unsafe_template",
            "Custom catalog templates cannot enable host bind mounts.",
        )
    try:
        template = CatalogTemplate.model_validate(raw)
    except ValidationError as error:
        first = error.errors()[0]
        loc = ".".join(str(part) for part in first.get("loc", ()))
        msg = first.get("msg", "Invalid template schema.")
        raise ApiProblem(
            422,
            "invalid_template_schema",
            f"Template validation failed ({loc or 'root'}): {msg}",
        ) from error
    if template.id in builtin_ids:
        raise ApiProblem(
            409,
            "template_id_conflict",
            "Custom templates cannot override a built-in template id.",
        )
    for url in (template.source, template.image_source, template.documented_setup):
        if url is not None and not url.startswith("https://"):
            raise ApiProblem(
                422,
                "unsafe_template",
                "Template documentation and source URLs must use https://.",
            )
    for volume in template.volumes:
        if _is_forbidden_path(volume.path):
            raise ApiProblem(
                422,
                "unsafe_template",
                f"Volume mount path '{volume.path}' is disallowed by catalog security policy.",
            )
    for target_path in template.runtime.configs:
        if _is_forbidden_path(target_path):
            raise ApiProblem(
                422,
                "unsafe_template",
                f"Config target path '{target_path}' is disallowed by catalog security policy.",
            )
    return template.model_copy(update={"custom": True})


def load_all_templates(
    builtin: dict[str, CatalogTemplate], session: Session
) -> dict[str, CatalogTemplate]:
    merged = dict(builtin)
    rows = session.scalars(select(CustomCatalogTemplate)).all()
    for row in rows:
        if row.id in merged:
            continue
        try:
            merged[row.id] = parse_custom_template(row.yaml_text, set(builtin))
        except ApiProblem:
            continue
    return merged


def _existing_bind_directory(path: Path) -> Path | None:
    try:
        if not path.is_absolute():
            return None
        resolved = path.resolve(strict=True)
        if resolved.is_dir() and not any(
            token in resolved.as_posix().lower() for token in FORBIDDEN_PATH_TOKENS
        ):
            return resolved
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def resolved_bind_roots(roots: tuple[Path, ...]) -> list[Path]:
    return [resolved for root in roots if (resolved := _existing_bind_directory(root))]


def _resolve_host_binds(
    template: CatalogTemplate,
    binds: list[HostBindMount],
    allowed_bind_roots: tuple[Path, ...],
) -> tuple[list[HostBindMount], list[dict[str, object]]]:
    if not binds:
        return [], []
    if not template.allow_host_binds:
        raise ApiProblem(
            422,
            "host_binds_not_allowed",
            "This template does not permit host directory bind mounts.",
        )
    if not allowed_bind_roots:
        raise ApiProblem(
            422,
            "host_bind_not_allowed",
            "Configure NEXUS_STORAGE_BIND_ROOTS before mounting host directories.",
        )
    resolved_roots = resolved_bind_roots(allowed_bind_roots)
    if not resolved_roots:
        raise ApiProblem(
            422,
            "host_bind_not_allowed",
            "No valid allowlisted storage bind roots are configured.",
        )
    prefix = template.host_bind_target_prefix.rstrip("/") or "/data"
    reserved_targets = {volume.path.rstrip("/") for volume in template.volumes}
    seen_targets: set[str] = set()
    normalized: list[HostBindMount] = []
    compose_entries: list[dict[str, object]] = []
    for item in binds:
        raw_source = item.source.strip()
        normalized_slashes = raw_source.replace("\\", "/")
        if any(token in normalized_slashes.lower() for token in FORBIDDEN_PATH_TOKENS):
            raise ApiProblem(
                422,
                "host_bind_not_allowed",
                f"Host bind path '{raw_source}' is disallowed by catalog security policy.",
            )
        resolved = _existing_bind_directory(Path(raw_source))
        if resolved is None or not any(
            resolved.is_relative_to(root) for root in resolved_roots
        ):
            raise ApiProblem(
                422,
                "host_bind_not_allowed",
                "Host binds require an existing absolute directory under NEXUS_STORAGE_BIND_ROOTS.",
            )
        target = f"{prefix}/{item.target_name}"
        if target in seen_targets or target in reserved_targets:
            raise ApiProblem(
                422,
                "invalid_host_bind",
                f"Duplicate or conflicting mount target '{target}'.",
            )
        seen_targets.add(target)
        clean_source = str(resolved)
        normalized.append(
            HostBindMount(
                source=clean_source,
                target_name=item.target_name,
                read_only=item.read_only,
            )
        )
        compose_entries.append(
            {
                "type": "bind",
                "source": clean_source.replace("$", "$$"),
                "bind": {"create_host_path": False},
                "target": target,
                "read_only": item.read_only,
            }
        )
    return normalized, compose_entries


def validate_plan_binds(
    plan: DeploymentPlan,
    template_id: str,
    templates: dict[str, CatalogTemplate],
    allowed_bind_roots: tuple[Path, ...],
) -> None:
    if not plan.host_binds:
        return
    normalized, entries = _resolve_host_binds(
        catalog_template(templates, template_id), plan.host_binds, allowed_bind_roots
    )
    # Only refresh mount options on an older plan. Never silently follow a
    # changed symlink or move a mount when restoring a retained deployment.
    manifest = safe_load(plan.compose_yaml)
    mounts = manifest["services"]["app"]["volumes"]
    saved_binds = [mount for mount in mounts if mount["type"] == "bind"]
    if normalized != plan.host_binds or [item["target"] for item in saved_binds] != [
        entry["target"] for entry in entries
    ]:
        raise ApiProblem(
            422, "host_bind_not_allowed", "The saved host mount layout has changed."
        )
    if saved_binds != entries:
        for mount, entry in zip(saved_binds, entries, strict=True):
            mount.update(entry)
        plan.compose_yaml = safe_dump(manifest, allow_unicode=True, sort_keys=False)


def make_plan(
    template: CatalogTemplate,
    inputs: DeployInput,
    deployment_id: str,
    project: str,
    *,
    allowed_bind_roots: tuple[Path, ...] = (),
) -> DeploymentPlan:
    release = catalog_version(template, inputs.version)
    if set(inputs.ports) != {port.key for port in template.ports} or len(
        set(inputs.ports.values())
    ) != len(inputs.ports):
        raise ApiProblem(
            422,
            "invalid_ports",
            "Choose one distinct host port for each template port.",
        )
    options = {item.key: item for item in template.environment}
    environment: dict[str, str] = {}
    secret_bindings: dict[str, str] = {}
    compose_env: dict[str, str] = {}
    for key, value in inputs.environment.items():
        if key not in options:
            raise ApiProblem(
                422,
                "invalid_environment",
                "Choose only the environment values declared by the template.",
            )
        spec = options[key]
        if spec.secret:
            if not value:
                continue
            match = SECRET_REF_PATTERN.match(value)
            if not match:
                raise ApiProblem(
                    422,
                    "invalid_environment",
                    "Secret environment parameters must reference a password vault entry (secret:<id>).",
                )
            secret_id = match.group(1)
            environment[key] = f"secret:{secret_id}"
            secret_bindings[key] = secret_id
            compose_env[key] = f"${{NEXUS_SECRET_{key}}}"
        elif value not in spec.options:
            raise ApiProblem(
                422,
                "invalid_environment",
                "Choose only the environment values declared by the template.",
            )
    for key, spec in options.items():
        if spec.secret:
            continue
        chosen = inputs.environment.get(key, spec.default)
        environment[key] = chosen
        compose_env[key] = chosen.replace("$", "$$")
    volumes = {volume.key: f"{project}-{volume.key}" for volume in template.volumes}
    normalized_binds, compose_binds = _resolve_host_binds(
        template, inputs.host_binds, allowed_bind_roots
    )
    service = {
        "image": release.image,
        "labels": {"io.nexus.managed": "true", "io.nexus.deployment": deployment_id},
        "security_opt": ["no-new-privileges:true"],
        "cap_drop": ["NET_RAW"],
        "restart": "unless-stopped",
        "ports": [
            {
                "target": port.container,
                "published": str(inputs.ports[port.key]),
                "host_ip": "127.0.0.1",
                "protocol": "tcp",
            }
            for port in template.ports
        ],
        "environment": compose_env,
        "volumes": [
            *[
                {
                    "type": "volume",
                    "source": volume.key,
                    "target": volume.path,
                    **({"volume": {"nocopy": True}} if volume.owner else {}),
                }
                for volume in template.volumes
            ],
            *compose_binds,
        ],
    }
    compose = {"name": project, "services": {"app": service}}
    if volumes:
        compose["volumes"] = {
            key: {"name": name, "external": True} for key, name in volumes.items()
        }
    if template.runtime.entrypoint:
        service["entrypoint"] = [
            arg.replace("$", "$$") for arg in template.runtime.entrypoint
        ]
    command = (
        release.command if release.command is not None else template.runtime.command
    )
    if command:
        service["command"] = [arg.replace("$", "$$") for arg in command]
    if template.runtime.configs:
        configs = {
            f"config{index}": {"content": content.replace("$", "$$")}
            for index, content in enumerate(template.runtime.configs.values())
        }
        compose["configs"] = configs
        service["configs"] = [
            {"source": source, "target": path.replace("$", "$$")}
            for source, path in zip(configs, template.runtime.configs, strict=True)
        ]
    if template.healthcheck.type != "process":
        service["healthcheck"] = {
            "test": [
                "CMD",
                *(arg.replace("$", "$$") for arg in template.healthcheck.command),
            ],
            "interval": "3s",
            "timeout": "3s",
            "retries": 12,
            "start_period": f"{template.healthcheck.start_seconds}s",
        }
    if template.requirements.gpu:
        service["gpus"] = "all"
    return DeploymentPlan(
        version=inputs.version,
        project=project,
        image=release.image,
        ports={port.key: inputs.ports[port.key] for port in template.ports},
        environment=environment,
        secret_bindings=secret_bindings,
        volumes=volumes,
        volume_owners={
            volume.key: volume.owner for volume in template.volumes if volume.owner
        },
        host_binds=normalized_binds,
        compose_yaml=safe_dump(compose, allow_unicode=True, sort_keys=False),
        web_ui=template.web_ui,
        wait_seconds=max(45, template.healthcheck.start_seconds + 45),
    )
