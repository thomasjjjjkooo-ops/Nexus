from time import time
from types import SimpleNamespace

from httpx2 import AsyncClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_nodes import settings  # noqa: F401 - fixture

from nexus_server.compute_policy import JobInput
from nexus_server.compute_scheduler import ComputeScheduler
from nexus_server.db import ComputeJob, ComputeModel, GpuDevice, RemoteNode


def spec(**options):
    return JobInput.model_validate(
        {
            "task_type": "llm_inference",
            "compute": "cpu",
            "model": "test-model",
            "inputs": ["example"],
            "estimated_memory_mib": 100,
            **options,
        }
    )


def scheduler(engine):
    return ComputeScheduler(
        engine, SimpleNamespace(allowed=frozenset()), None, AsyncClient()
    )


def test_priority_keeps_one_lease_and_restart_does_not_repeat_an_uncertain_job(
    settings,  # noqa: F811 - pytest fixture
    monkeypatch,
):
    from nexus_server.db import build_engine

    monkeypatch.setenv(
        "NEXUS_GPU_EXECUTORS",
        '[{"id":"cpu-test","kind":"llama","compute":"cpu",'
        '"base_url":"http://fixture:8080","cpu_memory_mib":256,"models":[{"name":"test-model"}]}]',
    )
    engine = build_engine(settings.database_url)
    manager = scheduler(engine)
    try:
        low = manager.submit(spec(priority="low"), "test")
        high = manager.submit(spec(priority="high"), "test")
        blocked = manager.submit(spec(estimated_memory_mib=300), "test")
        (launched,) = manager.queue_tick()
        assert launched[0] == high.id
        with Session(engine) as db:
            assert db.get(ComputeJob, low.id).message == "resource_busy"
            assert db.get(ComputeJob, blocked.id).message == "insufficient_memory"
        manager.init_running()
        with Session(engine) as db:
            row = db.get(ComputeJob, high.id)
            assert row.state == "interrupted" and row.executor_lock == "cpu-test"
        assert manager.queue_tick() == []
        manager.release(high.id)
        (resumed,) = manager.queue_tick()
        assert resumed[0] == low.id
        assert manager.cancel(blocked.id, "test").state == "canceled"
    finally:
        engine.dispose()


def test_cuda_missing_or_stale_sample_never_satisfies_a_memory_request(
    settings,  # noqa: F811 - pytest fixture
    monkeypatch,
):
    from nexus_server.db import build_engine

    identity = "a" * 64
    monkeypatch.setenv(
        "NEXUS_GPU_EXECUTORS",
        '[{"id":"cuda-test","kind":"llama","compute":"cuda",'
        f'"base_url":"http://fixture:8080","node_id":"{identity}","device_id":"GPU-test",'
        '"models":[{"name":"test-model"}]}]',
    )
    engine = build_engine(settings.database_url)
    manager = scheduler(engine)
    now = int(time())
    try:
        job = manager.submit(spec(compute="cuda", estimated_memory_mib=1000), "test")
        with Session(engine) as db:
            assert (
                manager.available(
                    db, manager.executors["cuda-test"], spec(compute="cuda"), now
                )
                == "node_offline"
            )
            node = RemoteNode(
                id=identity,
                public_key="b" * 43,
                name="CUDA fixture",
                tags=[],
                grants=[],
                registered_at=now,
                last_seen=now,
                report={"gpus": [{"id": "GPU-test", "sampled_at": now}]},
            )
            db.add(node)
            db.flush()
            db.add(
                GpuDevice(
                    node_id=identity,
                    identity="GPU-test",
                    sampled_at=now,
                    metrics={"backend": "cuda", "free_mib": 512},
                )
            )
            db.commit()
        assert manager.queue_tick() == []
        with Session(engine) as db:
            assert db.get(ComputeJob, job.id).message == "insufficient_memory"
            device = db.get(GpuDevice, (identity, "GPU-test"))
            device.sampled_at = now - 60
            assert (
                manager.available(
                    db, manager.executors["cuda-test"], spec(compute="cuda"), now
                )
                == "gpu_unavailable"
            )
            device.sampled_at = now
            device.metrics = {"backend": "cuda", "free_mib": 2048}
            db.commit()
        (launched,) = manager.queue_tick()
        assert launched[0] == job.id
    finally:
        engine.dispose()


def test_memory_pressure_queues_unload_for_idle_owned_model_before_timeout(
    settings,  # noqa: F811 - pytest fixture
    monkeypatch,
):
    from nexus_server.db import build_engine

    identity = "c" * 64
    monkeypatch.setenv(
        "NEXUS_GPU_EXECUTORS",
        '[{"id":"cuda-test","kind":"llama","compute":"cuda",'
        f'"base_url":"http://fixture:8080","node_id":"{identity}","device_id":"GPU-test",'
        '"models":[{"name":"model-a","idle_seconds":600},{"name":"model-b","idle_seconds":600}]}]',
    )
    engine = build_engine(settings.database_url)
    manager = scheduler(engine)
    now = int(time())
    try:
        with Session(engine) as db:
            node = RemoteNode(
                id=identity,
                public_key="d" * 43,
                name="CUDA fixture",
                tags=[],
                grants=[],
                registered_at=now,
                last_seen=now,
                report={"gpus": [{"id": "GPU-test", "sampled_at": now}]},
            )
            db.add(node)
            db.flush()
            db.add(
                GpuDevice(
                    node_id=identity,
                    identity="GPU-test",
                    sampled_at=now,
                    metrics={"backend": "cuda", "free_mib": 512},
                )
            )
            db.add(
                ComputeModel(
                    executor_id="cuda-test",
                    name="model-a",
                    owned=True,
                    observed_state="loaded",
                    last_used_at=now,
                )
            )
            db.commit()

        # Blocked job requesting the same model must not trigger a self-defeating unload.
        same = manager.submit(
            spec(compute="cuda", model="model-a", estimated_memory_mib=2048), "test"
        )
        assert manager.queue_tick() == []
        manager.idle_models()
        with Session(engine) as db:
            unloads = db.scalars(
                select(ComputeJob).where(ComputeJob.task_type == "model_unload")
            ).all()
            assert unloads == []
        manager.cancel(same.id, "test")

        # Blocked job requesting a different model on the same GPU triggers a high-priority unload.
        waiting = manager.submit(
            spec(compute="cuda", model="model-b", estimated_memory_mib=2048), "test"
        )
        assert manager.queue_tick() == []
        manager.idle_models()
        manager.idle_models()  # Idempotent: does not queue duplicate unloads.
        with Session(engine) as db:
            assert db.get(ComputeJob, waiting.id).message == "insufficient_memory"
            unloads = db.scalars(
                select(ComputeJob).where(ComputeJob.task_type == "model_unload")
            ).all()
            assert len(unloads) == 1
            assert unloads[0].spec["model"] == "model-a"
            assert unloads[0].priority == 2
        (launched,) = manager.queue_tick()
        assert (
            launched[2].task_type == "model_unload" and launched[2].model == "model-a"
        )
    finally:
        engine.dispose()
