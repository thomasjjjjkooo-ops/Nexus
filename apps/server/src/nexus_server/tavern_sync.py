import re
from pathlib import PurePosixPath
from threading import Lock
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy.orm import Session

from nexus_server.adapters.syncthing import Syncthing
from nexus_server.applications import audit_event
from nexus_server.auth import AUTH_ERRORS, Admin, require_write_header
from nexus_server.problem import ApiProblem, ErrorResponse

router = APIRouter(
    prefix="/api/v1/tavern-sync",
    responses={
        **AUTH_ERRORS,
        409: {
            "model": ErrorResponse,
            "description": "Syncthing configuration conflict",
        },
        503: {"model": ErrorResponse, "description": "Syncthing unavailable"},
    },
)
WRITE = [Depends(require_write_header)]
DEVICE_PATTERN = r"^(?:[A-Z2-7]{7}-){7}[A-Z2-7]{7}$"
DeviceId = Annotated[str, StringConstraints(pattern=DEVICE_PATTERN)]
DatasetId = Literal[
    "st-characters",
    "st-chats",
    "st-worlds",
    "st-groups",
    "st-group-chats",
    "st-avatars",
    "st-openai-presets",
    "st-novelai-presets",
    "st-kobold-presets",
    "st-textgen-presets",
    "st-instruct",
    "st-context",
    "st-sysprompt",
]
DATASETS: dict[DatasetId, str] = {
    "st-characters": "characters",
    "st-chats": "chats",
    "st-worlds": "worlds",
    "st-groups": "groups",
    "st-group-chats": "group chats",
    "st-avatars": "User Avatars",
    "st-openai-presets": "OpenAI Settings",
    "st-novelai-presets": "NovelAI Settings",
    "st-kobold-presets": "KoboldAI Settings",
    "st-textgen-presets": "TextGen Settings",
    "st-instruct": "instruct",
    "st-context": "context",
    "st-sysprompt": "sysprompt",
}


class PairSyncDevice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_id: DeviceId
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
    ]
    datasets: list[DatasetId] = Field(min_length=1, max_length=len(DATASETS))

    @field_validator("datasets")
    @classmethod
    def unique_datasets(cls, values: list[DatasetId]) -> list[DatasetId]:
        if len(values) != len(set(values)):
            raise ValueError("Synchronization datasets must be unique.")
        return values


class SyncDeviceState(BaseModel):
    paused: bool


class SyncDeviceView(BaseModel):
    id: DeviceId
    name: str
    connected: bool
    paused: bool
    datasets: list[DatasetId]


class SyncDatasetView(BaseModel):
    id: DatasetId
    directory: str
    state: str | None = None
    pending_items: int | None = None
    pull_errors: int | None = None


class TavernSyncView(BaseModel):
    configured: bool
    hub_id: DeviceId | None = None
    devices: list[SyncDeviceView]
    datasets: list[SyncDatasetView]


def _incompatible_hub() -> ApiProblem:
    return ApiProblem(
        409,
        "tavern_sync_hub_config",
        "The Syncthing hub has incompatible folder configuration.",
    )


