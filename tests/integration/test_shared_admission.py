"""Exercise production application entry points with two processes and a real private store.

Only loopback / Unix sockets are used. All telephony providers are explicitly offline.
Set VOICE_ADMISSION_SERVER to a redis-server or valkey-server binary to require this drill.
"""

from __future__ import annotations

import asyncio
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path

import httpx
import pytest
import redis

from app.core.config import settings
from app.core.security import AuthPrincipal, Role, create_access_token

ROOT = Path(__file__).resolve().parents[2]


@contextmanager
def _process(
    command: list[str], *, env: dict[str, str], fds: tuple[int, ...] = ()
) -> Iterator[subprocess.Popen[bytes]]:
    with subprocess.Popen(  # noqa: S603 - trusted local executables, no shell
        command,
        cwd=ROOT,
        env=env,
        pass_fds=fds,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as process:
        try:
            yield process
        finally:
            process.terminate()
            try:
                process.wait(timeout=6)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)


async def _worker(stack: ExitStack, temp: Path, url: str, secret: str, index: int) -> str:
    env = {
        "PATH": os.defpath,
        "PYTHONPATH": str(ROOT / "backend"),
        "APP_ENV": "production",
        "DEPLOYMENT_TENANT_ID": "north",
        "SECRET_KEY": secret,
        "RATE_LIMIT_BACKEND": "redis",
        "RATE_LIMIT_NAMESPACE": "isolated-test",
        "REDIS_URL": url,
        "RATE_LIMIT_USER_CAPACITY": "2",
        "RATE_LIMIT_GLOBAL_CAPACITY": "5",
        "RATE_LIMIT_USER_REFILL_PER_SEC": "0.001",
        "RATE_LIMIT_GLOBAL_REFILL_PER_SEC": "0.001",
        "DATABASE_URL": f"sqlite+aiosqlite:///{temp / f'worker{index}.db'}",
        "TWILIO_MODE": "offline",
        "LLM_PROVIDER": "offline",
        "TTS_PROVIDER": "offline",
        "STT_PROVIDER": "offline",
        "OTEL_EXPORTER": "none",
        "LOG_LEVEL": "WARNING",
    }
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = f"http://127.0.0.1:{listener.getsockname()[1]}"
        listener.listen()
        fd = listener.fileno()
        process = stack.enter_context(
            _process(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "main:app",
                    "--fd",
                    str(fd),
                    "--no-access-log",
                    "--no-proxy-headers",
                ],
                env=env,
                fds=(fd,),
            )
        )
    async with httpx.AsyncClient(trust_env=False, timeout=1) as client:
        end = time.monotonic() + 20
        while time.monotonic() < end:
            assert process.poll() is None, "local application failed to start"
            try:
                if (await client.get(address + "/healthz")).status_code == 200:
                    return address
            except httpx.TransportError:
                pass
            await asyncio.sleep(0.03)
    raise AssertionError("local application readiness timeout")


async def test_two_workers_share_quotas_and_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    binary = (
        os.environ.get("VOICE_ADMISSION_SERVER")
        or shutil.which("valkey-server")
        or shutil.which("redis-server")
    )
    if not binary:
        pytest.skip("native store unavailable; set VOICE_ADMISSION_SERVER (required in CI)")
    secret = secrets.token_urlsafe(48)
    monkeypatch.setattr(settings, "SECRET_KEY", secret)

    def token(user: str, tenant: str) -> str:
        identity = AuthPrincipal(
            user_id=user, username=user, role=Role.OPERATOR, tenant_id=tenant, auth_method="jwt"
        )
        return create_access_token(identity)

    with tempfile.TemporaryDirectory(prefix="vquota-") as directory, ExitStack() as stack:
        temp = Path(directory)
        # Redis does not accept inherited listeners: select a loopback ephemeral
        # port and verify the actual child acquired it before any load.
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        url = f"redis://127.0.0.1:{port}/0"
        store = stack.enter_context(
            _process(
                [
                    binary,
                    "--bind",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--save",
                    "",
                    "--appendonly",
                    "no",
                    "--dir",
                    directory,
                ],
                env={"PATH": os.defpath},
            )
        )
        inspector: redis.Redis = redis.Redis(
            host="127.0.0.1",
            port=port,
            decode_responses=True,
            socket_connect_timeout=0.5,
            socket_timeout=2,
        )
        for _ in range(200):
            assert store.poll() is None, "private store failed to start"
            try:
                if inspector.ping():
                    break
            except redis.ConnectionError:
                pass
            await asyncio.sleep(0.02)
        stack.callback(inspector.close)
        assert inspector.ping()
        endpoints = [await _worker(stack, temp, url, secret, i) for i in (0, 1)]
        async with httpx.AsyncClient(trust_env=False, timeout=10) as client:

            async def dial(index: int, user: str, tenant: str = "north") -> httpx.Response:
                return await client.post(
                    endpoints[index % len(endpoints)] + "/api/v1/calls/initiate",
                    headers={"Authorization": "Bearer " + token(user, tenant)},
                    json={"phone_number": "+12025550125"},
                )

            burst = await asyncio.gather(*(dial(i, "synthetic-user") for i in range(16)))
            assert [r.status_code for r in burst].count(200) == 2
            assert [r.status_code for r in burst].count(429) == 14
            assert all(r.json()["mode"] == "offline" for r in burst if r.status_code == 200)
            assert all(int(r.headers["retry-after"]) > 0 for r in burst if r.status_code == 429)
            # A freshly started app cannot reset the original principal's allowance.
            endpoints.append(await _worker(stack, temp, url, secret, 2))
            assert (await dial(2, "synthetic-user")).status_code == 429
            # Foreign organization credentials cannot consume quota or access the shared CRM.
            assert (await dial(1, "synthetic-user", "south")).status_code == 403
            assert (await dial(1, "second-north-user")).status_code == 200
            other = await asyncio.gather(*(dial(i, f"other-{i}") for i in range(12)))
            assert [r.status_code for r in other].count(200) == 2
            assert [r.status_code for r in other].count(429) == 10
            keys = list(inspector.scan_iter(match="voice:{isolated-test}:admit:v1:*"))
            assert len(keys) == 5  # global + 4 actors; global denial minted no new keys
            before = {key: inspector.get(key) for key in keys}
            assert all(
                isinstance(ttl := inspector.pttl(key), int)
                and ttl > 0
                and "synthetic-user" not in key
                for key in keys
            )
            assert (await dial(1, "new-denied-user")).status_code == 429
            assert before == {key: inspector.get(key) for key in inspector.scan_iter()}
            # Suspend rather than destroy this disposable local process: state must survive.
            store.send_signal(signal.SIGSTOP)
            try:
                outage = await dial(1, "new-denied-user")
                assert outage.status_code == 503 and outage.json()["dependency"] == "admission"
                assert int(outage.headers["retry-after"]) > 0 and "call_sid" not in outage.json()
                ready = await client.get(endpoints[0] + "/readyz")
                assert (
                    ready.status_code == 503 and not ready.json()["checks"]["admission_store_ready"]
                )
            finally:
                store.send_signal(signal.SIGCONT)
            assert (await dial(1, "new-denied-user")).status_code == 429  # retained quotas
