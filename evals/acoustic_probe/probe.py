"""Local-only phone audio diagnostic: render, blind inference, then score separately."""

from __future__ import annotations

import argparse
import asyncio
import ctypes as ct
import hashlib
import importlib
import importlib.metadata as md
import json
import math
import os
import platform
import socket
import struct
import time
import unicodedata
from datetime import UTC, datetime
from pathlib import Path

PACKET = Path(__file__).with_name("packet.json")
PACKET_SHA = "d589ab2815eb9c990b91ff17511beaa0cc4fb205234ad56c40a1384bcadee8b6"
MODEL_SHA = "dcb76c6586fc06cbdac6dd21f14cfd129cc4cdd9dce19bf4ffa62e59cbe6e6d1"
REV = "d90ca5fe260221311c53c58e660288d3deb8d356"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def put(path: Path, data: object) -> None:
    with path.open("x", encoding="utf-8") as out:
        json.dump(data, out, indent=2, ensure_ascii=False, allow_nan=False)
        out.write("\n")


def render(dest: Path) -> None:
    import numpy as np
    from simulator.audio_codec import mulaw_to_pcm16, pcm16_to_mulaw

    av = importlib.import_module("av")
    loader = importlib.import_module("espeakng_loader")
    if digest(PACKET) != PACKET_SHA:
        raise ValueError("unregistered packet")
    dest.mkdir(parents=True, exist_ok=False)
    packet = json.loads(PACKET.read_text())
    lib = loader.load_library()
    rate = lib.espeak_Initialize(2, 0, os.fsencode(loader.get_data_path()), 0)
    if rate <= 0:
        raise RuntimeError("synth initialization failed")
    waveform = bytearray()
    callback_type = ct.CFUNCTYPE(ct.c_int, ct.c_void_p, ct.c_int, ct.c_void_p)

    def collect(samples: int | None, count: int, _events: int | None) -> int:
        if samples and count > 0:
            waveform.extend(ct.string_at(samples, count * 2))
        return 0

    callback = callback_type(collect)  # keep callback alive through rendering
    lib.espeak_SetSynthCallback(callback)
    manifest: list[dict[str, object]] = []
    labels: list[dict[str, object]] = []

    def store_case(
        uid: str, lang: str, voice: str, text: str, pcm: bytes, control: bool = False
    ) -> None:
        path = dest / f"{uid}.pcm"
        # G.711 step is identical for both recognition arms; no FSK / text framing.
        path.write_bytes(mulaw_to_pcm16(pcm16_to_mulaw(pcm)))
        manifest.append(
            {
                "id": uid,
                "lang": lang,
                "sha256": digest(path),
                "samples": path.stat().st_size // 2,
                "pcm": path.name,
            }
        )
        labels.append({"id": uid, "voice": voice, "lang": lang, "text": text, "control": control})

    for item, lang, text in packet["items"]:
        for voice in packet["voices"][lang]:
            # libespeak's British voice file gmw/en declares "language en-gb".
            name = "gmw/en" if voice == "en-gb" else voice
            if lib.espeak_SetVoiceByName(name.encode()) != 0:
                raise RuntimeError(f"unavailable synthesis voice: {voice}")
            if lib.espeak_SetParameter(1, packet["rate_wpm"], 0) != 0:
                raise RuntimeError("rate parameter rejected")
            waveform.clear()
            raw = text.encode("utf-8") + b"\x00"
            if lib.espeak_Synth(raw, len(raw), 0, 1, 0, 1, None, None) != 0:
                raise RuntimeError("synthesis failed")
            if not waveform:
                raise RuntimeError("synth returned no audio")
            audio = av.AudioFrame.from_ndarray(
                np.frombuffer(waveform, dtype="<i2").reshape(1, -1), format="s16", layout="mono"
            )
            audio.sample_rate = rate
            resampler = av.AudioResampler(format="s16", layout="mono", rate=8000)
            blocks = [*resampler.resample(audio), *resampler.resample(None)]
            pcm = b"".join(x.to_ndarray().astype("<i2").tobytes() for x in blocks)
            store_case(f"{item}-{voice}", lang, voice, text, b"\x00" * 4000 + pcm + b"\x00" * 4000)
    store_case("c01", "en", "silence", "", bytes(16000), True)
    tone = b"".join(
        struct.pack("<h", round(4000 * math.sin(2 * math.pi * 440 * t / 8000))) for t in range(8000)
    )
    store_case("c02", "en", "steady-test-tone", "", tone, True)
    put(dest / "blind.json", manifest)
    put(dest / "labels.json", labels)


def model_file_hashes(directory: Path) -> dict[str, str]:
    return {p.name: digest(p) for p in sorted(directory.iterdir()) if p.is_file()}


