import hashlib
import os
from collections import Counter
from pathlib import Path
from time import time
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus_server.applications import audit_event
from nexus_server.auth import AUTH_ERRORS, Admin, Observe, require_write_header
from nexus_server.db import ModelAsset, RemoteNode

router = APIRouter(prefix="/api/v1/models", responses=AUTH_ERRORS)
WRITE = [Depends(require_write_header)]

ALLOWED_EXTENSIONS = frozenset(
    {".gguf", ".safetensors", ".ckpt", ".pt", ".bin", ".onnx"}
)
MAX_LOCAL_MODELS = 500
FINGERPRINT_MAX_READ = 64 * 1024

ModelCategory = Literal[
    "llm", "checkpoint", "lora", "vae", "embedding", "controlnet", "onnx", "other"
]


def classify_model(ext: str, rel_path: str) -> ModelCategory:
    lower = rel_path.lower()
    if ext == ".gguf":
        return "llm"
    if ext == ".onnx":
        return "onnx"
    if "lora" in lower:
        return "lora"
    if "vae" in lower:
        return "vae"
    if "controlnet" in lower:
        return "controlnet"
    if "embedding" in lower:
        return "embedding"
    if any(token in lower for token in ("checkpoint", "unet", "diffusion")):
        return "checkpoint"
    if any(token in lower for token in ("ollama", "lmstudio", "llm")):
        return "llm"
    return "other"


def _partial_fingerprint(path: Path, size_bytes: int) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        chunk = handle.read(FINGERPRINT_MAX_READ)
        if chunk:
            hasher.update(chunk)
    hasher.update(f":{size_bytes}".encode())
    return hasher.hexdigest()


def _model_roots(dirs: tuple[Path, ...]) -> dict[Path, str]:
    # The label and relative path form the inventory key. Never expose parent paths.
    roots: dict[Path, str] = {}
    labels: set[str] = set()
    for index, raw_dir in enumerate(dirs, start=1):
        try:
            root = raw_dir.resolve()
        except (OSError, RuntimeError, ValueError):
            continue
        if root in roots:
            continue
        base = root.name.strip()[:100] or f"root-{index}"
        label = base
        number = 1
        while label in labels:
            number += 1
            suffix = f" ({number})"
            label = base[: 100 - len(suffix)] + suffix
        roots[root] = label
        labels.add(label)
    return roots


def scan_local_model_dirs(
    dirs: tuple[Path, ...], limit: int = MAX_LOCAL_MODELS
) -> list[dict]:
    items: list[dict] = []
    for resolved_root, label in _model_roots(dirs).items():
        for current_root, dirnames, filenames in os.walk(
            resolved_root, followlinks=False
        ):
            current_path = Path(current_root)
            # os.walk(followlinks=False) can still descend into Windows junctions.
            dirnames[:] = [
                d for d in sorted(dirnames) if not (current_path / d).is_junction()
            ]
            for filename in sorted(filenames):
                if len(items) >= limit:
                    return items
                candidate = current_path / filename
                if candidate.is_symlink():
                    continue
                ext = candidate.suffix.lower()
                if ext not in ALLOWED_EXTENSIONS:
                    continue
                try:
                    resolved = candidate.resolve(strict=True)
                    rel = resolved.relative_to(resolved_root)
                except (OSError, RuntimeError, ValueError):
                    continue
                rel_posix = rel.as_posix()
                if (
                    rel_posix.startswith("/")
                    or "\\" in rel_posix
                    or ".." in rel_posix.split("/")
                    or len(rel_posix) > 500
                    or not rel_posix.isprintable()
                ):
                    continue
                try:
                    stat = resolved.stat()
                    if not os.path.isfile(resolved):
                        continue
                    fp = _partial_fingerprint(resolved, stat.st_size)
                except OSError:
                    continue
                items.append(
                    {
                        "root_label": label,
                        "rel_path": rel_posix,
                        "name": filename[:255],
                        "extension": ext,
                        "category": classify_model(ext, rel_posix),
                        "size_bytes": stat.st_size,
                        "modified_at": max(0, int(stat.st_mtime)),
                        "fingerprint": fp,
                    }
                )
    return items


def sync_local_model_assets(
    engine, dirs: tuple[Path, ...], now: int | None = None
) -> tuple[int, int]:
    stamp = now if now is not None else int(time())
    scanned = scan_local_model_dirs(dirs)
    total_bytes = sum(item["size_bytes"] for item in scanned)
    with Session(engine) as db:
        existing = {
            (row.root_label, row.rel_path): row
            for row in db.scalars(select(ModelAsset).where(ModelAsset.node_id == ""))
        }
        seen_keys: set[tuple[str, str]] = set()
        for item in scanned:
            key = (item["root_label"], item["rel_path"])
            if key in seen_keys:
                continue
            seen_keys.add(key)
            row = existing.get(key)
            if row is None:
                db.add(
                    ModelAsset(
                        id=str(uuid4()),
                        source="local",
                        node_id="",
                        node_name="Control plane host",
                        root_label=item["root_label"],
                        rel_path=item["rel_path"],
                        name=item["name"],
                        extension=item["extension"],
                        category=item["category"],
                        size_bytes=item["size_bytes"],
                        modified_at=item["modified_at"],
                        fingerprint=item["fingerprint"],
                        scanned_at=stamp,
                    )
                )
            else:
                row.name = item["name"]
                row.extension = item["extension"]
                row.category = item["category"]
                row.size_bytes = item["size_bytes"]
                row.modified_at = item["modified_at"]
                row.fingerprint = item["fingerprint"]
                row.scanned_at = stamp
        for key, row in existing.items():
            if key not in seen_keys:
                db.delete(row)
        db.commit()
    return len(scanned), total_bytes


