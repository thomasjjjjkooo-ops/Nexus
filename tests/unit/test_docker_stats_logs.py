import httpx2 as httpx
import pytest

from nexus_server.adapters.docker import DockerAdapter, parse_container_stats
from nexus_server.adapters.external import HttpProbe
from nexus_server.problem import ApiProblem

CID = "a" * 64


def _frame(stream: int, text: str) -> bytes:
    raw = text.encode("utf-8")
    return bytes([stream, 0, 0, 0]) + len(raw).to_bytes(4, "big") + raw


def test_container_stats_preserve_idle_values_and_use_cgroup_cache_keys():
    for fields, expected in (
        ({"total_inactive_file": 30, "inactive_file": 10, "cache": 60}, 70),
        ({"inactive_file": 0, "cache": 60}, 100),
        ({"cache": 60}, 40),
    ):
        stats = parse_container_stats(
            {
                "cpu_stats": {"cpu_usage": {"total_usage": 2}, "system_cpu_usage": 100},
                "precpu_stats": {
                    "cpu_usage": {"total_usage": 2},
                    "system_cpu_usage": 50,
                },
                "memory_stats": {"usage": 100, "stats": fields},
            }
        )
        assert stats.cpu_percent == 0
        assert stats.memory_used == expected


def test_parse_container_stats_computes_cpu_memory_network_blkio_pids() -> None:
    payload = {
        "cpu_stats": {
            "cpu_usage": {"total_usage": 300_000_000},
            "system_cpu_usage": 1_000_000_000,
            "online_cpus": 4,
        },
        "precpu_stats": {
            "cpu_usage": {"total_usage": 100_000_000},
            "system_cpu_usage": 500_000_000,
        },
        "memory_stats": {
            "usage": 524_288_000,
            "limit": 1_000_000_000,
            "stats": {"inactive_file": 24_288_000},
        },
        "networks": {
            "eth0": {"rx_bytes": 1000, "tx_bytes": 2500},
            "eth1": {"rx_bytes": 500, "tx_bytes": 500},
        },
        "blkio_stats": {
            "io_service_bytes_recursive": [
                {"op": "Read", "value": 4096},
                {"op": "Write", "value": 8192},
            ]
        },
        "pids_stats": {"current": 19},
    }
    stats = parse_container_stats(payload)
    assert stats.cpu_percent == 160.0
    assert stats.memory_used == 500_000_000
    assert stats.memory_limit == 1_000_000_000
    assert stats.memory_percent == 50.0
    assert stats.network_rx_bytes == 1500
    assert stats.network_tx_bytes == 3000
    assert stats.block_read_bytes == 4096
    assert stats.block_write_bytes == 8192
    assert stats.pids == 19


def test_docker_adapter_stats_and_stream_logs() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == f"/containers/{CID}/json":
            return httpx.Response(
                200,
                json={
                    "Id": CID,
                    "Config": {"Labels": {"io.nexus.managed": "true"}, "Tty": False},
                    "HostConfig": {"LogConfig": {"Type": "json-file"}},
                    "State": {"Status": "running"},
                },
            )
        if request.url.path == f"/containers/{CID}/stats":
            return httpx.Response(
                200,
                json={
                    "cpu_stats": {
                        "cpu_usage": {"total_usage": 150},
                        "system_cpu_usage": 1000,
                        "online_cpus": 2,
                    },
                    "precpu_stats": {
                        "cpu_usage": {"total_usage": 100},
                        "system_cpu_usage": 500,
                    },
                    "memory_stats": {"usage": 2048, "limit": 4096, "stats": {}},
                    "pids_stats": {"current": 4},
                },
            )
        if request.url.path == f"/containers/{CID}/logs":
            stream = _frame(1, "2026-12-06T00:00:01Z boot ok\n") + _frame(
                2, "2026-12-06T00:00:02Z warn: slow disk\n"
            )
            return httpx.Response(200, content=stream)
        return httpx.Response(404)

    adapter = DockerAdapter(
        httpx.Client(transport=httpx.MockTransport(handler), base_url="http://docker"),
        HttpProbe(httpx.Client(), frozenset()),
    )
    stats = adapter.stats(CID)
    assert stats.cpu_percent == 20.0
    assert stats.memory_used == 2048
    assert stats.memory_percent == 50.0
    assert stats.pids == 4

    lines = list(adapter.stream_logs(CID, tail=10, max_seconds=5))
    assert lines == [
        "2026-12-06T00:00:01Z boot ok",
        "2026-12-06T00:00:02Z warn: slow disk",
    ]


def test_docker_adapter_stats_returns_empty_for_stopped_and_blocks_unmanaged() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == f"/containers/{CID}/json":
            return httpx.Response(
                200,
                json={
                    "Id": CID,
                    "Config": {"Labels": {"io.nexus.managed": "true"}, "Tty": True},
                    "HostConfig": {"LogConfig": {"Type": "none"}},
                    "State": {"Status": "exited"},
                },
            )
        return httpx.Response(404)

    adapter = DockerAdapter(
        httpx.Client(transport=httpx.MockTransport(handler), base_url="http://docker"),
        HttpProbe(httpx.Client(), frozenset()),
    )
    assert adapter.stats(CID).cpu_percent is None
    with pytest.raises(ApiProblem) as exc:
        list(adapter.stream_logs(CID))
    assert exc.value.code == "logs_unavailable"
