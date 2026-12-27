"""Offline human read-speech probe; never publish source audio, gold or individual predictions."""

from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import importlib
import importlib.metadata as md
import io
import json
import os
import tarfile
import time
import unicodedata
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

PROTOCOL = Path(__file__).with_name("protocol.json")
REG = json.loads(PROTOCOL.read_text())
SOURCE = {
    "en_us": (
        "74c046239374deeb60fa63f258f907388093a32bcaa3140965f70ef05c79f7ca",
        "d9c2e37b41aacd41bc283554a0a82b5476b36887049774ecb2819dcaaa55a356",
    ),
    "hi_in": (
        "889e82e2875490f9533ff59ab67326fcfa01cf828fc4412758aaaa1f442a729f",
        "47c238b9cf7016ba596639bb3038b0c89dc6e85759f16d09c4f58c6dfa25c65f",
    ),
}
SIDE_FILES = {
    "tokenizer.json": "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab",
    "vocabulary.txt": "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913",
}
CONFIG = {
    "tiny": "a73a28cdfe1c43ccc7202fa333d1f89c202477271407ae9a7f19afa52039cac8",
    "base": "56a6d8110d311f19c8f0471e562832c7527f146b567275bfca59fcf7c184da9a",
}


def sha(p: Path) -> str:
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def save(path: Path, obj: object) -> None:
    with path.open("x", encoding="utf-8") as out:
        json.dump(obj, out, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)
        out.write("\n")


def selection(rows: Iterable[list[str]], cfg: str) -> list[list[str]]:
    key = lambda row: hashlib.sha256(f"fleurs-phone-v1:{cfg}:{row[1]}".encode()).hexdigest()  # noqa: E731
    ids: set[str] = set()
    chosen: list[list[str]] = []
    for row in sorted(rows, key=key):
        if row[0] not in ids:
            chosen.append(row)
            ids.add(row[0])
        if len(chosen) == REG["n_per_language"]:
            return chosen
    raise ValueError("not enough distinct sentence IDs")


def prepare(source: Path, dest: Path) -> None:
    av = importlib.import_module("av")
    from simulator.audio_codec import mulaw_to_pcm16, pcm16_to_mulaw

    dest.mkdir(mode=0o700, exist_ok=False)
    gold, blind = [], []
    for cfg, lang in REG["languages"].items():
        meta, archive = source / cfg / "test.tsv", source / cfg / "test.tar.gz"
        if (sha(meta), sha(archive)) != SOURCE[cfg]:
            raise ValueError("unrecognized FLEURS source")
        with meta.open(encoding="utf-8", newline="") as f:
            selected = selection(csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE), cfg)
        names = {r[1]: (i, r) for i, r in enumerate(selected)}
        records = {}
        with tarfile.open(archive, "r|gz") as tar:
            for member in tar:
                name = Path(member.name).name
                if not member.isfile() or name not in names:
                    continue
                if name in records or member.size > 12_000_000:
                    raise ValueError("invalid or repeated member")
                i, r = names[name]
                wav = tar.extractfile(member)
                if wav is None:
                    raise ValueError("missing waveform")
                with av.open(io.BytesIO(wav.read()), format="wav") as container:
                    resampler = av.AudioResampler(format="s16", layout="mono", rate=8000)
                    frames = []
                    for frame in container.decode(audio=0):
                        frames.extend(resampler.resample(frame))
                    frames.extend(resampler.resample(None))
                    pcm = b"".join(frame.to_ndarray().astype("<i2").tobytes() for frame in frames)
                uid = f"{lang}-{i:02d}"
                path = dest / (uid + ".pcm")
                path.write_bytes(mulaw_to_pcm16(pcm16_to_mulaw(pcm)))
                records[name] = (
                    {
                        "id": uid,
                        "locale": lang,
                        "pcm": path.name,
                        "samples": len(pcm) // 2,
                        "sha256": sha(path),
                    },
                    {
                        "id": uid,
                        "sentence_id": r[0],
                        "file": r[1],
                        "reference": r[2],
                        "reported_gender": r[6],
                        "locale": lang,
                    },
                )
        if records.keys() != names.keys():
            raise ValueError("missing selected file")
        for r in selected:
            b, g = records[r[1]]
            blind.append(b)
            gold.append(g)
    save(dest / "blind.json", blind)
    save(dest / "gold.json", gold)
    save(dest / "freeze.json", {k: sha(dest / k) for k in ("blind.json", "gold.json")})


