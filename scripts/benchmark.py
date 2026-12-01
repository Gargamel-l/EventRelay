"""Bounded API ingestion benchmark. Measure delivery latency separately via metrics.

Run with the project's Python environment; httpx is a backend dependency.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import statistics
import sys
import time
import uuid
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

ERROR_SAMPLE_LIMIT = 10


def bounded_int(low: int, high: int) -> Callable[[str], int]:
    def parse(value: str) -> int:
        number = int(value)
        if not low <= number <= high:
            raise argparse.ArgumentTypeError(f"must be between {low} and {high}")
        return number

    return parse


def percentile(values: list[float], percentage: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = (len(ordered) - 1) * percentage
    lower = int(index)
    upper = min(lower + 1, len(ordered) - 1)
    return round(ordered[lower] + (ordered[upper] - ordered[lower]) * (index - lower), 3)


async def benchmark(args: argparse.Namespace) -> dict[str, Any]:
    token = args.api_key or args.token
    auth_header = "X-API-Key" if args.api_key else "X-Admin-Token"
    if not token:
        raise ValueError(
            "Set EVENTRELAY_ADMIN_TOKEN or EVENTRELAY_API_KEY, or pass --token/--api-key."
        )
    run_id = str(uuid.uuid4())
    request_latencies_ms: list[float] = []
    status_counts: Counter[str] = Counter()
    error_samples: list[str] = []
    accepted_events = 0
    next_index = 0
    started_at = datetime.now(UTC).isoformat()

    async with httpx.AsyncClient(
        base_url=args.url.rstrip("/"),
        headers={auth_header: token},
        timeout=args.timeout,
        follow_redirects=False,
        limits=httpx.Limits(
            max_connections=args.concurrency, max_keepalive_connections=args.concurrency
        ),
    ) as client:

        async def send_requests() -> None:
            nonlocal accepted_events, next_index
            while next_index < args.count:
                # Claim the next index without yielding to another coroutine.
                index = next_index
                next_index += 1
                request_started = time.perf_counter()
                try:
                    response = await client.post(
                        "/api/v1/events",
                        json={
                            "project_id": args.project_id,
                            "event_type": args.event_type,
                            "idempotency_key": f"bench-{run_id}-{index}",
                            "payload": {
                                "benchmark_run": run_id,
                                "sequence": index,
                                "padding": "x" * args.payload_bytes,
                            },
                        },
                    )
                    status_counts[str(response.status_code)] += 1
                    if response.status_code == 202:
                        accepted_events += 1
                    elif len(error_samples) < ERROR_SAMPLE_LIMIT:
                        error_samples.append(f"request {index}: HTTP {response.status_code}")
                except httpx.HTTPError as error:
                    status_counts["transport_error"] += 1
                    if len(error_samples) < ERROR_SAMPLE_LIMIT:
                        error_samples.append(f"request {index}: {type(error).__name__}")
                finally:
                    request_latencies_ms.append((time.perf_counter() - request_started) * 1000)

        run_started = time.perf_counter()
        await asyncio.gather(*(send_requests() for _ in range(min(args.concurrency, args.count))))
        duration_seconds = time.perf_counter() - run_started

    return {
        "benchmark": "eventrelay-event-ingestion",
        "version": 1,
        "run_id": run_id,
        "started_at": started_at,
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "logical_cpus": os.cpu_count(),
            "client_and_server_same_machine": "unspecified; record deployment and hardware separately",
        },
        "config": {
            "url": args.url,
            "project_id": args.project_id,
            "requests": args.count,
            "concurrency": args.concurrency,
            "payload_padding_bytes": args.payload_bytes,
            "event_type": args.event_type,
        },
        "results": {
            "duration_seconds": round(duration_seconds, 3),
            "accepted_events": accepted_events,
            "accepted_events_per_second": round(accepted_events / duration_seconds, 3),
            "responses": dict(status_counts),
            "request_latency_ms": {
                "mean": round(statistics.mean(request_latencies_ms), 3)
                if request_latencies_ms
                else None,
                "p50": percentile(request_latencies_ms, 0.50),
                "p95": percentile(request_latencies_ms, 0.95),
                "p99": percentile(request_latencies_ms, 0.99),
            },
            "error_samples": error_samples,
        },
        "notes": [
            "Measures API acceptance, not end-to-end webhook completion.",
            "Every request uses a distinct idempotency key.",
            "The current endpoint subscriptions and delivery worker load affect these results.",
            "Record server hardware, transport, worker count and endpoint configuration when comparing runs.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--token", default=os.environ.get("EVENTRELAY_ADMIN_TOKEN"))
    parser.add_argument("--api-key", default=os.environ.get("EVENTRELAY_API_KEY"))
    parser.add_argument("--count", type=bounded_int(1, 100000), default=1000)
    parser.add_argument("--concurrency", type=bounded_int(1, 256), default=20)
    parser.add_argument("--payload-bytes", type=bounded_int(0, 32768), default=128)
    parser.add_argument("--event-type", default="benchmark.created")
    parser.add_argument("--timeout", type=float, default=30)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.timeout <= 0 or args.timeout > 300:
        parser.error("--timeout must be in (0, 300]")
    try:
        report = asyncio.run(benchmark(args))
    except (ValueError, KeyboardInterrupt) as error:
        print(str(error) or "Benchmark interrupted", file=sys.stderr)
        return 2
    report_json = json.dumps(report, indent=2, ensure_ascii=False)
    print(report_json)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report_json + "\n", encoding="utf-8")
    return 0 if report["results"]["accepted_events"] == args.count else 1


if __name__ == "__main__":
    raise SystemExit(main())
