from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from yaml import safe_dump, safe_load

from nexus_server.problem import ApiProblem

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


class CatalogEnvironment(CatalogModel):
    key: EnvironmentName
    default: str
    options: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_default(self) -> "CatalogEnvironment":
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
    environment: list[CatalogEnvironment] = Field(default_factory=list)
    healthcheck: CatalogHealth
    requirements: ResourceRequirements
    capabilities: tuple[
        Literal["start"], Literal["stop"], Literal["restart"], Literal["logs"]
    ] = ("start", "stop", "restart", "logs")
    web_ui: bool = True
    documented_setup: str | None = None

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


class DeploymentPlan(CatalogModel):
    version: str
    project: str
    image: ImageRef
    ports: dict[str, int]
    environment: dict[str, str]
    volumes: dict[str, str]
    volume_owners: dict[str, VolumeOwner] = Field(default_factory=dict)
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


def make_plan(
    template: CatalogTemplate, inputs: DeployInput, deployment_id: str, project: str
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
    if any(
        key not in options or value not in options[key].options
        for key, value in inputs.environment.items()
    ):
        raise ApiProblem(
            422,
            "invalid_environment",
            "Choose only the environment values declared by the template.",
        )
    environment = {
        key: inputs.environment.get(key, option.default)
        for key, option in options.items()
    }
    volumes = {volume.key: f"{project}-{volume.key}" for volume in template.volumes}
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
        "environment": {
            key: value.replace("$", "$$") for key, value in environment.items()
        },
        "volumes": [
            {
                "type": "volume",
                "source": volume.key,
                "target": volume.path,
                **({"volume": {"nocopy": True}} if volume.owner else {}),
            }
            for volume in template.volumes
        ],
    }
    compose = {"name": project, "services": {"app": service}}
    if volumes:
        compose["volumes"] = {
            key: {"name": name, "external": True} for key, name in volumes.items()
        }
    if template.runtime.entrypoint:
        service["entrypoint"] = template.runtime.entrypoint
    command = (
        release.command if release.command is not None else template.runtime.command
    )
    if command:
        service["command"] = command
    if template.runtime.configs:
        configs = {
            f"config{index}": {"content": content.replace("$", "$$")}
            for index, content in enumerate(template.runtime.configs.values())
        }
        compose["configs"] = configs
        service["configs"] = [
            {"source": source, "target": path}
            for source, path in zip(configs, template.runtime.configs, strict=True)
        ]
    if template.healthcheck.type != "process":
        service["healthcheck"] = {
            "test": ["CMD", *template.healthcheck.command],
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
        volumes=volumes,
        volume_owners={
            volume.key: volume.owner for volume in template.volumes if volume.owner
        },
        compose_yaml=safe_dump(compose, allow_unicode=True, sort_keys=False),
        web_ui=template.web_ui,
        wait_seconds=max(45, template.healthcheck.start_seconds + 45),
    )