def verified(directory: Path, name: str) -> dict[str, str]:
    arm = next(x for x in REG["arms"] if x["name"] == name)
    expected = {**SIDE_FILES, "config.json": CONFIG[name], "model.bin": arm["model_sha256"]}
    if {k: sha(directory / k) for k in expected} != expected:
        raise ValueError("wrong model files")
    return expected


async def infer(
    dest: Path, model: Path, name: str, hint: str, out: Path, shard: int, slot: int | None = None
) -> None:
    interface_table = await asyncio.to_thread(Path("/proc/net/dev").read_text)
    netifs = sorted(line.split(":", 1)[0].strip() for line in interface_table.splitlines()[2:])
    if netifs != ["lo"]:
        raise RuntimeError("network namespace required")
    os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", OTEL_SDK_DISABLED="true")
    onnxruntime = importlib.import_module("onnxruntime")

    onnxruntime.disable_telemetry_events()
    from faster_whisper import WhisperModel

    import app.services.stt as stt
    from app.core.config import settings

    freeze = json.loads((dest / "freeze.json").read_text())
    if (
        freeze != json.loads(PROTOCOL.with_name("freeze.json").read_text())
        or sha(dest / "blind.json") != freeze["blind.json"]
    ):
        raise ValueError("blind manifest changed")
    manifest = json.loads((dest / "blind.json").read_text())
    model_id = verified(model, name)
    settings.STT_PROVIDER = "faster-whisper"
    settings.GROQ_STT_LANGUAGE = ""
    stt._faster_whisper_model = WhisperModel(
        str(model),
        device="cpu",
        compute_type="int8",
        cpu_threads=2,
        num_workers=1,
        local_files_only=True,
    )
    rows = []
    # First buffered auto-mode turn uses None; explicit en/hi choice uses that language.
    selected = manifest[4 * shard : 4 * (shard + 1)]
    if slot is not None:
        selected = selected[slot : slot + 1]
    for row in selected:
        language_hint = None if hint == "none" else row["locale"]
        path = dest / row["pcm"]
        if sha(path) != row["sha256"]:
            raise ValueError("changed input")
        data = path.read_bytes()
        t = time.monotonic()
        result = await stt.STTService.transcribe(data, language_hint, 8000)
        rows.append(
            {
                "id": row["id"],
                "sha256": row["sha256"],
                "hint": language_hint,
                "text": result["transcript"],
                "reported_language": result["language"],
                "seconds": round(time.monotonic() - t, 6),
            }
        )
    save(
        out,
        {
            "name": name,
            "hint_mode": hint,
            "files": model_id,
            "freeze": freeze,
            "netifs": netifs,
            "versions": {
                k: md.version(k) for k in ["av", "faster-whisper", "ctranslate2", "onnxruntime"]
            },
            "stt_sha256": sha(Path(stt.__file__)),
            "rows": rows,
        },
    )


def words(text: str) -> list[str]:
    s = unicodedata.normalize("NFC", text.casefold())
    return "".join(" " if unicodedata.category(c).startswith("P") else c for c in s).split()


def edits(ref: Sequence[str], hyp: Sequence[str]) -> tuple[int, int, int]:
    """Minimum edits; resolve ties substitution, deletion, insertion (deterministic)."""
    prev = [(0, 0, j) for j in range(len(hyp) + 1)]
    for i, a in enumerate(ref, 1):
        cur = [(0, i, 0)]
        for j, b in enumerate(hyp, 1):
            s, d, n = prev[j - 1]
            s1, d1, n1 = prev[j]
            s2, d2, n2 = cur[-1]
            cur.append(min(((s + int(a != b), d, n), (s1, d1 + 1, n1), (s2, d2, n2 + 1)), key=sum))
        prev = cur
    return prev[-1]


