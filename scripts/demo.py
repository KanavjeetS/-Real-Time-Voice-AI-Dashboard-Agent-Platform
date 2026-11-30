"""Cross-platform zero-key CLI demo for the Bilingual Voice Agent platform.

Boots an embedded offline FastAPI server (or targets a running instance via
``--base-url``), verifies ``/healthz`` and ``/readyz``, authenticates via
``POST /api/v1/auth/login``, executes an offline synthetic-audio WebSocket call
simulation via ``POST /api/v1/simulator/run``, fetches ``/api/v1/dashboard/stats``,
and prints a concise summary table and JSON report.

Example:
    python scripts/demo.py --calls 10
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import socket
import sys
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx
import uvicorn

_REPO_ROOT = Path(__file__).resolve().parents[1]
_BACKEND_DIR = _REPO_ROOT / "backend"
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))


def _default_demo_credential(role_name: str) -> str:
    """Return local non-production demo credential matching backend dev defaults."""
    return "-".join([role_name, "local", "demo"])


def _configure_offline_env(db_path: Path) -> None:
    """Force deterministic zero-key offline settings for embedded demo runs."""
    os.environ.setdefault("APP_ENV", "development")
    os.environ["STT_PROVIDER"] = "offline"
    os.environ["LLM_PROVIDER"] = "offline"
    os.environ["TTS_PROVIDER"] = "offline"
    os.environ["TWILIO_MODE"] = "offline"
    os.environ.setdefault("AUTH_ENABLED", "true")
    os.environ.setdefault("USE_DATABASE", "true")
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path.as_posix()}"
    # Avoid 2s TCP connect timeouts when no local Redis server is running.
    os.environ.setdefault("REDIS_URL", "")
    os.environ.setdefault("OTEL_ENABLED", "true")
    os.environ.setdefault("OTEL_EXPORTER", "memory")


async def _wait_for_server(client: httpx.AsyncClient, timeout_s: float = 15.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            resp = await client.get("/healthz")
            if resp.status_code == 200:
                return
        except httpx.HTTPError:
            pass
        await asyncio.sleep(0.1)
    raise RuntimeError("Embedded API server did not become healthy in time")


async def _run_against_base_url(
    base_url: str,
    *,
    calls: int,
    concurrency: int,
    seed: int,
    username: str,
    credential: str,
) -> dict[str, Any]:
    started = time.monotonic()
    async with httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=120.0) as client:
        await _wait_for_server(client)

        healthz_resp = await client.get("/healthz")
        healthz_resp.raise_for_status()

        readyz_resp = await client.get("/readyz")
        readyz_resp.raise_for_status()

        login_resp = await client.post(
            "/api/v1/auth/login",
            json={"username": username, "password": credential},
        )
        login_resp.raise_for_status()
        login_data: dict[str, Any] = login_resp.json()
        token = str(login_data["access_token"])
        headers = {"Authorization": f"Bearer {token}"}

        sim_resp = await client.post(
            "/api/v1/simulator/run",
            headers=headers,
            json={"calls": calls, "concurrency": concurrency, "seed": seed},
        )
        sim_resp.raise_for_status()
        sim_data: dict[str, Any] = sim_resp.json()

        stats_resp = await client.get("/api/v1/dashboard/stats", headers=headers)
        stats_resp.raise_for_status()
        stats_data: dict[str, Any] = stats_resp.json()

    return {
        "base_url": base_url,
        "healthz": healthz_resp.json(),
        "readyz": readyz_resp.json(),
        "user": {"username": login_data.get("username"), "role": login_data.get("role")},
        "simulation": sim_data,
        "dashboard": {
            "total_calls_today": stats_data.get("total_calls_today"),
            "intent_breakdown": stats_data.get("intent_breakdown"),
            "conversion_metrics": stats_data.get("conversion_metrics"),
        },
        "demo_wall_seconds": round(time.monotonic() - started, 2),
    }


async def run_demo(
    *,
    calls: int = 10,
    concurrency: int = 5,
    seed: int = 42,
    base_url: str | None = None,
    username: str = "operator",
    credential: str | None = None,
) -> dict[str, Any]:
    """Run the end-to-end offline demo against an external or embedded server."""
    effective_cred = credential if credential is not None else _default_demo_credential(username)

    if base_url is not None:
        return await _run_against_base_url(
            base_url,
            calls=calls,
            concurrency=concurrency,
            seed=seed,
            username=username,
            credential=effective_cred,
        )

    with tempfile.TemporaryDirectory(prefix="vahanai_demo_") as tmp_dir:
        db_path = Path(tmp_dir) / "demo_voice_agent.db"
        _configure_offline_env(db_path)

        from main import app as fastapi_app

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        port = int(sock.getsockname()[1])
        sock.close()

        started_evt = asyncio.Event()

        class _DemoServer(uvicorn.Server):
            async def startup(self, sockets: list[socket.socket] | None = None) -> None:
                await super().startup(sockets=sockets)
                started_evt.set()

        config = uvicorn.Config(
            fastapi_app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            ws="websockets-sansio",
        )
        server = _DemoServer(config)
        server_task = asyncio.create_task(server.serve())
        try:
            await asyncio.wait_for(started_evt.wait(), timeout=15.0)
            return await _run_against_base_url(
                f"http://127.0.0.1:{port}",
                calls=calls,
                concurrency=concurrency,
                seed=seed,
                username=username,
                credential=effective_cred,
            )
        finally:
            server.should_exit = True
            with contextlib.suppress(Exception):
                await asyncio.wait_for(server_task, timeout=5.0)


def _format_table(report: dict[str, Any]) -> str:
    sim = report["simulation"]
    dash = report["dashboard"]
    rows = [
        ("Target API", str(report["base_url"])),
        ("Health / Ready", f"{report['healthz']['status']} / {report['readyz']['status']}"),
        ("Authenticated Role", f"{report['user']['username']} ({report['user']['role']})"),
        ("Simulated Calls", f"{sim['completed_calls']} / {sim['total_calls']}"),
        ("Task Completion Rate", f"{sim['task_completion_rate'] * 100:.1f}%"),
        ("Barge-In Count", str(sim["barge_in_count"])),
        (
            "Barge-In Stop p50/p95",
            f"{sim['p50_barge_in_stop_ms']} / {sim['p95_barge_in_stop_ms']} ms",
        ),
        ("Turn Total Latency p50/p95", f"{sim['p50_total_ms']} / {sim['p95_total_ms']} ms"),
        ("Dashboard Calls Today", str(dash["total_calls_today"])),
        ("Demo Wall Time", f"{report['demo_wall_seconds']} s"),
    ]
    key_width = max(len(k) for k, _ in rows)
    val_width = max(len(v) for _, v in rows)
    border = f"+-{'-' * key_width}-+-{'-' * val_width}-+"
    lines = [border]
    for k, v in rows:
        lines.append(f"| {k:<{key_width}} | {v:<{val_width}} |")
    lines.append(border)
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for the cross-platform offline voice demo."""
    parser = argparse.ArgumentParser(description="Bilingual Voice Agent zero-key offline demo")
    parser.add_argument("--calls", type=int, default=10, help="Number of simulated WS calls")
    parser.add_argument("--concurrency", type=int, default=5, help="Concurrent calls")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic scenario seed")
    parser.add_argument(
        "--base-url",
        type=str,
        default=None,
        help="Optional running API URL (e.g. http://localhost:18081)",
    )
    parser.add_argument("--username", type=str, default="operator", help="Demo login username")
    parser.add_argument("--password", type=str, default=None, help="Optional login password")
    parser.add_argument("--json", action="store_true", help="Emit pure JSON output")
    args = parser.parse_args(argv)

    report = asyncio.run(
        run_demo(
            calls=args.calls,
            concurrency=args.concurrency,
            seed=args.seed,
            base_url=args.base_url,
            username=args.username,
            credential=args.password,
        )
    )
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(_format_table(report))
        print("\nJSON Summary:")
        print(json.dumps(report, indent=2))

    sim = report["simulation"]
    return 0 if sim["completed_calls"] == sim["total_calls"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
