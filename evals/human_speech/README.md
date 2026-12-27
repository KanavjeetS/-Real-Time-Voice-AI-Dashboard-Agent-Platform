# Human read speech through the offline phone-channel recognizer

**Question:** What does an actual English/Hindi speech recognizer return when real, transcribed read speech is narrowed to an 8 kHz phone channel? This is a paired diagnostic of the **buffered local recognition path**, not a test of calls, interruption handling, consent, safety, or real-world accent coverage.

## Recorded results

| Model · language hint | English WER · CER | Hindi WER · CER | Exact English / Hindi |
|---|---:|---:|---:|
| Tiny · auto | 35.8% · 17.6% | 107.0% · 109.7% | 0/16 · 0/16 |
| Tiny · known locale | 35.8% · 17.6% | 108.5% · 114.5% | 0/16 · 0/16 |
| Base · auto | 27.0% · 14.8% | **Incomplete; no score** | 1/16 · unmeasured |
| Base · known locale | Not run | Not run | Unmeasured |

Every successfully measured clip produced text. In auto mode, **English:** tiny made 127 and base made 96 word edits over the same 355 words; corresponding transcription real-time factors were 0.068 and 0.145. **Hindi:** tiny made 338 edits over 316 words without a hint and 343 with the correct hint. More insertions than reference words are possible. Gold locale alone did not solve the Hindi accuracy problem. Avoid making this model default for high-consequence speech or treating transcription as proof a caller consented.

Base auto certified 16/32 clip outputs before larger workers repeatedly exited 137, including the bounded single-clip retry at the first Hindi shard. A native log for the prior interrupted shard contained a completion event, but no durable result; it is excluded, not guessed. The final retry stopped without a scored result. **No bilingual base WER, Hindi base WER or base oracle-hint result is available.** These are resource interruptions of unknown cause, not false evidence that Hindi cannot be decoded. For a machine with sufficient headroom, run the same frozen packet and preserve every negative result. Base English's fewer edits do not justify a production model change.

Next real decision: reproducibly finish the same larger-model arms, then assess appropriately licensed or separately consented, field-representative spontaneous calls (including interruptions, opt-outs and code-switching), carrier behavior and concurrent latency. Do not combine different corpora or treat a natural-voice read-speech score as a safety or commercial-telephony score.

## Reproducible scope

- [FLEURS (Conneau et al., 2022)](https://arxiv.org/abs/2205.12446), distributed by [Google, pinned release](https://huggingface.co/datasets/google/fleurs/tree/70bb2e84b976b7e960aa89f1c648e09c59f894dd), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Changes: locally resampled to 8 kHz PCM16, encoded and decoded with this repository’s G.711 mu-law codec and transcribed; no recordings, references or individual predictions are distributed here. Raw test archives and the two TSVs have pinned SHA-256 checks in the script. The publicly named configurations are en_us and hi_in. They do not establish regional accent, unique speaker count or speaker independence; corpus-reported gender is **not** speaker identity.
- [Systran multilingual tiny](https://huggingface.co/Systran/faster-whisper-tiny/tree/d90ca5fe260221311c53c58e660288d3deb8d356) compared once with [Systran multilingual base](https://huggingface.co/Systran/faster-whisper-base/tree/ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66), MIT-licensed conversions of [OpenAI Whisper](https://github.com/openai/whisper). Base is the next larger multilingual member of the same family; no change of provider or paid inference. Four file hashes verified per model.
- The fixed [protocol](protocol.json) predates inference, as do the two [manifest hashes](freeze.json). The publisher test split was not used for fine-tuning here. Possible prior exposure during model pretraining is unknown. Select 16 unique sentence IDs per language (32 clips; 4 evaluation arms using the **same** 32, not 128 independent recordings). No cases were discarded after inference. Without independent speaker IDs the descriptive gender/locale strata do not supply speaker-independent estimates.
- Actual encoder and decoder are in `simulator/audio_codec.py`; the latter is used by the Twilio route. Native local `STTService.transcribe` receives 8 kHz PCM and performs the repository’s 8→16 kHz conversion. First-turn auto hint is None; second arm explicitly supplies the **known corpus** language, as in a pinned-language call. That is oracle metadata, not correct language identification from arbitrary calls. Batch VAD/beam retain production settings; input boundaries are known and supplied. We do not route whole FLEURS files through call ingress; no jitter, drops, packet timing, simulated test payload framing or real carrier.
- Report micro word and character errors, WER = (substitutions + deletions + insertions)/reference words, coverage (nonempty), exact-match and real-time factor (wall-clock transcription seconds divided by audio seconds). Raw publisher transcript, NFC/casefold, Unicode punctuation replaced by spaces, no number expansion or semantic equivalence, whitespace removed for CER, retained Devanagari vowel marks. CER counts Unicode code points, not grapheme clusters. Coverage is **not correctness**. RTF excludes imports, model initialization, file I/O and telecom latency; shared CPU, not a load test. No private telephone, caller or client records.
- See [aggregate receipts](results/). Any original synthetic and no-hint regressions remain independent evidence; do not aggregate their scores with these. Exact predictions and reference texts stay local.

## Repeat on Linux

Prepare an offline environment with the repository CPU dependencies plus the package versions recorded in the results. Download the two original pinned TSVs and test archives to `$DATA/{en_us,hi_in}/{test.tsv,test.tar.gz}` and the four pinned `{model.bin,config.json,tokenizer.json,vocabulary.txt}` files to separate `$TINY` and `$BASE` directories. The pinned HF paths are `data/<config>/test.tsv`, `data/<config>/audio/test.tar.gz` and the model repository root. Work outside the repository in a private, empty output directory.

```bash
export PYTHONPATH=backend:. PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1
B=evals/human_speech/benchmark.py
umask 077
mkdir -p "$OUT"
python "$B" prepare "$DATA" "$OUT/cases"
for m in tiny base; do
  model="$TINY"; if [ "$m" = base ]; then model="$BASE"; fi
  for h in none corpus-locale; do
    for i in 0 1 2 3 4 5 6 7; do
      unshare -Urn -- python "$B" infer "$OUT/cases" "$model" "$m" "$h" "$i" "$OUT/$m-$h-$i.json" || exit 1
    done
    python "$B" combine "$OUT" "$m" "$h" "$OUT/$m-$h.json" || exit 1
    python "$B" score "$OUT/cases" "$OUT/$m-$h.json" "$OUT/$m-$h-summary.json" || exit 1
  done
done
```

The inference phase sees only hashes, durations, locale, input PCM and a reference-manifest digest, not the reference transcripts. Networkless Linux namespaces are mandatory. Files are exclusive-created so an earlier observation cannot silently be overwritten. On this VM the first launch stopped before inference because the platform blocked netlink interface enumeration. A first unsharded pass later exited 137 before it produced a complete result; no score or model selection used that run. The bounded design reads the kernel’s namespace-specific interface table and isolates four clips per process, keeping the fixed model, waveform, hint, VAD and beam parameters unchanged. Timing is descriptive and includes the first utterance warmup in each shard.

To recover only a *complete* recorded locale without inventing a bilingual result, use `combine … --complete-locale en` and then `score`. That output deliberately omits the “all” metric. For a tighter memory bound, `infer … SHARD OUT --slot 0` through slot 3 yields four single-clip files, then `collect SOURCE NAME HINT SHARD OUT` validates them before combining. The completed arms used four-clip shards. Timing includes initialization effects on the first inference but not process/model loading. Repeated runs need not produce the same wall-clock time or raw-receipt digest.