async def infer(dest: Path, model_dir: Path, out: Path) -> None:
    # Dependencies and weights must already exist. No model lookup or service access.
    if platform.system() != "Linux" or {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise RuntimeError("Use Linux unshare -Urn or a container with --network=none")
    os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", OTEL_SDK_DISABLED="true")
    ort = importlib.import_module("onnxruntime")
    ort.disable_telemetry_events()
    from faster_whisper import WhisperModel

    import app.services.stt as stt
    from app.core.config import settings

    if digest(model_dir / "model.bin") != MODEL_SHA:
        raise ValueError("wrong weights")
    settings.STT_PROVIDER = "faster-whisper"
    # Exact same actual local model instance/config in each tagged application checkout.
    stt._faster_whisper_model = WhisperModel(
        str(model_dir),
        device="cpu",
        compute_type="int8",
        cpu_threads=2,
        num_workers=1,
        local_files_only=True,
    )
    inputs = json.loads((dest / "blind.json").read_text())  # no transcripts or labels
    rows = []
    for case in inputs:
        path = dest / case["pcm"]
        if digest(path) != case["sha256"]:
            raise ValueError("audio changed")
        t = time.monotonic()
        answer = await stt.STTService.transcribe(path.read_bytes(), case["lang"], 8000)
        rows.append(
            {
                "id": case["id"],
                "wave_sha256": case["sha256"],
                "transcript": answer["transcript"],
                "elapsed_s": round(time.monotonic() - t, 4),
            }
        )
    put(
        out,
        {
            "mode": "local offline CPU int8; provided language hint; no gold in decoder",
            "when": datetime.now(UTC).isoformat(),
            "machine": platform.machine(),
            "model": f"Systran/faster-whisper-tiny@{REV}",
            "model_sha256": MODEL_SHA,
            "stt_source_sha256": digest(Path(stt.__file__)),
            "blind_sha256": digest(dest / "blind.json"),
            "packet_sha256": PACKET_SHA,
            "model_files": await asyncio.to_thread(model_file_hashes, model_dir),
            "processor": {
                p: md.version(p)
                for p in ["faster-whisper", "ctranslate2", "onnxruntime", "av", "espeakng-loader"]
            },
            "rows": rows,
        },
    )


def words(text: str) -> list[str]:
    text = unicodedata.normalize("NFC", text.casefold())
    return "".join(" " if unicodedata.category(c).startswith("P") else c for c in text).split()


def distance(a: list[str], b: list[str]) -> int:
    row = list(range(len(b) + 1))
    for i, token in enumerate(a, 1):
        new = [i]
        for j, other in enumerate(b, 1):
            new.append(min(row[j] + 1, new[-1] + 1, row[j - 1] + (token != other)))
        row = new
    return row[-1]


def score(dest: Path, observations: Path, out: Path) -> None:
    labels = json.loads((dest / "labels.json").read_text())
    obs = json.loads(observations.read_text())
    blind = json.loads((dest / "blind.json").read_text())
    if (
        [x["id"] for x in labels] != [x["id"] for x in obs["rows"]]
        or [x["sha256"] for x in blind] != [x["wave_sha256"] for x in obs["rows"]]
        or obs["blind_sha256"] != digest(dest / "blind.json")
    ):
        raise ValueError("incomplete, reordered, or mismatched evidence")
    metrics: dict[str, dict[str, float]] = {}
    controls: dict[str, dict[str, object]] = {}
    for lab, raw in zip(labels, obs["rows"], strict=True):
        ref, hyp = words(lab["text"]), words(raw["transcript"])
        if lab["control"]:
            controls[lab["id"]] = {"transcript": raw["transcript"], "pass": not hyp}
            continue
        for key in ("all", lab["lang"], "voice:" + lab["voice"]):
            r = metrics.setdefault(key, dict(clips=0, exact=0, words=0, edits=0, empty=0))
            r["clips"] += 1
            r["exact"] += int(ref == hyp)
            r["words"] += len(ref)
            r["edits"] += distance(ref, hyp)
            r["empty"] += int(not hyp)
    for r in metrics.values():
        r["wer"] = round(r["edits"] / r["words"], 6)
    put(
        out,
        {
            "observations_sha256": digest(observations),
            "labels_sha256": digest(dest / "labels.json"),
            "metrics": metrics,
            "controls": controls,
        },
    )


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    cmd = p.add_subparsers(dest="mode", required=True)
    for name in ("render", "infer", "score"):
        opt = cmd.add_parser(name)
        opt.add_argument("corpus", type=Path)
        if name == "infer":
            opt.add_argument("model_dir", type=Path)
        if name == "score":
            opt.add_argument("observations", type=Path)
        if name != "render":
            opt.add_argument("output", type=Path)
    args = p.parse_args()
    if args.mode == "render":
        render(args.corpus)
    elif args.mode == "infer":
        asyncio.run(infer(args.corpus, args.model_dir, args.output))
    else:
        score(args.corpus, args.observations, args.output)


if __name__ == "__main__":
    main()