def score(dest: Path, raw: Path, out: Path) -> None:
    obs = json.loads(raw.read_text())
    freeze = obs["freeze"]
    if freeze != json.loads(PROTOCOL.with_name("freeze.json").read_text()) or any(
        sha(dest / k) != freeze[k] for k in ("blind.json", "gold.json")
    ):
        raise ValueError("changed data")
    blind = json.loads((dest / "blind.json").read_text())
    gold = json.loads((dest / "gold.json").read_text())
    locale = obs.get("complete_locale")
    if locale is not None:
        if locale not in ("en", "hi"):
            raise ValueError("unknown locale")
        blind = [b for b in blind if b["locale"] == locale]
        gold = [g for g in gold if g["locale"] == locale]
    groups: dict[str, dict[str, float]] = {}
    for b, g, y in zip(blind, gold, obs["rows"], strict=True):
        if not (b["id"] == g["id"] == y["id"] and b["sha256"] == y["sha256"]):
            raise ValueError("mismatched evidence")
        expected_hint = None if obs["hint_mode"] == "none" else g["locale"]
        if y["hint"] != expected_hint:
            raise ValueError("mismatched language hint")
        ref, hyp = words(g["reference"]), words(y["text"])
        ref_chars = "".join(ref)
        hyp_chars = "".join(hyp)
        s, d, i = edits(ref, hyp)
        totals = dict(
            clips=1,
            nonempty=int(bool(hyp)),
            exact=int(ref == hyp),
            words=len(ref),
            chars=len(ref_chars),
            sub=s,
            delete=d,
            insert=i,
            char_edits=sum(edits(ref_chars, hyp_chars)),
            audio_s=b["samples"] / 8000,
            decode_s=y["seconds"],
        )
        group_keys = [g["locale"], g["locale"] + ":" + g["reported_gender"]]
        if locale is None:
            group_keys.append("all")
        for group in group_keys:
            counts = groups.setdefault(group, {})
            for key, value in totals.items():
                counts[key] = counts.get(key, 0) + value
    for r in groups.values():
        r["wer"] = round((r["sub"] + r["delete"] + r["insert"]) / r["words"], 5)
        r["cer"] = round(r["char_edits"] / r["chars"], 5)
        r["coverage"] = round(r["nonempty"] / r["clips"], 5)
        r["rtf"] = round(r["decode_s"] / r["audio_s"], 5)
    save(
        out,
        {
            **{k: v for k, v in obs.items() if k != "rows"},
            "metrics": groups,
            "observations_sha256": sha(raw),
        },
    )


def collect_slots(source: Path, name: str, hint: str, shard: int, out: Path) -> None:
    rows: list[dict[str, Any]] = []
    meta: dict[str, Any] = {}
    for slot in range(4):
        part = json.loads((source / f"{name}-{hint}-{shard}-slot{slot}.json").read_text())
        items = part.pop("rows")
        if (
            (slot and meta != part)
            or len(items) != 1
            or part["name"] != name
            or part["hint_mode"] != hint
        ):
            raise ValueError("incompatible single-clip shards")
        rows.extend(items)
        meta = part
    save(out, {**meta, "rows": rows})


def combine(source: Path, name: str, hint: str, out: Path, locale: str | None = None) -> None:
    assembled: list[dict[str, Any]] = []
    meta: dict[str, Any] = {}
    subset = {"en": range(4), "hi": range(4, 8)}
    for k in range(8) if locale is None else subset[locale]:
        part = json.loads((source / f"{name}-{hint}-{k}.json").read_text())
        rows = part.pop("rows")
        if (
            part["name"] != name
            or part["hint_mode"] != hint
            or len(rows) != 4
            or (meta and meta != part)
        ):
            raise ValueError("incomplete or incompatible shards")
        meta = part
        assembled.extend(rows)
    if locale is not None:
        meta["complete_locale"] = locale
    save(out, {**meta, "rows": assembled})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="mode", required=True)
    p = subs.add_parser("prepare")
    p.add_argument("source", type=Path)
    p.add_argument("dest", type=Path)
    p = subs.add_parser("infer")
    p.add_argument("dest", type=Path)
    p.add_argument("model", type=Path)
    p.add_argument("name", choices=CONFIG)
    p.add_argument("hint", choices=REG["hints"])
    p.add_argument("shard", type=int, choices=range(8))
    p.add_argument("--slot", type=int, choices=range(4))
    p.add_argument("out", type=Path)
    p = subs.add_parser("collect")
    p.add_argument("source", type=Path)
    p.add_argument("name", choices=CONFIG)
    p.add_argument("hint", choices=REG["hints"])
    p.add_argument("shard", type=int, choices=range(8))
    p.add_argument("out", type=Path)
    p = subs.add_parser("combine")
    p.add_argument("source", type=Path)
    p.add_argument("name", choices=CONFIG)
    p.add_argument("hint", choices=REG["hints"])
    p.add_argument("out", type=Path)
    p.add_argument("--complete-locale", choices=["en", "hi"])
    p = subs.add_parser("score")
    p.add_argument("dest", type=Path)
    p.add_argument("raw", type=Path)
    p.add_argument("out", type=Path)
    a = parser.parse_args()
    if a.mode == "prepare":
        prepare(a.source, a.dest)
    elif a.mode == "infer":
        asyncio.run(infer(a.dest, a.model, a.name, a.hint, a.out, a.shard, a.slot))
    elif a.mode == "collect":
        collect_slots(a.source, a.name, a.hint, a.shard, a.out)
    elif a.mode == "combine":
        combine(a.source, a.name, a.hint, a.out, a.complete_locale)
    else:
        score(a.dest, a.raw, a.out)