class ModelAssetView(BaseModel):
    id: UUID
    source: Literal["local", "node"]
    node_id: str
    node_name: str
    root_label: str
    rel_path: str
    name: str
    extension: str
    category: str
    size_bytes: int
    modified_at: int
    fingerprint: str
    scanned_at: int
    duplicate_count: int


class NodeStorageSummary(BaseModel):
    node_id: str
    node_name: str
    file_count: int
    total_bytes: int


class CategoryStorageSummary(BaseModel):
    category: str
    file_count: int
    total_bytes: int


class ModelInventoryView(BaseModel):
    configured_local_dirs: list[str]
    total_files: int
    total_bytes: int
    duplicate_groups: int
    duplicate_reclaimable_bytes: int
    by_node: list[NodeStorageSummary]
    by_category: list[CategoryStorageSummary]
    items: list[ModelAssetView]


class ModelRescanResult(BaseModel):
    scanned_files: int
    total_bytes: int
    scanned_at: int


@router.get("/inventory", operation_id="getModelInventory")
def get_inventory(
    request: Request,
    _principal: Observe,
    node_id: Annotated[str | None, Query(max_length=64)] = None,
    category: Annotated[str | None, Query(max_length=32)] = None,
    extension: Annotated[str | None, Query(max_length=24)] = None,
    search: Annotated[str | None, Query(max_length=120)] = None,
    duplicates_only: bool = False,
) -> ModelInventoryView:
    with Session(request.app.state.engine) as db:
        revoked = select(RemoteNode.id).where(RemoteNode.revoked_at.is_not(None))
        all_rows = list(
            db.scalars(
                select(ModelAsset)
                .where(ModelAsset.node_id.not_in(revoked))
                .order_by(ModelAsset.size_bytes.desc(), ModelAsset.name.asc())
            )
        )

    fp_counts = Counter(row.fingerprint for row in all_rows)
    fp_sizes: dict[str, list[int]] = {}
    for row in all_rows:
        fp_sizes.setdefault(row.fingerprint, []).append(row.size_bytes)
    duplicate_groups = sum(1 for count in fp_counts.values() if count > 1)
    reclaimable = sum(
        sum(sizes) - max(sizes) for sizes in fp_sizes.values() if len(sizes) > 1
    )

    by_node_map: dict[str, NodeStorageSummary] = {}
    by_cat_map: dict[str, CategoryStorageSummary] = {}
    for row in all_rows:
        nkey = row.node_id or "local"
        if nkey not in by_node_map:
            by_node_map[nkey] = NodeStorageSummary(
                node_id=nkey,
                node_name=row.node_name,
                file_count=0,
                total_bytes=0,
            )
        by_node_map[nkey].file_count += 1
        by_node_map[nkey].total_bytes += row.size_bytes

        if row.category not in by_cat_map:
            by_cat_map[row.category] = CategoryStorageSummary(
                category=row.category, file_count=0, total_bytes=0
            )
        by_cat_map[row.category].file_count += 1
        by_cat_map[row.category].total_bytes += row.size_bytes

    needle = search.strip().lower() if search else ""
    filtered: list[ModelAssetView] = []
    for row in all_rows:
        nkey = row.node_id or "local"
        if node_id is not None and node_id != "" and nkey != node_id:
            continue
        if category and row.category != category:
            continue
        if extension and row.extension != extension:
            continue
        dup_count = fp_counts[row.fingerprint]
        if duplicates_only and dup_count < 2:
            continue
        if needle:
            hay = f"{row.name} {row.rel_path} {row.node_name} {row.root_label} {row.category} {row.fingerprint}".lower()
            if needle not in hay:
                continue
        filtered.append(
            ModelAssetView(
                id=UUID(row.id),
                source="local" if row.source == "local" else "node",
                node_id=nkey,
                node_name=row.node_name,
                root_label=row.root_label,
                rel_path=row.rel_path,
                name=row.name,
                extension=row.extension,
                category=row.category,
                size_bytes=row.size_bytes,
                modified_at=row.modified_at,
                fingerprint=row.fingerprint,
                scanned_at=row.scanned_at,
                duplicate_count=dup_count,
            )
        )

    local_labels = list(_model_roots(request.app.state.settings.model_dirs).values())
    return ModelInventoryView(
        configured_local_dirs=local_labels,
        total_files=len(all_rows),
        total_bytes=sum(row.size_bytes for row in all_rows),
        duplicate_groups=duplicate_groups,
        duplicate_reclaimable_bytes=reclaimable,
        by_node=sorted(by_node_map.values(), key=lambda x: x.total_bytes, reverse=True),
        by_category=sorted(
            by_cat_map.values(), key=lambda x: x.total_bytes, reverse=True
        ),
        items=filtered,
    )


@router.post("/rescan", operation_id="rescanLocalModels", dependencies=WRITE)
def rescan_local_models(request: Request, admin: Admin) -> ModelRescanResult:
    now = int(time())
    count, total_bytes = sync_local_model_assets(
        request.app.state.engine, request.app.state.settings.model_dirs, now=now
    )
    with Session(request.app.state.engine) as db:
        db.add(audit_event(admin.username, "models.rescan", f"local:{count}"))
        db.commit()
    return ModelRescanResult(
        scanned_files=count, total_bytes=total_bytes, scanned_at=now
    )
