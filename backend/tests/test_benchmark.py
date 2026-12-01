import argparse
import asyncio
import importlib.util
import json
import sys
from functools import partial
from pathlib import Path

import httpx
import pytest

pytestmark = pytest.mark.anyio


@pytest.fixture
def benchmark_module():
    path = Path(__file__).resolve().parents[2] / "scripts" / "benchmark.py"
    spec = importlib.util.spec_from_file_location("eventrelay_benchmark", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def benchmark_args():
    return argparse.Namespace(
        url="http://relay.test/",
        project_id="test-project",
        token="benchmark-admin-token",
        api_key=None,
        count=9,
        concurrency=3,
        payload_bytes=8,
        event_type="benchmark.created",
        timeout=1,
    )


@pytest.mark.parametrize("use_api_key", [False, True])
async def test_benchmark_bounds_concurrency_and_sends_distinct_events(
    benchmark_module,
    benchmark_args,
    monkeypatch,
    use_api_key,
):
    if use_api_key:
        benchmark_args.api_key = "benchmark-project-key"
    requests = []
    active = 0
    peak_active = 0

    async def receive(request):
        nonlocal active, peak_active
        requests.append(request)
        active += 1
        peak_active = max(peak_active, active)
        await asyncio.sleep(0)
        active -= 1
        return httpx.Response(202)

    client_factory = partial(httpx.AsyncClient, transport=httpx.MockTransport(receive))
    monkeypatch.setattr(benchmark_module.httpx, "AsyncClient", client_factory)
    report = await benchmark_module.benchmark(benchmark_args)

    assert peak_active == benchmark_args.concurrency
    assert len(requests) == benchmark_args.count
    bodies = [json.loads(request.content) for request in requests]
    assert sorted(body["payload"]["sequence"] for body in bodies) == list(
        range(benchmark_args.count)
    )
    assert {body["idempotency_key"] for body in bodies} == {
        f"bench-{report['run_id']}-{index}" for index in range(benchmark_args.count)
    }
    assert all(body["payload"]["padding"] == "x" * benchmark_args.payload_bytes for body in bodies)
    assert all(body["project_id"] == benchmark_args.project_id for body in bodies)
    assert all(body["event_type"] == benchmark_args.event_type for body in bodies)
    assert all(str(request.url) == "http://relay.test/api/v1/events" for request in requests)
    for request in requests:
        if use_api_key:
            assert request.headers["X-API-Key"] == benchmark_args.api_key
            assert "X-Admin-Token" not in request.headers
        else:
            assert request.headers["X-Admin-Token"] == benchmark_args.token
            assert "X-API-Key" not in request.headers
    assert report["results"]["accepted_events"] == benchmark_args.count
    assert report["results"]["responses"] == {"202": benchmark_args.count}
    assert report["results"]["error_samples"] == []
    latency = report["results"]["request_latency_ms"]
    assert 0 <= latency["p50"] <= latency["p95"] <= latency["p99"]
    rendered = json.dumps(report)
    assert benchmark_args.token not in rendered
    if use_api_key:
        assert benchmark_args.api_key not in rendered


async def test_benchmark_counts_failures_and_limits_error_samples(
    benchmark_module,
    benchmark_args,
    monkeypatch,
):
    benchmark_args.count = 24

    def receive(request):
        sequence = json.loads(request.content)["payload"]["sequence"]
        if sequence % 3 == 0:
            return httpx.Response(202)
        if sequence % 3 == 1:
            return httpx.Response(503, text="sensitive receiver response")
        raise httpx.ConnectError("sensitive connection details", request=request)

    client_factory = partial(httpx.AsyncClient, transport=httpx.MockTransport(receive))
    monkeypatch.setattr(benchmark_module.httpx, "AsyncClient", client_factory)
    report = await benchmark_module.benchmark(benchmark_args)

    assert report["results"]["accepted_events"] == 8
    assert report["results"]["responses"] == {"202": 8, "503": 8, "transport_error": 8}
    assert len(report["results"]["error_samples"]) == 10
    assert any("HTTP 503" in sample for sample in report["results"]["error_samples"])
    assert any("ConnectError" in sample for sample in report["results"]["error_samples"])
    assert "sensitive" not in json.dumps(report)
    assert report["results"]["request_latency_ms"]["mean"] is not None


@pytest.mark.parametrize(
    "values, percentage, expected",
    [
        ([], 0.5, None),
        ([17.0], 0.95, 17.0),
        ([30.0, 0.0, 20.0, 10.0], 0.5, 15.0),
        ([30.0, 0.0, 20.0, 10.0], 0.95, 28.5),
    ],
)
def test_percentile_interpolates_between_measurements(
    benchmark_module, values, percentage, expected
):
    original = values.copy()
    assert benchmark_module.percentile(values, percentage) == expected
    assert values == original


@pytest.mark.parametrize("accepted, exit_code", [(3, 0), (2, 1)])
def test_benchmark_cli_writes_the_report_and_returns_the_result(
    benchmark_module,
    monkeypatch,
    tmp_path,
    capsys,
    accepted,
    exit_code,
):
    report = {"results": {"accepted_events": accepted}}
    output = tmp_path / "reports" / "benchmark.json"

    async def run(args):
        assert args.project_id == "test-project" and args.count == 3
        return report

    monkeypatch.setattr(benchmark_module, "benchmark", run)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "benchmark.py",
            "--project-id",
            "test-project",
            "--count",
            "3",
            "--output",
            str(output),
        ],
    )

    assert benchmark_module.main() == exit_code
    assert json.loads(capsys.readouterr().out) == report
    assert json.loads(output.read_text(encoding="utf-8")) == report
