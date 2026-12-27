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
from tests.consent_fixture import approve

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


async def _worker(
    stack: ExitStack, temp: Path, url: str, secret: str, verifier: str, index: int
) -> str:
    env = {
        "PATH": os.defpath,
        "PYTHONPATH": str(ROOT / "backend"),
        "APP_ENV": "production",
        "DEPLOYMENT_TENANT_ID": "north",
        "SECRET_KEY": secret,
        "CONTACT_VERIFIER_KEY": verifier,
        "RATE_LIMIT_BACKEND": "redis",
        "RATE_LIMIT_NAMESPACE": "isolated-test",
        "REDIS_URL": url,
        "RATE_LIMIT_USER_CAPACITY": "2",
        "RATE_LIMIT_GLOBAL_CAPACITY": "5",
        "RATE_LIMIT_USER_REFILL_PER_SEC": "0.001",
        "RATE_LIMIT_GLOBAL_REFILL_PER_SEC": "0.001",
        "DATABASE_URL": f"sqlite+aiosqlite:///{temp / 'shared.db'}",
        "TWILIO_MODE": "offline",
        "LLM_PROVIDER": "offline",
        "TTS_PROVIDER": "offline",
        "STT_PROVIDER": "offline",
        "OTEL_EXPORTER": "none",
        "LOG_LEVEL": "WARNING",
        "VOICE_TEST_WORKER_INDEX": str(index),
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
    verifier = secrets.token_urlsafe(48)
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
                    "yes",
                    "--appendfsync",
                    "always",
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
        endpoints = [await _worker(stack, temp, url, secret, verifier, i) for i in (0, 1)]
        async with httpx.AsyncClient(trust_env=False, timeout=10) as client:
            # Every quota request has a separately approved, unique synthetic target.
            # This retains the admission test while forcing the actual dial gate.
            permits = {
                i: await approve(
                    client, verifier, f"+120255501{i:02d}", deployment="north", base=endpoints[0]
                )
                for i in range(33)
            }

            async def dial(index: int, user: str, tenant: str = "north") -> httpx.Response:
                return await client.post(
                    endpoints[index % len(endpoints)] + "/api/v1/calls/initiate",
                    headers={"Authorization": "Bearer " + token(user, tenant)},
                    json={
                        "phone_number": f"+120255501{index:02d}",
                        "permission_id": permits[index],
                    },
                )

            burst = await asyncio.gather(*(dial(i, "synthetic-user") for i in range(16)))
            assert [r.status_code for r in burst].count(200) == 2
            assert [r.status_code for r in burst].count(429) == 14
            assert all(r.json()["mode"] == "offline" for r in burst if r.status_code == 200)
            assert all(int(r.headers["retry-after"]) > 0 for r in burst if r.status_code == 429)
            # A freshly started app cannot reset the original principal's allowance.
            endpoints.append(await _worker(stack, temp, url, secret, verifier, 2))
            assert (await dial(2, "synthetic-user")).status_code == 429
            # Foreign organization credentials cannot consume quota or access the shared CRM.
            assert (await dial(31, "synthetic-user", "south")).status_code == 403
            assert (await dial(16, "second-north-user")).status_code == 200
            other = await asyncio.gather(*(dial(i, f"other-{i}") for i in range(17, 29)))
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
            assert (await dial(30, "new-denied-user")).status_code == 429
            assert before == {key: inspector.get(key) for key in inspector.scan_iter()}
            # Suspend rather than destroy this disposable local process: state must survive.
            store.send_signal(signal.SIGSTOP)
            try:
                outage = await dial(32, "new-denied-user")
                assert outage.status_code == 503 and outage.json()["dependency"] == "admission"
                assert int(outage.headers["retry-after"]) > 0 and "call_sid" not in outage.json()
                ready = await client.get(endpoints[0] + "/readyz")
                assert (
                    ready.status_code == 503 and not ready.json()["checks"]["admission_store_ready"]
                )
            finally:
                store.send_signal(signal.SIGCONT)
            assert (await dial(30, "new-denied-user")).status_code == 429  # retained quotas
            # Actual process stop/restart, same private AOF and port. No live service.
            store.terminate()
            await asyncio.to_thread(store.wait, 6)
            replacement = stack.enter_context(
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
                        "yes",
                        "--appendfsync",
                        "always",
                        "--dir",
                        directory,
                    ],
                    env={"PATH": os.defpath},
                )
            )
            for _ in range(200):
                assert replacement.poll() is None
                try:
                    if inspector.ping():
                        break
                except redis.ConnectionError:
                    pass
                await asyncio.sleep(0.02)
            assert inspector.ping()
            assert before == {key: inspector.get(key) for key in inspector.scan_iter()}
            assert (await dial(30, "new-denied-user")).status_code == 429


