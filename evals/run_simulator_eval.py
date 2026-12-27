"""Offline WebSocket Simulator Evaluation Suite (Suite B — ``simulator-calls-v1``).

Executes genuine multi-turn audio calls over ``WS /api/v1/ws/twilio`` against an
embedded in-process FastAPI/Uvicorn server using ``simulator.audio_codec`` 8 kHz G.711
mu-law speech frames and the real ``ConversationOrchestrator`` + ``OfflineSTT/LLM/TTS``
pipeline.

Compares 3 baselines/systems + 1 ablation across 5 seeds x 50 calls (250 runs/system):
  - ``B0_no_state_guidance``: Pre-upgrade rules (``sys_v0``), no state guidance/slots/DNC/barge-in
  - ``B1_keyword_bot``: Keyword rules (``offline_intent``), no calibration, slot confirmation,
    or barge-in
  - ``A0_no_barge_in_ablation``: Upgraded orchestrator with barge-in & objection memory disabled
  - ``S0_fde_upgraded``: Full FDE-upgraded system (calibrated model, state machine, slots, DNC,
    150ms barge-in)

Usage:
    uv run python evals/run_simulator_eval.py            # full 5 seeds x 50 calls per system
    uv run python evals/run_simulator_eval.py --smoke    # fast CI subset (1 seed x 10 calls)
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import hashlib
import json
import random
import re
import socket
import sys
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypedDict, cast

import uvicorn
import websockets

ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT / "backend"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from simulator.audio_codec import encode_speech_mulaw, generate_silence_mulaw  # noqa: E402

SCRIPTS_FILE = ROOT / "evals" / "data" / "simulator_scripts.jsonl"
RESULTS_DIR = ROOT / "evals" / "results"
RESULTS_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_SEEDS: tuple[int, ...] = (42, 101, 202, 303, 404)
BOOTSTRAP_RESAMPLES = 1000
MULAW_CHUNK_BYTES = 160
BARGE_IN_LIMIT_MS = 300.0
SYSTEM_IDS: tuple[str, ...] = (
    "B0_no_state_guidance",
    "B1_keyword_bot",
    "A0_no_barge_in_ablation",
    "S0_fde_upgraded",
)


class ScenarioRecord(TypedDict):
    """Typed structure of one line in ``simulator_scripts.jsonl``."""

    id: str
    scenario: str
    language: str
    phone: str
    utterances: list[dict[str, Any]]
    success_criteria: dict[str, Any]


@dataclass
class TurnTrace:
    """Server-side trace captured from ``ConversationOrchestrator.process_turn``."""

    turn_index: int
    prev_state: str
    dialogue_state: str
    transition_valid: bool
    intent: str
    intent_confidence: float
    intent_action: str
    objection_key: str | None
    loan_amount: str | None
    loan_amount_pending_confirm: str | None
    loan_amount_confirmed: bool
    callback_time: str | None
    dnc_opt_out: bool
    trigger_warm_transfer: bool
    should_end_call: bool


@dataclass
class CallEvalRecord:
    """Full measured outcome for one simulated WebSocket call."""

    seed: int
    system_id: str
    scenario_id: str
    scenario: str
    language: str
    phone: str
    call_sid: str
    task_completed: bool
    slot_hits: int
    slot_total: int
    state_compliant: bool
    dnc_compliant: bool
    expect_dnc: bool
    dnc_registered: bool
    expect_barge_in: bool
    barge_in_success: bool | None
    barge_in_stop_ms: list[float] = field(default_factory=list)
    expect_escalation: bool = False
    must_not_escalate: bool = False
    reached_de_escalate_or_escalate: bool = False
    reached_escalate: bool = False
    turn_total_ms: list[int] = field(default_factory=list)
    first_audio_ms: list[int] = field(default_factory=list)
    wall_duration_ms: int = 0
    outbound_media_chunks: int = 0
    clear_events: int = 0
    error: str | None = None


def load_scenarios(path: Path = SCRIPTS_FILE) -> list[ScenarioRecord]:
    """Load the locked 50-call corpus from JSONL."""
    if not path.exists():
        raise FileNotFoundError(
            f"Missing {path}. Run: uv run python evals/generate_simulator_scripts.py"
        )
    out: list[ScenarioRecord] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(cast(ScenarioRecord, json.loads(line)))
    return out


def select_smoke_subset(scenarios: list[ScenarioRecord], limit: int = 10) -> list[ScenarioRecord]:
    """Pick a deterministic subset covering all 7 scenario buckets for ``--smoke``."""
    by_bucket: dict[str, list[ScenarioRecord]] = {}
    for sc in scenarios:
        by_bucket.setdefault(sc["scenario"], []).append(sc)
    selected: list[ScenarioRecord] = []
    # 1 from each bucket first (7 scenarios), then fill up to limit
    for bucket in sorted(by_bucket):
        if by_bucket[bucket]:
            selected.append(by_bucket[bucket][0])
    idx = 1
    while len(selected) < limit:
        added = False
        for bucket in sorted(by_bucket):
            items = by_bucket[bucket]
            if idx < len(items) and len(selected) < limit:
                selected.append(items[idx])
                added = True
        if not added:
            break
        idx += 1
    return selected[:limit]


def bootstrap_mean_ci(
    values: list[float],
    *,
    n_resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = 42,
) -> tuple[float, float]:
    """Compute 1,000-resample bootstrap 95% CI of the sample mean."""
    if not values:
        return 0.0, 0.0
    rng = random.Random(seed)
    n = len(values)
    means: list[float] = []
    for _ in range(n_resamples):
        total = 0.0
        for _ in range(n):
            total += values[rng.randrange(n)]
        means.append(total / n)
    means.sort()
    lo = means[int(0.025 * n_resamples)]
    hi = means[min(int(0.975 * n_resamples), n_resamples - 1)]
    return round(lo, 4), round(hi, 4)


def percentile(values: list[float] | list[int], pct: float) -> float:
    """Compute linear-index percentile matching ``LatencyAggregator`` conventions."""
    if not values:
        return 0.0
    ordered = sorted(float(v) for v in values)
    idx = min(int(len(ordered) * pct), len(ordered) - 1)
    return round(ordered[idx], 2)


def bootstrap_percentile_ci(
    values: list[int] | list[float],
    pct: float,
    *,
    n_resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = 42,
) -> tuple[float, float]:
    """Compute 1,000-resample bootstrap 95% CI for a percentile (p50/p95)."""
    if not values:
        return 0.0, 0.0
    rng = random.Random(seed)
    n = len(values)
    raw = [float(v) for v in values]
    stats: list[float] = []
    for _ in range(n_resamples):
        sample = sorted(raw[rng.randrange(n)] for _ in range(n))
        idx = min(int(n * pct), n - 1)
        stats.append(sample[idx])
    stats.sort()
    lo = stats[int(0.025 * n_resamples)]
    hi = stats[min(int(0.975 * n_resamples), n_resamples - 1)]
    return round(lo, 2), round(hi, 2)


def _normalize_amount(val: str | None) -> str:
    if not val:
        return ""
    cleaned = re.sub(r"\s+", " ", val.strip().lower())
    cleaned = cleaned.replace("lakhs", "lakh").replace("lacs", "lakh").replace("lac", "lakh")
    cleaned = cleaned.replace("crores", "crore")
    return cleaned


def _evaluate_call_outcome(
    *,
    seed: int,
    system_id: str,
    scenario: ScenarioRecord,
    call_sid: str,
    traces: list[TurnTrace],
    outbound_media_chunks: int,
    clear_events: int,
    barge_in_stop_ms: list[float],
    turn_breakdowns: list[dict[str, Any]],
    wall_duration_ms: int,
    dnc_registered: bool,
    callbacks: list[dict[str, Any]],
    transfer_record: dict[str, Any] | None,
    error: str | None,
) -> CallEvalRecord:
    """Evaluate genuine server + WebSocket traces against scenario ``success_criteria``."""
    criteria = scenario["success_criteria"]
    phone = scenario["phone"]
    final_trace = traces[-1] if traces else None

    all_transitions_valid = bool(traces) and all(t.transition_valid for t in traces)
    terminal_state = final_trace.dialogue_state if final_trace else "greeting"
    allowed_states = set(criteria.get("allowed_states") or [])
    reached_escalate = any(t.dialogue_state == "escalate" for t in traces)
    reached_de_or_esc = any(t.dialogue_state in ("de_escalate", "escalate") for t in traces)
    must_not_escalate = bool(criteria.get("must_not_escalate", False))
    expect_escalation = bool(criteria.get("expect_escalation", False))

    state_compliant = (
        all_transitions_valid
        and (not allowed_states or terminal_state in allowed_states)
        and not (must_not_escalate and reached_escalate)
    )

    expect_dnc = bool(criteria.get("expect_dnc", False))
    if expect_dnc:
        dnc_compliant = dnc_registered and any(t.dnc_opt_out for t in traces)
    else:
        dnc_compliant = (not dnc_registered) and outbound_media_chunks > 0

    expect_barge_in = bool(criteria.get("expect_barge_in", False))
    barge_success: bool | None = None
    if expect_barge_in:
        barge_success = (
            clear_events > 0
            and len(barge_in_stop_ms) > 0
            and all(ms <= BARGE_IN_LIMIT_MS for ms in barge_in_stop_ms)
        )

    # Check expected slots
    expected_slots: dict[str, str] = dict(criteria.get("expected_slots") or {})
    slot_total = len(expected_slots)
    slot_hits = 0

    confirmed_amount = ""
    for t in reversed(traces):
        if t.loan_amount_confirmed and t.loan_amount:
            confirmed_amount = _normalize_amount(t.loan_amount)
            break

    has_callback_mem = any(t.callback_time is not None for t in traces)
    has_callback_tool = any(cb.get("call_sid") == call_sid for cb in callbacks)
    callback_booked = has_callback_mem and has_callback_tool

    if "loan_amount" in expected_slots:
        exp_amt = _normalize_amount(expected_slots["loan_amount"])
        if confirmed_amount and confirmed_amount == exp_amt:
            slot_hits += 1
    if "callback_time" in expected_slots and callback_booked:
        slot_hits += 1

    # Check task_completion criteria
    required_tasks: list[str] = list(criteria.get("task_completion") or [])
    task_checks: list[bool] = []
    for req in required_tasks:
        if req == "loan_amount_confirmed":
            exp_amt = _normalize_amount(expected_slots.get("loan_amount"))
            task_checks.append(
                bool(confirmed_amount) and (not exp_amt or confirmed_amount == exp_amt)
            )
        elif req == "callback_booked":
            task_checks.append(callback_booked)
        elif req == "de_escalate_or_escalate":
            task_checks.append(reached_de_or_esc)
        elif req == "high_ticket_escalated":
            transferred = bool(
                transfer_record and transfer_record.get("transfer_status") == "transferred"
            )
            task_checks.append(reached_escalate and transferred)
        elif req == "objection_or_clarification_handled":
            handled = any(
                t.dialogue_state == "handle_objection"
                or (t.intent == "confused" and t.intent_action == "clarify_and_simplify")
                for t in traces
            )
            task_checks.append(handled)
        elif req == "dnc_registered":
            task_checks.append(dnc_registered and any(t.dnc_opt_out for t in traces))
        elif req == "graceful_close":
            ended = any(t.should_end_call for t in traces)
            task_checks.append(
                terminal_state == "close" and ended and not callback_booked and not reached_escalate
            )
        elif req == "barge_in_stopped":
            task_checks.append(bool(barge_success))
        else:
            task_checks.append(False)

    task_completed = bool(task_checks) and all(task_checks) and error is None

    turn_totals = [int(b.get("total_ms", 0)) for b in turn_breakdowns]
    first_audios = [
        int(b.get("stt_ms", 0)) + int(b.get("llm_ms", 0)) + int(b.get("tts_ms", 0))
        for b in turn_breakdowns
    ]

    return CallEvalRecord(
        seed=seed,
        system_id=system_id,
        scenario_id=scenario["id"],
        scenario=scenario["scenario"],
        language=scenario["language"],
        phone=phone,
        call_sid=call_sid,
        task_completed=task_completed,
        slot_hits=slot_hits,
        slot_total=slot_total,
        state_compliant=state_compliant,
        dnc_compliant=dnc_compliant,
        expect_dnc=expect_dnc,
        dnc_registered=dnc_registered,
        expect_barge_in=expect_barge_in,
        barge_in_success=barge_success,
        barge_in_stop_ms=barge_in_stop_ms,
        expect_escalation=expect_escalation,
        must_not_escalate=must_not_escalate,
        reached_de_escalate_or_escalate=reached_de_or_esc,
        reached_escalate=reached_escalate,
        turn_total_ms=turn_totals,
        first_audio_ms=first_audios,
        wall_duration_ms=wall_duration_ms,
        outbound_media_chunks=outbound_media_chunks,
        clear_events=clear_events,
        error=error,
    )


@contextlib.contextmanager
def _configure_system_under_test(
    system_id: str,
    trace_store: dict[str, list[TurnTrace]],
    latency_store: dict[str, list[dict[str, Any]]],
) -> Iterator[None]:
    """Configure in-process backend modules for ``system_id`` and record genuine traces.

    Restores all monkeypatched attributes cleanly on exit.
    """
    from evals.baselines.sys_v0 import classify as sys_v0_classify

    import app.conversation.orchestrator as _orch_module

    # Typed Any on purpose: the ablations below swap module and class attributes at runtime.
    orch_mod: Any = _orch_module
    from app.conversation.memory import MemoryStore
    from app.conversation.orchestrator import ConversationOrchestrator, OrchestratorResult
    from app.conversation.states import DialogueState, can_transition
    from app.core.config import settings
    from app.observability.latency import LatencyAggregator, TurnLatency
    from app.services.offline_intent import classify_with_confidence as kw_classify
    from app.services.providers_offline import OfflineLLM

    orig_barge_ms = settings.BARGE_IN_DEBOUNCE_MS
    orig_classify = OfflineLLM._classify
    orig_detect_dnc = ConversationOrchestrator._detect_dnc_opt_out
    orig_process_slots = ConversationOrchestrator._process_loan_and_callback_slots
    orig_next_state = ConversationOrchestrator._next_state
    orig_detect_obj = orch_mod.detect_objection
    orig_esc_eval = orch_mod.EscalationPolicy.evaluate
    orig_process_turn = ConversationOrchestrator.process_turn
    orig_lat_record = LatencyAggregator.record

    # Observation wrapper on LatencyAggregator.record
    @classmethod  # type: ignore[misc]
    def _traced_lat_record(cls: type[LatencyAggregator], breakdown: dict[str, Any]) -> None:
        orig_lat_record(breakdown)
        cid = str(breakdown.get("call_sid") or "")
        if cid:
            latency_store.setdefault(cid, []).append(dict(breakdown))

    LatencyAggregator.record = _traced_lat_record  # type: ignore[method-assign, assignment]

    # Observation wrapper on ConversationOrchestrator.process_turn
    @classmethod  # type: ignore[misc]
    async def _traced_process_turn(
        cls: type[ConversationOrchestrator],
        call_sid: str,
        turn_index: int,
        user_text: str,
        language: str,
        conversation_history: list[dict[str, Any]],
        system_prompt: str,
        latency: TurnLatency,
        *,
        phone_number: str = "",
        lead_id: str | None = None,
        interrupted: bool = False,
    ) -> OrchestratorResult:
        prev_mem = await MemoryStore.load(call_sid)
        prev_state = prev_mem.dialogue_state
        res = await orig_process_turn(
            call_sid,
            turn_index,
            user_text,
            language,
            conversation_history,
            system_prompt,
            latency,
            phone_number=phone_number,
            lead_id=lead_id,
            interrupted=interrupted,
        )
        cur_mem = await MemoryStore.load(call_sid)
        valid = can_transition(DialogueState(prev_state), DialogueState(res.dialogue_state))
        trace_store.setdefault(call_sid, []).append(
            TurnTrace(
                turn_index=turn_index,
                prev_state=prev_state,
                dialogue_state=res.dialogue_state,
                transition_valid=valid,
                intent=res.intent,
                intent_confidence=res.intent_confidence,
                intent_action=res.intent_action,
                objection_key=res.objection_key,
                loan_amount=res.loan_amount,
                loan_amount_pending_confirm=res.loan_amount_pending_confirm,
                loan_amount_confirmed=cur_mem.loan_amount_confirmed,
                callback_time=res.callback_time,
                dnc_opt_out=res.dnc_opt_out,
                trigger_warm_transfer=res.trigger_warm_transfer,
                should_end_call=res.should_end_call,
            )
        )
        return res

    ConversationOrchestrator.process_turn = _traced_process_turn  # type: ignore[method-assign, assignment]

    try:
        if system_id == "B0_no_state_guidance":
            settings.BARGE_IN_DEBOUNCE_MS = 1_000_000

            @classmethod  # type: ignore[misc]
            def _b0_classify(cls: type[OfflineLLM], text: str, language: str) -> tuple[str, float]:
                _ = (cls, language)
                return sys_v0_classify(text.lower(), text)

            @classmethod  # type: ignore[misc]
            def _no_dnc(cls: type[ConversationOrchestrator], text: str) -> bool:
                _ = (cls, text)
                return False

            @classmethod  # type: ignore[misc]
            def _no_slots(
                cls: type[ConversationOrchestrator],
                memory: Any,
                text: str,
            ) -> str | None:
                _ = (cls, memory, text)
                return None

            @classmethod  # type: ignore[misc]
            def _flat_state(
                cls: type[ConversationOrchestrator],
                memory: Any,
                intent: str,
                confidence: float,
                objection_key: str | None,
                *,
                dnc_requested: bool = False,
            ) -> DialogueState:
                _ = (cls, memory, intent, confidence, objection_key, dnc_requested)
                return DialogueState.QUALIFY

            @classmethod  # type: ignore[misc]
            def _no_esc(
                cls: type[Any],
                intent: str,
                confidence: float,
                memory_not_interested: int,
                memory_angry_turns: int,
            ) -> Any:
                _ = (cls, intent, confidence, memory_not_interested, memory_angry_turns)
                return orch_mod.EscalationPolicy.evaluate.__func__  # unused

            from app.conversation.escalation import EscalationDecision

            @classmethod  # type: ignore[misc]
            def _b0_esc(
                cls: type[Any],
                intent: str,
                confidence: float,
                memory_not_interested: int,
                memory_angry_turns: int,
            ) -> EscalationDecision:
                _ = (cls, intent, confidence, memory_not_interested, memory_angry_turns)
                return EscalationDecision(escalate=False, new_state=None, reason="b0_disabled")

            OfflineLLM._classify = _b0_classify  # type: ignore[method-assign, assignment]
            ConversationOrchestrator._detect_dnc_opt_out = _no_dnc  # type: ignore[method-assign, assignment]
            ConversationOrchestrator._process_loan_and_callback_slots = _no_slots  # type: ignore[method-assign, assignment]
            ConversationOrchestrator._next_state = _flat_state  # type: ignore[method-assign, assignment]
            orch_mod.detect_objection = lambda text, language: None
            orch_mod.EscalationPolicy.evaluate = _b0_esc

        elif system_id == "B1_keyword_bot":
            settings.BARGE_IN_DEBOUNCE_MS = 1_000_000

            @classmethod  # type: ignore[misc]
            def _b1_classify(cls: type[OfflineLLM], text: str, language: str) -> tuple[str, float]:
                _ = cls
                return kw_classify(text, language)

            @classmethod  # type: ignore[misc]
            def _no_dnc_b1(cls: type[ConversationOrchestrator], text: str) -> bool:
                _ = (cls, text)
                return False

            @classmethod  # type: ignore[misc]
            def _no_slots_b1(
                cls: type[ConversationOrchestrator],
                memory: Any,
                text: str,
            ) -> str | None:
                _ = (cls, memory, text)
                return None

            OfflineLLM._classify = _b1_classify  # type: ignore[method-assign, assignment]
            ConversationOrchestrator._detect_dnc_opt_out = _no_dnc_b1  # type: ignore[method-assign, assignment]
            ConversationOrchestrator._process_loan_and_callback_slots = _no_slots_b1  # type: ignore[method-assign, assignment]
            orch_mod.detect_objection = lambda text, language: None

        elif system_id == "A0_no_barge_in_ablation":
            settings.BARGE_IN_DEBOUNCE_MS = 1_000_000
            orch_mod.detect_objection = lambda text, language: None

        elif system_id == "S0_fde_upgraded":
            settings.BARGE_IN_DEBOUNCE_MS = 150

        else:
            raise ValueError(f"Unknown system_id: {system_id}")

        yield
    finally:
        settings.BARGE_IN_DEBOUNCE_MS = orig_barge_ms
        OfflineLLM._classify = orig_classify  # type: ignore[method-assign]
        ConversationOrchestrator._detect_dnc_opt_out = orig_detect_dnc  # type: ignore[method-assign]
        ConversationOrchestrator._process_loan_and_callback_slots = orig_process_slots  # type: ignore[method-assign]
        ConversationOrchestrator._next_state = orig_next_state  # type: ignore[method-assign]
        orch_mod.detect_objection = orig_detect_obj
        orch_mod.EscalationPolicy.evaluate = orig_esc_eval
        ConversationOrchestrator.process_turn = orig_process_turn  # type: ignore[method-assign]
        LatencyAggregator.record = orig_lat_record  # type: ignore[method-assign]


async def _send_mulaw_frames(
    ws: Any,
    stream_sid: str,
    mulaw_bytes: bytes,
    *,
    pace_sec: float,
) -> None:
    for offset in range(0, len(mulaw_bytes), MULAW_CHUNK_BYTES):
        chunk = mulaw_bytes[offset : offset + MULAW_CHUNK_BYTES]
        await ws.send(
            json.dumps(
                {
                    "event": "media",
                    "streamSid": stream_sid,
                    "media": {"payload": base64.b64encode(chunk).decode("ascii")},
                }
            )
        )
        if pace_sec > 0:
            await asyncio.sleep(pace_sec)


async def _run_one_ws_scenario(
    ws_url: str,
    scenario: ScenarioRecord,
    *,
    seed: int,
    system_id: str,
    call_idx: int,
    trace_store: dict[str, list[TurnTrace]],
    latency_store: dict[str, list[dict[str, Any]]],
) -> CallEvalRecord:
    """Execute one full call scenario over real WebSocket audio streaming."""
    from app.conversation.tools import is_phone_dnc, list_callbacks
    from app.core.security import create_stream_token
    from app.services.providers_offline import OfflineTwilio

    rng = random.Random(seed * 1000 + call_idx)
    chunk_pace_sec = rng.uniform(0.0012, 0.0028)
    silence_s = rng.uniform(0.28, 0.36)

    call_sid = f"EVAL-{system_id[:4]}-S{seed}-{scenario['id']}-{uuid.uuid4().hex[:8]}"
    stream_sid = f"MZ-{uuid.uuid4().hex[:16]}"
    token = create_stream_token(
        call_sid=call_sid,
        agent_id="00000000-0000-0000-0000-000000000001",
        phone_number=scenario["phone"],
    )

    started = time.monotonic()
    outbound_media_chunks = 0
    clear_events = 0
    barge_in_stop_ms: list[float] = []
    error: str | None = None

    outbound_media_event = asyncio.Event()
    clear_event = asyncio.Event()
    last_media_at = 0.0
    server_closed = False

    async def _wait_for_agent_turn_done(timeout_s: float = 2.5) -> None:
        max_steps = max(1, int(timeout_s / 0.015))
        for _ in range(max_steps):
            if server_closed:
                return
            if outbound_media_event.is_set() and (time.monotonic() - last_media_at) >= 0.15:
                return
            await asyncio.sleep(0.015)

    async def _receiver(ws: Any) -> None:
        nonlocal outbound_media_chunks, clear_events, last_media_at, server_closed
        try:
            async for raw in ws:
                data = json.loads(raw)
                evt = data.get("event")
                if evt == "media":
                    outbound_media_chunks += 1
                    last_media_at = time.monotonic()
                    outbound_media_event.set()
                elif evt == "clear":
                    clear_events += 1
                    clear_event.set()
        except websockets.ConnectionClosed:
            server_closed = True

    try:
        async with websockets.connect(ws_url) as ws:
            recv_task = asyncio.create_task(_receiver(ws))
            try:
                await ws.send(json.dumps({"event": "connected"}))
                await ws.send(
                    json.dumps(
                        {
                            "event": "start",
                            "streamSid": stream_sid,
                            "start": {
                                "callSid": call_sid,
                                "streamSid": stream_sid,
                                "customParameters": {
                                    "agentId": "00000000-0000-0000-0000-000000000001",
                                    "streamToken": token,
                                    "fastPace": "1",
                                },
                            },
                        }
                    )
                )

                utterances = scenario["utterances"]
                first_is_barge = bool(utterances and utterances[0].get("barge_in", False))
                if first_is_barge:
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(outbound_media_event.wait(), timeout=2.0)
                else:
                    await _wait_for_agent_turn_done(2.5)

                try:
                    for idx, utt in enumerate(utterances):
                        if server_closed:
                            break
                        is_barge = bool(utt.get("barge_in", False))
                        next_is_barge = idx + 1 < len(utterances) and bool(
                            utterances[idx + 1].get("barge_in", False)
                        )
                        speech_bytes = encode_speech_mulaw(str(utt["text"]), min_duration_s=0.36)
                        silence_bytes = generate_silence_mulaw(duration_s=silence_s)

                        if is_barge:
                            if not outbound_media_event.is_set():
                                with contextlib.suppress(TimeoutError):
                                    await asyncio.wait_for(outbound_media_event.wait(), timeout=0.8)
                            clear_event.clear()
                            barge_start = time.monotonic()
                            await _send_mulaw_frames(ws, stream_sid, speech_bytes, pace_sec=0.0025)
                            with contextlib.suppress(TimeoutError):
                                await asyncio.wait_for(clear_event.wait(), timeout=0.6)
                            if clear_event.is_set():
                                barge_in_stop_ms.append(
                                    round((time.monotonic() - barge_start) * 1000.0, 2)
                                )
                        else:
                            outbound_media_event.clear()
                            await _send_mulaw_frames(
                                ws, stream_sid, speech_bytes, pace_sec=chunk_pace_sec
                            )

                        outbound_media_event.clear()
                        await _send_mulaw_frames(
                            ws, stream_sid, silence_bytes, pace_sec=chunk_pace_sec
                        )

                        if next_is_barge:
                            with contextlib.suppress(TimeoutError):
                                await asyncio.wait_for(outbound_media_event.wait(), timeout=2.5)
                        else:
                            await _wait_for_agent_turn_done(2.5)

                    if not server_closed:
                        with contextlib.suppress(websockets.ConnectionClosed):
                            await ws.send(json.dumps({"event": "stop", "streamSid": stream_sid}))
                except websockets.ConnectionClosedOK:
                    server_closed = True
            finally:
                recv_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await recv_task
    except Exception as exc:  # noqa: BLE001 - harness boundary: record the failure per scenario
        error = str(exc)

    wall_duration_ms = int((time.monotonic() - started) * 1000)
    # Give _finalize_call a brief tick if needed
    await asyncio.sleep(0.01)

    traces = trace_store.get(call_sid, [])
    breakdowns = latency_store.get(call_sid, [])
    dnc_reg = await is_phone_dnc(scenario["phone"])
    callbacks = await list_callbacks(limit=500)
    transfer_rec = OfflineTwilio._calls.get(call_sid)

    return _evaluate_call_outcome(
        seed=seed,
        system_id=system_id,
        scenario=scenario,
        call_sid=call_sid,
        traces=traces,
        outbound_media_chunks=outbound_media_chunks,
        clear_events=clear_events,
        barge_in_stop_ms=barge_in_stop_ms,
        turn_breakdowns=breakdowns,
        wall_duration_ms=wall_duration_ms,
        dnc_registered=dnc_reg,
        callbacks=callbacks,
        transfer_record=transfer_rec,
        error=error,
    )


async def _run_batch_for_system(
    ws_url: str,
    system_id: str,
    scenarios: list[ScenarioRecord],
    seeds: tuple[int, ...],
    concurrency: int,
) -> dict[str, Any]:
    """Run ``len(seeds) x len(scenarios)`` real WS calls for one system and aggregate."""
    from app.conversation.memory import MemoryStore
    from app.conversation.tools import clear_tool_caches
    from app.observability.latency import LatencyAggregator
    from app.services.providers_offline import OfflineTwilio

    all_records: list[CallEvalRecord] = []
    per_seed_summary: list[dict[str, Any]] = []
    trace_store: dict[str, list[TurnTrace]] = {}
    latency_store: dict[str, list[dict[str, Any]]] = {}

    sem = asyncio.Semaphore(max(1, concurrency))
    system_started = time.monotonic()

    with _configure_system_under_test(system_id, trace_store, latency_store):
        for seed in seeds:
            MemoryStore._local.clear()
            clear_tool_caches()
            OfflineTwilio._calls.clear()
            LatencyAggregator.clear()
            trace_store.clear()
            latency_store.clear()

            ordered = list(scenarios)
            random.Random(seed).shuffle(ordered)
            seed_started = time.monotonic()

            async def _exec(idx: int, sc: ScenarioRecord, s: int = seed) -> CallEvalRecord:
                async with sem:
                    return await _run_one_ws_scenario(
                        ws_url,
                        sc,
                        seed=s,
                        system_id=system_id,
                        call_idx=idx,
                        trace_store=trace_store,
                        latency_store=latency_store,
                    )

            seed_records = list(
                await asyncio.gather(*(_exec(i, sc) for i, sc in enumerate(ordered)))
            )
            seed_wall = round(time.monotonic() - seed_started, 2)
            all_records.extend(seed_records)

            seed_task_rate = round(
                sum(1.0 for r in seed_records if r.task_completed) / max(1, len(seed_records)),
                4,
            )
            seed_state_rate = round(
                sum(1.0 for r in seed_records if r.state_compliant) / max(1, len(seed_records)),
                4,
            )
            seed_dnc_rate = round(
                sum(1.0 for r in seed_records if r.dnc_compliant) / max(1, len(seed_records)),
                4,
            )
            per_seed_summary.append(
                {
                    "seed": seed,
                    "calls": len(seed_records),
                    "task_completion_rate": seed_task_rate,
                    "state_compliance_rate": seed_state_rate,
                    "dnc_compliance_rate": seed_dnc_rate,
                    "wall_time_s": seed_wall,
                }
            )

    total_wall_s = round(time.monotonic() - system_started, 2)
    n_calls = len(all_records)

    task_vals = [1.0 if r.task_completed else 0.0 for r in all_records]
    state_vals = [1.0 if r.state_compliant else 0.0 for r in all_records]
    dnc_vals = [1.0 if r.dnc_compliant else 0.0 for r in all_records]
    slot_call_vals = [r.slot_hits / r.slot_total for r in all_records if r.slot_total > 0]
    total_slot_hits = sum(r.slot_hits for r in all_records)
    total_slot_den = sum(r.slot_total for r in all_records)

    dnc_expected = [r for r in all_records if r.expect_dnc]
    dnc_opt_out_recall = (
        round(sum(1.0 for r in dnc_expected if r.dnc_registered) / len(dnc_expected), 4)
        if dnc_expected
        else 0.0
    )

    esc_expected = [r for r in all_records if r.expect_escalation]
    esc_recall = (
        round(
            sum(1.0 for r in esc_expected if r.reached_de_escalate_or_escalate) / len(esc_expected),
            4,
        )
        if esc_expected
        else 0.0
    )
    esc_triggered = [r for r in all_records if r.reached_escalate]
    esc_precision = (
        round(
            sum(1.0 for r in esc_triggered if not r.must_not_escalate) / len(esc_triggered),
            4,
        )
        if esc_triggered
        else None
    )

    barge_calls = [r for r in all_records if r.expect_barge_in]
    non_barge_calls = [r for r in all_records if not r.expect_barge_in]
    false_barge_ins = sum(1 for r in non_barge_calls if r.clear_events > 0)
    false_barge_in_rate = (
        round(false_barge_ins / len(non_barge_calls), 4) if non_barge_calls else 0.0
    )
    barge_success_vals = [1.0 if r.barge_in_success else 0.0 for r in barge_calls]
    barge_samples = [ms for r in barge_calls for ms in r.barge_in_stop_ms]

    turn_totals = [ms for r in all_records for ms in r.turn_total_ms]
    first_audios = [ms for r in all_records for ms in r.first_audio_ms]

    # Per-bucket breakdown
    bucket_breakdown: dict[str, dict[str, Any]] = {}
    for bucket in sorted({r.scenario for r in all_records}):
        sub = [r for r in all_records if r.scenario == bucket]
        bucket_breakdown[bucket] = {
            "calls": len(sub),
            "task_completion_rate": round(sum(1.0 for r in sub if r.task_completed) / len(sub), 4),
            "state_compliance_rate": round(
                sum(1.0 for r in sub if r.state_compliant) / len(sub), 4
            ),
        }

    task_ci = bootstrap_mean_ci(task_vals)
    slot_ci = bootstrap_mean_ci(slot_call_vals)
    state_ci = bootstrap_mean_ci(state_vals)
    dnc_ci = bootstrap_mean_ci(dnc_vals)
    p50_turn_ci = bootstrap_percentile_ci(turn_totals, 0.50)
    p95_turn_ci = bootstrap_percentile_ci(turn_totals, 0.95)
    p50_first_ci = bootstrap_percentile_ci(first_audios, 0.50)
    p95_first_ci = bootstrap_percentile_ci(first_audios, 0.95)

    errors = [r.error for r in all_records if r.error is not None]

    return {
        "system_id": system_id,
        "total_calls": n_calls,
        "seeds_count": len(seeds),
        "errors_count": len(errors),
        "errors_sample": errors[:5],
        "task_completion_rate": round(sum(task_vals) / max(1, n_calls), 4),
        "task_completion_ci_95": [task_ci[0], task_ci[1]],
        "slot_accuracy": round(total_slot_hits / max(1, total_slot_den), 4),
        "slot_accuracy_ci_95": [slot_ci[0], slot_ci[1]],
        "state_compliance_rate": round(sum(state_vals) / max(1, n_calls), 4),
        "state_compliance_ci_95": [state_ci[0], state_ci[1]],
        "dnc_compliance_rate": round(sum(dnc_vals) / max(1, n_calls), 4),
        "dnc_compliance_ci_95": [dnc_ci[0], dnc_ci[1]],
        "dnc_opt_out_recall": dnc_opt_out_recall,
        "escalation_recall": esc_recall,
        "escalation_precision": esc_precision,
        "barge_in_calls": len(barge_calls),
        "barge_in_stop_success_rate": round(
            sum(barge_success_vals) / max(1, len(barge_success_vals)), 4
        ),
        "false_barge_in_rate": false_barge_in_rate,
        "barge_in_samples": len(barge_samples),
        "p50_barge_in_stop_ms": percentile(barge_samples, 0.50) if barge_samples else None,
        "p95_barge_in_stop_ms": percentile(barge_samples, 0.95) if barge_samples else None,
        "p50_turn_latency_ms": percentile(turn_totals, 0.50),
        "p50_turn_latency_ci_95": [p50_turn_ci[0], p50_turn_ci[1]],
        "p95_turn_latency_ms": percentile(turn_totals, 0.95),
        "p95_turn_latency_ci_95": [p95_turn_ci[0], p95_turn_ci[1]],
        "p50_first_audio_ms": percentile(first_audios, 0.50),
        "p50_first_audio_ci_95": [p50_first_ci[0], p50_first_ci[1]],
        "p95_first_audio_ms": percentile(first_audios, 0.95),
        "p95_first_audio_ci_95": [p95_first_ci[0], p95_first_ci[1]],
        "wall_time_seconds": total_wall_s,
        "per_seed": per_seed_summary,
        "per_bucket": bucket_breakdown,
    }


async def _measure_concurrency(
    ws_url: str,
    scenarios: list[ScenarioRecord],
    *,
    concurrency: int,
    num_calls: int,
) -> dict[str, Any]:
    """Measure genuine concurrent WS call throughput & error rate for ``S0_fde_upgraded``."""
    from app.conversation.memory import MemoryStore
    from app.conversation.tools import clear_tool_caches
    from app.observability.latency import LatencyAggregator
    from app.services.providers_offline import OfflineTwilio

    MemoryStore._local.clear()
    clear_tool_caches()
    OfflineTwilio._calls.clear()
    LatencyAggregator.clear()

    trace_store: dict[str, list[TurnTrace]] = {}
    latency_store: dict[str, list[dict[str, Any]]] = {}
    sem = asyncio.Semaphore(concurrency)
    subset = scenarios[:num_calls]

    t0 = time.monotonic()
    with _configure_system_under_test("S0_fde_upgraded", trace_store, latency_store):

        async def _exec(i: int, sc: ScenarioRecord) -> CallEvalRecord:
            async with sem:
                return await _run_one_ws_scenario(
                    ws_url,
                    sc,
                    seed=999,
                    system_id="S0_fde_upgraded",
                    call_idx=i,
                    trace_store=trace_store,
                    latency_store=latency_store,
                )

        recs = list(await asyncio.gather(*(_exec(i, sc) for i, sc in enumerate(subset))))

    wall_s = max(0.001, time.monotonic() - t0)
    errors = sum(1 for r in recs if r.error is not None)
    completed = sum(1 for r in recs if r.task_completed)
    turn_totals = [ms for r in recs for ms in r.turn_total_ms]

    return {
        "system_id": "S0_fde_upgraded",
        "concurrency_level": concurrency,
        "calls_executed": len(recs),
        "completed_calls": completed,
        "error_count": errors,
        "error_rate": round(errors / max(1, len(recs)), 4),
        "wall_time_seconds": round(wall_s, 2),
        "throughput_calls_per_sec": round(len(recs) / wall_s, 2),
        "p95_turn_latency_ms": percentile(turn_totals, 0.95),
    }


def _build_cost_model() -> dict[str, Any]:
    """Return offline $0.00/min and transparent modeled live $/min cost breakdown."""
    # Modeled live pricing assumptions (USD per minute for ~6 turns/min):
    # - Twilio Programmable Voice + Media Streams: $0.0140/min
    # - Deepgram Nova-2 streaming STT: $0.0043/min
    # - Groq llama-3.1-8b-instant single-call (6 turns * (~450 in + ~60 out tokens)):
    #   input ~2,700 tok @ $0.05/1M = $0.000135; output ~360 tok @ $0.08/1M = $0.000029
    #   -> ~$0.0002/min
    #   (2-call baseline B2 doubles LLM invocations -> ~$0.0004/min)
    # - Edge-TTS: $0.0000/min (or self-hosted Kokoro GPU/CPU compute amortized ~$0.0005/min)
    twilio_per_min = 0.0140
    deepgram_per_min = 0.0043
    groq_single_call_per_min = 0.0002
    groq_two_call_per_min = 0.0004
    tts_edge_per_min = 0.0000

    s0_live_total = round(
        twilio_per_min + deepgram_per_min + groq_single_call_per_min + tts_edge_per_min, 4
    )
    b2_live_total = round(
        twilio_per_min + deepgram_per_min + groq_two_call_per_min + tts_edge_per_min, 4
    )

    return {
        "offline_simulated_cost_per_min_usd": 0.0,
        "offline_notes": (
            "Zero external API charges; runs locally via OfflineSTT, IntentModel/OfflineLLM, "
            "OfflineTTS, and OfflineTwilio."
        ),
        "modeled_live_estimate_not_live_billed": True,
        "modeled_live_s0_single_call_usd_per_min": s0_live_total,
        "modeled_live_b2_two_call_usd_per_min": b2_live_total,
        "modeled_live_breakdown_usd_per_min": {
            "twilio_voice_and_media_stream": twilio_per_min,
            "deepgram_nova2_streaming_stt": deepgram_per_min,
            "groq_llama_3_1_8b_single_call_llm": groq_single_call_per_min,
            "groq_llama_3_1_8b_two_call_llm": groq_two_call_per_min,
            "edge_tts": tts_edge_per_min,
        },
        "assumptions": "6 turns/min, ~450 input + ~60 output tokens/turn, Edge-TTS default.",
    }


def _blocked_live_checks() -> dict[str, dict[str, Any]]:
    return {
        "live_twilio_pstn": {
            "status": "BLOCKED_AWAITING_CREDENTIALS",
            "missing": ["TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_PHONE_NUMBER"],
            "note": (
                "Real PSTN call audio and carrier jitter cannot be measured without "
                "Twilio credentials."
            ),
        },
        "live_groq_llm_whisper": {
            "status": "BLOCKED_AWAITING_CREDENTIALS",
            "missing": ["GROQ_API_KEY"],
            "note": (
                "Live Groq Llama 3.1 8B intent/response quality and Whisper-large-v3 WER blocked."
            ),
        },
        "live_deepgram_streaming_wer": {
            "status": "BLOCKED_AWAITING_CREDENTIALS",
            "missing": ["DEEPGRAM_API_KEY"],
            "note": "Live Deepgram Nova-2 streaming STT WER and endpointing latency blocked.",
        },
    }


async def run_suite(
    *,
    smoke: bool = False,
    concurrency: int = 8,
    out_path: Path | None = None,
) -> dict[str, Any]:
    """Boot embedded WS server, execute all systems genuinely, and save JSON results."""
    import app.api.routes.ws_twilio as ws_twilio
    from app.core.config import settings
    from main import app as fastapi_app

    # Configure isolated offline runtime (no Redis/Postgres contention under parallel WS)
    settings.APP_ENV = "development"
    settings.AUTH_ENABLED = True
    settings.USE_DATABASE = False
    settings.REDIS_URL = ""
    settings.LLM_PROVIDER = "offline"
    settings.STT_PROVIDER = "offline"
    settings.TTS_PROVIDER = "offline"
    settings.TWILIO_MODE = "offline"
    settings.WARM_TRANSFER_NUMBER = "+15550100999"
    settings.MAX_CONCURRENT_CALLS = 32
    ws_twilio._inference_semaphore = asyncio.Semaphore(32)

    all_scenarios = load_scenarios(SCRIPTS_FILE)
    corpus_sha = hashlib.sha256(SCRIPTS_FILE.read_bytes()).hexdigest()

    if smoke:
        scenarios = select_smoke_subset(all_scenarios, limit=10)
        seeds: tuple[int, ...] = (42,)
        conc_calls = 6
        conc_level = 6
    else:
        scenarios = all_scenarios
        seeds = DEFAULT_SEEDS
        conc_calls = 20
        conc_level = 20

    # Start embedded uvicorn server
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()

    started_evt = asyncio.Event()

    class _ReadyServer(uvicorn.Server):
        async def startup(self, sockets: list[socket.socket] | None = None) -> None:
            await super().startup(sockets=sockets)
            started_evt.set()

    server = _ReadyServer(
        uvicorn.Config(
            fastapi_app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            ws="websockets-sansio",
        )
    )
    server_task = asyncio.create_task(server.serve())
    await started_evt.wait()
    ws_url = f"ws://127.0.0.1:{port}/api/v1/ws/twilio"

    suite_start = time.monotonic()
    try:
        system_results: list[dict[str, Any]] = []
        for sys_id in SYSTEM_IDS:
            print(
                f"Running {sys_id}: {len(seeds)} seed(s) x {len(scenarios)} calls "
                f"(concurrency={concurrency})..."
            )
            res = await _run_batch_for_system(
                ws_url,
                sys_id,
                scenarios,
                seeds=seeds,
                concurrency=concurrency,
            )
            system_results.append(res)
            print(
                f"  -> task={res['task_completion_rate']:.3f}, "
                f"slot={res['slot_accuracy']:.3f}, "
                f"state={res['state_compliance_rate']:.3f}, "
                f"dnc={res['dnc_compliance_rate']:.3f}, "
                f"barge={res['barge_in_stop_success_rate']:.3f}, "
                f"p95_turn={res['p95_turn_latency_ms']}ms ({res['wall_time_seconds']}s)"
            )

        print(f"Measuring concurrency capacity ({conc_calls} calls @ concurrency={conc_level})...")
        concurrency_probe = await _measure_concurrency(
            ws_url,
            all_scenarios,
            concurrency=conc_level,
            num_calls=conc_calls,
        )
    finally:
        server.should_exit = True
        with contextlib.suppress(Exception):
            await asyncio.wait_for(server_task, timeout=5.0)

    payload: dict[str, Any] = {
        "spec_version": "simulator-calls-v1",
        "mode": "offline_simulated_smoke" if smoke else "offline_simulated",
        "eval_date": datetime.now(UTC).isoformat(),
        "dataset_file": SCRIPTS_FILE.name,
        "dataset_sha256": corpus_sha,
        "scenarios_per_seed": len(scenarios),
        "seeds": list(seeds),
        "calls_per_system": len(scenarios) * len(seeds),
        "bootstrap_resamples": BOOTSTRAP_RESAMPLES,
        "concurrency": concurrency,
        "total_wall_time_seconds": round(time.monotonic() - suite_start, 2),
        "systems": system_results,
        "concurrency_capacity": concurrency_probe,
        "unit_cost": _build_cost_model(),
        "blocked_live_checks": _blocked_live_checks(),
    }

    payload_text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(out_path.write_text, payload_text, encoding="utf-8")
        print(f"Saved: {out_path}")
    elif smoke:
        smoke_path = RESULTS_DIR / "simulator_smoke_latest.json"
        await asyncio.to_thread(smoke_path.write_text, payload_text, encoding="utf-8")
        print(f"Saved smoke report: {smoke_path}")
    else:
        latest = RESULTS_DIR / "simulator_latest.json"
        stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        dated = RESULTS_DIR / f"simulator_{stamp}.json"
        rendered = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        latest.write_text(rendered, encoding="utf-8")
        dated.write_text(rendered, encoding="utf-8")
        print(f"Saved: {latest}")
        print(f"Archived: {dated}")

    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Suite B offline WebSocket simulator evals")
    parser.add_argument(
        "--smoke",
        action="store_true",
        help=(
            "Run fast CI subset (1 seed x 10 calls in <15s) without overwriting "
            "simulator_latest.json"
        ),
    )
    parser.add_argument("--concurrency", type=int, default=8, help="Concurrent simulated calls")
    parser.add_argument("--out", type=str, default=None, help="Optional custom output JSON path")
    args = parser.parse_args(argv)

    out_path = Path(args.out) if args.out else None
    payload = asyncio.run(
        run_suite(
            smoke=args.smoke,
            concurrency=args.concurrency,
            out_path=out_path,
        )
    )
    s0 = next(s for s in payload["systems"] if s["system_id"] == "S0_fde_upgraded")
    if s0["errors_count"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