class TavernSync:
    def __init__(self, hub: Syncthing, root: str):
        self.hub = hub
        self.root = PurePosixPath(root)
        self.lock = Lock()

    def _hub_config(self):
        status = self.hub.request("GET", "system/status")
        hub_id = status.get("myID") if isinstance(status, dict) else None
        if not isinstance(hub_id, str) or not re.fullmatch(DEVICE_PATTERN, hub_id):
            raise _incompatible_hub()
        config = self.hub.request("GET", "config")
        if (
            not isinstance(config, dict)
            or not isinstance(config.get("folders"), list)
            or not isinstance(config.get("devices"), list)
            or not isinstance(config.get("options"), dict)
            or not all(
                isinstance(peer, dict) and isinstance(peer.get("deviceID"), str)
                for peer in config["devices"]
            )
        ):
            raise _incompatible_hub()
        folders: dict[str, dict] = {}
        for folder in config["folders"]:
            if not isinstance(folder, dict):
                raise _incompatible_hub()
            dataset = folder.get("id")
            if (
                not isinstance(dataset, str)
                or dataset not in DATASETS
                or dataset in folders
                or not isinstance(folder.get("path"), str)
                or PurePosixPath(folder["path"]) != self.root / DATASETS[dataset]
                or folder.get("type") != "sendreceive"
                or not isinstance(folder.get("devices"), list)
                or not all(
                    isinstance(peer, dict) and isinstance(peer.get("deviceID"), str)
                    for peer in folder["devices"]
                )
            ):
                raise _incompatible_hub()
            folders[dataset] = folder
        return hub_id, config, folders

    @staticmethod
    def _shares(folders, device_id: str) -> list[DatasetId]:
        return [
            dataset
            for dataset in DATASETS
            if dataset in folders
            and any(
                item["deviceID"] == device_id for item in folders[dataset]["devices"]
            )
        ]

    def overview(self) -> TavernSyncView:
        datasets = [
            SyncDatasetView(id=dataset, directory=directory)
            for dataset, directory in DATASETS.items()
        ]
        if not self.hub.configured:
            return TavernSyncView(configured=False, devices=[], datasets=datasets)

        hub_id, config, folders = self._hub_config()
        connections = self.hub.request("GET", "system/connections")["connections"]
        devices = []
        for device in config["devices"]:
            device_id = device["deviceID"]
            shares = self._shares(folders, device_id)
            if device_id != hub_id and shares:
                devices.append(
                    SyncDeviceView(
                        id=device_id,
                        name=device["name"],
                        paused=device["paused"],
                        connected=connections.get(device_id, {}).get(
                            "connected", False
                        ),
                        datasets=shares,
                    )
                )

        for dataset in datasets:
            folder = folders.get(dataset.id)
            if folder is None:
                continue
            if folder["paused"]:
                dataset.state = "paused"
                continue
            status = self.hub.request("GET", "db/status", params={"folder": dataset.id})
            dataset.state = status.get("state")
            dataset.pending_items = status.get("needTotalItems")
            dataset.pull_errors = status.get("pullErrors")
            if status.get("error"):
                dataset.state = "error"
        return TavernSyncView(
            configured=True, hub_id=hub_id, devices=devices, datasets=datasets
        )

    def pair(self, input: PairSyncDevice) -> None:
        device_id = input.device_id
        with self.lock:
            hub_id, config, folders = self._hub_config()
            verified = self.hub.request("GET", "svc/deviceid", params={"id": device_id})
            if verified.get("id") != device_id or device_id == hub_id:
                raise ApiProblem(
                    422,
                    "tavern_sync_device_id",
                    "Enter a valid remote Syncthing device ID.",
                )

            devices = config["devices"]
            device = next(
                (item for item in devices if item["deviceID"] == device_id), None
            )
            shares = self._shares(folders, device_id)
            if device is not None:
                if device["name"] == input.name and set(shares) == set(input.datasets):
                    return
                raise ApiProblem(
                    409,
                    "tavern_sync_device_exists",
                    "This device is already configured.",
                )

            device = self.hub.request("GET", "config/defaults/device")
            device.update(
                deviceID=device_id,
                name=input.name,
                addresses=["dynamic"],
                paused=False,
                introducer=False,
                introducedBy="",
                autoAcceptFolders=False,
            )
            devices.append(device)
            missing = set(input.datasets) - folders.keys()
            defaults = (
                self.hub.request("GET", "config/defaults/folder") if missing else {}
            )
            for dataset in input.datasets:
                folder: dict | None = folders.get(dataset)
                if folder is None:
                    folder = {
                        **defaults,
                        "id": dataset,
                        "label": f"SillyTavern · {DATASETS[dataset]}",
                        "path": str(self.root / DATASETS[dataset]),
                        "type": "sendreceive",
                        "paused": False,
                        "ignorePerms": True,
                        "maxConflicts": -1,
                        "devices": [{"deviceID": hub_id}],
                        "versioning": {
                            "type": "staggered",
                            "params": {"maxAge": "2592000"},
                        },
                    }
                    config["folders"].append(folder)
                folder["devices"].append({"deviceID": device_id})

            # Apply the peer and all shares as one Syncthing configuration change.
            config["options"].update(
                globalAnnounceEnabled=False,
                localAnnounceEnabled=False,
                relaysEnabled=False,
                natEnabled=False,
                urAccepted=-1,
            )
            self.hub.request("PUT", "config", body=config)

    def set_paused(self, device_id: str, paused: bool) -> None:
        with self.lock:
            hub_id, _, folders = self._hub_config()
            if device_id == hub_id or not self._shares(folders, device_id):
                raise ApiProblem(
                    404, "tavern_sync_device_missing", "Sync device not found."
                )
            self.hub.request(
                "PATCH", f"config/devices/{device_id}", body={"paused": paused}
            )

    def remove(self, device_id: str) -> None:
        with self.lock:
            hub_id, config, folders = self._hub_config()
            if device_id == hub_id or not self._shares(folders, device_id):
                return
            config["devices"] = [
                device
                for device in config["devices"]
                if device["deviceID"] != device_id
            ]
            for folder in folders.values():
                folder["devices"] = [
                    peer for peer in folder["devices"] if peer["deviceID"] != device_id
                ]
            self.hub.request("PUT", "config", body=config)

    def scan(self, dataset: DatasetId) -> None:
        with self.lock:
            _, _, folders = self._hub_config()
            if dataset not in folders or folders[dataset]["paused"]:
                raise ApiProblem(
                    409, "tavern_sync_dataset_inactive", "The sync folder is inactive."
                )
            self.hub.request("POST", "db/scan", params={"folder": dataset})