async def test_two_worker_same_grant_and_db_restart(monkeypatch: pytest.MonkeyPatch) -> None:
    binary = (
        os.environ.get("VOICE_ADMISSION_SERVER")
        or shutil.which("valkey-server")
        or shutil.which("redis-server")
    )
    if not binary:
        pytest.skip("native store unavailable; set VOICE_ADMISSION_SERVER (required in CI)")
    secret, verifier = secrets.token_urlsafe(48), secrets.token_urlsafe(48)
    monkeypatch.setattr(settings, "SECRET_KEY", secret)
    with tempfile.TemporaryDirectory(prefix="vconsent-") as directory, ExitStack() as stack:
        temp = Path(directory)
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
            host="127.0.0.1", port=port, decode_responses=True, socket_connect_timeout=0.5
        )
        stack.callback(inspector.close)
        for _ in range(200):
            assert store.poll() is None
            try:
                if inspector.ping():
                    break
            except redis.ConnectionError:
                pass
            await asyncio.sleep(0.02)
        assert inspector.ping()
        endpoints = [await _worker(stack, temp, url, secret, verifier, i) for i in (0, 1)]
        phone = "+12025550182"
        async with httpx.AsyncClient(trust_env=False, timeout=15) as client:
            grant1 = await approve(client, verifier, phone, deployment="north", base=endpoints[0])
            grant2 = await approve(client, verifier, phone, deployment="north", base=endpoints[1])

            async def dial(index: int, grant: str) -> httpx.Response:
                actor = AuthPrincipal(
                    f"operator-{index}", f"operator-{index}", Role.OPERATOR, "north"
                )
                return await client.post(
                    endpoints[index % 2] + "/api/v1/calls/initiate",
                    headers={"Authorization": "Bearer " + create_access_token(actor)},
                    json={"phone_number": phone, "permission_id": grant},
                )

            replies = await asyncio.gather(
                dial(0, grant1), dial(1, grant1), dial(2, grant2), dial(3, grant2)
            )
            assert sorted(r.status_code for r in replies) == [200, 409, 409, 409]
            winner = next(r.json()["call_sid"] for r in replies if r.status_code == 200)
            # Fresh third process reads the same persistent ledger and cannot re-use either grant.
            new = await _worker(stack, temp, url, secret, verifier, 2)
            actor = AuthPrincipal("fresh-worker", "fresh-worker", Role.OPERATOR, "north")
            response = await client.post(
                new + "/api/v1/calls/initiate",
                headers={"Authorization": "Bearer " + create_access_token(actor)},
                json={"phone_number": phone, "permission_id": grant1},
            )
            assert response.status_code == 409
            admin = AuthPrincipal("audit", "audit", Role.ADMIN, "north")
            for permit in (grant1, grant2):
                audited = await client.get(
                    new + "/api/v1/contact-permissions/" + permit,
                    headers={"Authorization": "Bearer " + create_access_token(admin)},
                )
                assert audited.status_code == 200
                audit = audited.json()
                if audit["consumed_at"] is not None:
                    assert audit["call_sid"] == winner
                else:
                    assert audit["call_sid"] is None