def _audit(request: Request, admin: Admin, action: str, subject: str) -> Response:
    with Session(request.app.state.engine) as database:
        database.add(audit_event(admin.username, f"tavern_sync.{action}", subject))
        database.commit()
    return Response(status_code=204)


@router.get("", operation_id="getTavernSync")
def sync_status(request: Request, _admin: Admin) -> TavernSyncView:
    return request.app.state.tavern_sync.overview()


@router.post(
    "/devices", status_code=204, dependencies=WRITE, operation_id="pairTavernSyncDevice"
)
def sync_pair(request: Request, admin: Admin, body: PairSyncDevice) -> Response:
    request.app.state.tavern_sync.pair(body)
    return _audit(request, admin, "pair", body.device_id)


@router.put(
    "/devices/{device_id}",
    status_code=204,
    dependencies=WRITE,
    operation_id="pauseTavernSyncDevice",
)
def sync_pause(
    request: Request, admin: Admin, device_id: DeviceId, body: SyncDeviceState
) -> Response:
    request.app.state.tavern_sync.set_paused(device_id, body.paused)
    return _audit(request, admin, "pause" if body.paused else "resume", device_id)


@router.delete(
    "/devices/{device_id}",
    status_code=204,
    dependencies=WRITE,
    operation_id="removeTavernSyncDevice",
)
def sync_remove(request: Request, admin: Admin, device_id: DeviceId) -> Response:
    request.app.state.tavern_sync.remove(device_id)
    return _audit(request, admin, "remove", device_id)


@router.post(
    "/datasets/{dataset}/scan",
    status_code=204,
    dependencies=WRITE,
    operation_id="scanTavernSyncDataset",
)
def sync_scan(request: Request, admin: Admin, dataset: DatasetId) -> Response:
    request.app.state.tavern_sync.scan(dataset)
    return _audit(request, admin, "scan", dataset)
